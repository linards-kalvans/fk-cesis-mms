"""Verify the actual downloaded artifacts from an isolated local billing run."""

import csv
import io
from collections import Counter
from decimal import Decimal

import pymupdf
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse

from apps.billing import native_reconciliation
from apps.billing.models import (
    MembershipPlan,
    NativeInvoiceDeliveryAttempt,
    NativeInvoiceDocument,
    NativePaymentAllocation,
    NativePaymentReceipt,
    NativeStatementOriginal,
)
from tests.acceptance.w2_dev.test_lifecycle import family
from tests.acceptance.w2_native.test_native_issuance import body, frozen, issue
from tests.billing.test_fidavista_statement_import import statement, transaction
from tests.billing.test_native_delivery import parent_client
from tests.billing.test_native_statement_import import grant

ACCOUNT = "LV00HABA0000009999981"
BANK_REFERENCE = "1200000000000001"
PAYER_NAME = "SYNTHETIC PRIVATE PAYER"
PERSONAL_ID = "010100-00000"


@pytest.mark.django_db(transaction=True)
def test_local_invoice_xml_and_register_downloads(settings, tmp_path):
    settings.LOCAL_BILLING_ENABLED = True
    settings.LOCAL_BILLING_IBAN = ACCOUNT
    settings.NATIVE_INVOICE_SERIES = "LB-QA"
    settings.W2_NATIVE_ONLY = True
    settings.W2_OPERATIONS_READY = True
    settings.W2_ISSUANCE_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {"local:bank": "Synthetic bank"}
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {"local:bank": ACCOUNT}
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {"local:bank": "ab" * 32}
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path / "private"
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.ALLOWED_HOSTS = ["testserver"]

    _, issuer = grant("lb-evidence-issuer", "issue_native_invoice")
    _, importer = grant("lb-evidence-importer", "import_native_statement", "retain_native_statement")
    allocator, _ = grant("lb-evidence-allocator", "allocate_native_payment_receipt")
    _, exporter = grant(
        "lb-evidence-exporter", "view_native_financial_register", "export_native_financial_register"
    )

    with frozen("2026-12-22T12:00:00"):
        plan = MembershipPlan.objects.create(
            name="Synthetic Acceptance Plan",
            season="2026/2027",
            annual_amount=Decimal("300"),
            installment_count=3,
            first_installment_month=5,
            skip_months="7,12",
        )
        billed, owner = family("lb-evidence-a", Decimal("60"), plan)
        zero, _ = family("lb-evidence-b", Decimal("300"), plan)
        billed.member.personal_id = PERSONAL_ID
        billed.member.save(update_fields=["personal_id"])

        _, download_url, original_pdf, original_response = issue(issuer, billed, "2026-05")
        issue(issuer, billed, "2026-06")
        issue(issuer, billed, "2026-08")
        issue(issuer, zero, "2026-05")
        document = NativeInvoiceDocument.objects.get(billing_record=billed, covered_month="2026-05")
        parent_url = reverse("billing:native-parent-download", args=[document.pk])
        assert original_response["Content-Type"] == "application/pdf"
        assert body(parent_client(owner).get(parent_url)) == original_pdf
        with pymupdf.open(stream=original_pdf, filetype="pdf") as pdf:
            assert len(pdf) == 1
            extracted = pdf[0].get_text()
        for expected in (
            "RĒĶINS", "Futbola Klubs CĒSIS", billed.member.full_name,
            billed.member.guardian.display_name, "2026-05", "22.12.2026", "10.01.2027",
            f"IBAN: {ACCOUNT}", f"Maksājuma mērķis: {document.number_display}",
        ):
            assert expected in extracted
        assert "ar PVN neapl. summa 80,00 € Kopā 80,00 €" in " ".join(extracted.split())
        for forbidden in (
            PERSONAL_ID, owner.email, "Personas kods", "TEST-NEMAKSĀT",
            "PVN likme", "PVN summa", "PVN apstrāde nav apstiprināta",
        ):
            assert forbidden not in extracted

        entry = (
            transaction(BANK_REFERENCE, "40.00")
            .replace("TEST-W2-001", document.number_display)
            .replace("2026-05-08", "2026-12-22")
            .replace(
                "</TrxSet>",
                f"<CPartySet><AccHolder><Name>{PAYER_NAME}</Name></AccHolder></CPartySet></TrxSet>",
            )
        )
        raw = statement(entry, account=ACCOUNT)
        statement_url = reverse("admin_hub:native-statement-import")

        def upload(intent, **fields):
            return importer.post(statement_url, {
                "intent": intent,
                "source": "local:bank",
                "statement": SimpleUploadedFile("synthetic.xml", raw),
                **fields,
            })

        response = upload("preview")
        assert response.status_code == 200
        preview = response.context["preview"]
        assert preview.receipts[0].suggested_document == document
        assert not NativePaymentReceipt.objects.exists()
        assert upload("confirm", preview_token=preview.token).status_code == 302
        assert upload("confirm", preview_token=preview.token).status_code == 302
        receipt = NativePaymentReceipt.objects.get()
        assert receipt.amount == 40
        assert not receipt.allocations.exists()
        original = NativeStatementOriginal.objects.get()
        retained = importer.get(reverse("admin_hub:native-statement-original", args=[original.pk]))
        assert retained.status_code == 200
        assert retained["Content-Disposition"] == 'attachment; filename="statement.xml"'
        assert "no-store" in retained["Cache-Control"]
        assert retained.content == raw

        allocation_fields = {
            "actor": allocator, "receipt_id": str(receipt.pk),
            "documents": [str(document.pk)], "amounts": ["40.00"],
        }
        allocation = native_reconciliation.preview_allocation(**allocation_fields)
        native_reconciliation.confirm_allocation(
            **allocation_fields, token=allocation.token, operation_id=allocation.operation_id,
        )
        assert body(issuer.get(download_url)) == original_pdf
        assert body(parent_client(owner).get(parent_url)) == original_pdf
        assert not NativeInvoiceDeliveryAttempt.objects.exists()

        register = exporter.get(reverse("admin_hub:native-register"), {
            "start": "2026-12-22", "end": "2026-12-22",
        })
        assert register.status_code == 200
        assert register.context["movement_count"] == 6
        export = exporter.get(register.context["export_url"])
        assert export.status_code == 200
        assert export["Content-Type"] == "text/csv; charset=utf-8"
        assert "attachment" in export["Content-Disposition"]
        assert "no-store" in export["Cache-Control"]
        content = export.content.decode("utf-8")
        rows = list(csv.DictReader(io.StringIO(content)))
        assert Counter(row["type"] for row in rows) == {
            "invoice": 4, "receipt": 1, "allocation": 1, "opening_balance": 4, "closing_balance": 4,
        }
        assert all(row["currency"] == "EUR" and row["effective_date"] == "2026-12-22" for row in rows)
        assert sorted(Decimal(row["amount"]) for row in rows if row["type"] == "invoice") == [
            0, 80, 80, 80,
        ]
        allocation_row = next(row for row in rows if row["type"] == "allocation")
        assert allocation_row["evidence_id"] == str(NativePaymentAllocation.objects.get().pk)
        assert allocation_row["linked_id"] == str(receipt.pk)
        assert allocation_row["amount"] == "40.00"
        assert next(row for row in rows if row["type"] == "receipt")["amount"] == "40.00"
        balances = {"receipts": 40, "allocations": 40, "unallocated": 0, "outstanding": 200}
        for kind, expected in (
            ("opening_balance", dict.fromkeys(balances, 0)), ("closing_balance", balances),
        ):
            assert {
                row["evidence_id"]: Decimal(row["amount"]) for row in rows if row["type"] == kind
            } == expected
        for private in (
            ACCOUNT, BANK_REFERENCE, PAYER_NAME, PERSONAL_ID, owner.email, document.number_display,
            billed.member.full_name, billed.member.guardian.display_name,
        ):
            assert private not in content
