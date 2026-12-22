"""Persistent TEST-DEV invoice-to-register cycles through local and SMTP mail."""

import csv
import io
import json
import secrets
from datetime import UTC, date, datetime
from decimal import Decimal
from email import policy
from email.parser import BytesParser
from stat import S_IMODE

import pytest
from django.contrib.auth import get_user_model
from cryptography.fernet import Fernet
from django.core.management import call_command
from django.db import connections
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from django_q.models import OrmQ, Schedule

from apps.accounts.services import issue_one_time_code, verify_one_time_code
from apps.agreements.models import Agreement
from apps.billing import native_reconciliation as ledger
from apps.billing import native_statement_import as bank
from apps.billing.models import (
    BillingRecord,
    MembershipPlan,
    NativeInvoiceDeliveryAttempt,
    NativeInvoiceDocument,
    NativePaymentAllocation,
    NativePaymentReceipt,
    NativeStatementImport,
    NativeStatementOriginal,
)
from apps.members.models import Member
from apps.registrations.models import RegistrationApplication
from fk_cesis_mms import w2_config
from tests.acceptance.w2_delivery.test_delivery import confirmation, parent, send
from tests.acceptance.w2_native.test_native_issuance import body, confirm, frozen, issue
from tests.billing.test_fidavista_statement_import import (
    ACCOUNT,
    statement,
    transaction,
)
from tests.billing.test_native_statement_import import grant
from tests.billing.test_parent_finances import amounts, finance_rows
from tests.support import make_guardian

NOW = "2026-05-09T12:00:00"
BANK_SOURCE = "synthetic-bank"
BANK_REFERENCE = "1200000000000001"
PRIVATE_SENTINEL = "SYNTHETIC-PRIVATE-STATEMENT-MEMO"
REGISTER_QUERY = {
    "start": "2026-05-01",
    "end": "2026-05-31",
    "as_of": "2026-05-09T12:00:00+03:00",
}


@pytest.fixture(params=[False, True], ids=["local", "smtp"])
def sink(settings, tmp_path, monkeypatch, request):
    smtp = request.param
    outgoing = []

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected provider or SMTP call")

    def capture(backend, messages):
        outgoing.extend(message.message().as_bytes() for message in messages)
        return len(messages)

    monkeypatch.setattr("requests.sessions.Session.request", forbidden)
    monkeypatch.setattr(
        "django.core.mail.backends.smtp.EmailBackend.send_messages",
        capture if smtp else forbidden,
    )
    settings.DEFAULT_FROM_EMAIL = "login@example.invalid"
    settings.INVOICE_FROM_EMAIL = "billing@example.invalid" if smtp else ""
    settings.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    settings.EMAIL_USE_TLS = True
    settings.EMAIL_USE_SSL = False
    settings.DEBUG = False
    settings.INVOICE_PROVIDER_MODE = "stub"
    settings.INVOICE_NINJA_API_KEY = ""
    settings.INVOICE_NINJA_API_URL = ""
    settings.BILLING_AUTOSEND_ENABLED = False
    settings.W2_NATIVE_ONLY = True
    settings.W2_FINANCIAL_PAUSED = False
    settings.W2_RECOVERY_REQUIRED = False
    settings.W2_OPERATIONS_READY = True
    settings.W2_ISSUANCE_ENABLED = True
    settings.W2_DELIVERY_ENABLED = True
    settings.W2_DEV_SMTP_VERIFIED_FROM = datetime(2026, 1, 1, tzinfo=UTC) if smtp else None
    settings.NATIVE_INVOICE_SERIES = "TEST-DEV"
    settings.AGREEMENT_DOCUMENT_MODE = "local"
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = True
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    settings.NATIVE_INVOICE_TEST_PARENT_BALANCES_ENABLED = True
    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {
        BANK_SOURCE: "Synthetic bank",
        "manual": "Manual",
    }
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {BANK_SOURCE: ACCOUNT}
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {BANK_SOURCE: secrets.token_hex()}
    settings.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES = {}
    settings.NATIVE_INVOICE_TEST_TERMINATION_FIXTURES = {}
    settings.NATIVE_INVOICE_TEST_REGISTER_QUARANTINE = []
    settings.W2_PAYER_KEY = secrets.token_hex()
    settings.SECRET_KEY = secrets.token_hex()
    settings.OCR_ENCRYPTION_KEY = Fernet.generate_key().decode()
    settings.W2_TEST_CONFIG_FILE = "/run/secrets/w2.json"
    payload = json.dumps(
        {
            name: getattr(settings, name)
            for name in w2_config.W2TestConfig.__required_keys__
        }
    ).encode()
    monkeypatch.setattr(w2_config, "_read_config", lambda _: payload)
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path / "private"
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.STATIC_ROOT = tmp_path / "static"
    settings.PRIVATE_DOCUMENTS_ROOT.mkdir(mode=0o700)
    path = settings.PRIVATE_DOCUMENTS_ROOT / "w2-mail"
    settings.W2_TEST_MAIL_DIRECTORY = str(path)
    settings.SITE_URL = "https://club.example.invalid"
    call_command("check_w2_dev", expected_mode="test")
    return path, outgoing, smtp


def family(label, discount, plan, *, smtp=False):
    domain = "example.org" if smtp else "example.invalid"
    email = f"w2-dev-family-{label}@{domain}"
    guardian = make_guardian(full_name=f"TEST Family {label}", email=email)
    account = verify_one_time_code(email, issue_one_time_code(email))
    assert account.pk == guardian.parent_account_id
    member = Member.objects.create(full_name=f"TEST Child {label}", guardian=guardian)
    agreement = Agreement.objects.create(
        member=member,
        state=Agreement.State.SIGNED,
        document_backend=Agreement.DocumentBackend.LOCAL,
        generated_at=timezone.now(),
        signed_at=timezone.now(),
        billing_plan=plan,
        first_billing_month="2026-05",
    )
    RegistrationApplication.objects.create(
        parent_account=account, guardian=guardian, approved_member=member
    )
    return BillingRecord.objects.create(
        member=member,
        agreement=agreement,
        plan=plan,
        season=plan.season,
        base_amount=plan.annual_amount,
        discount_amount=discount,
        final_amount=plan.annual_amount - discount,
        payment_mode=BillingRecord.PaymentMode.INSTALLMENTS,
        status=BillingRecord.Status.CONFIRMED,
        first_billing_month="2026-05",
        scheduled_installment_count=3,
    ), account


def assert_register(client):
    response = client.get(reverse("admin_hub:native-register-export"), REGISTER_QUERY)
    assert response.status_code == 200 and "no-store" in response["Cache-Control"]
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert sorted(
        Decimal(row["amount"]) for row in rows if row["type"] == "invoice"
    ) == [Decimal("0"), Decimal("80")]
    assert [Decimal(row["amount"]) for row in rows if row["type"] == "receipt"] == [40]
    assert [Decimal(row["amount"]) for row in rows if row["type"] == "allocation"] == [
        40
    ]
    assert {
        row["evidence_id"]: Decimal(row["amount"])
        for row in rows
        if row["type"] == "closing_balance"
    } == {"receipts": 40, "allocations": 40, "unallocated": 0, "outstanding": 40}
    for secret in (ACCOUNT, BANK_REFERENCE, PRIVATE_SENTINEL, "w2-dev-family-a"):
        assert secret.encode() not in response.content


@pytest.mark.django_db(transaction=True)
def test_persistent_synthetic_lifecycle(sink, caplog):
    mail_directory, outgoing, smtp = sink
    _, issuer = grant("test-dev-issuer", "issue_native_invoice")
    _, sender = grant("test-dev-sender", "deliver_native_invoice")
    importer, import_client = grant(
        "test-dev-importer", "import_native_statement", "retain_native_statement"
    )
    allocator, _ = grant("test-dev-allocator", "allocate_native_payment_receipt")
    _, exporter = grant(
        "test-dev-export",
        "view_native_financial_register",
        "export_native_financial_register",
    )
    queues_initial = (OrmQ.objects.count(), Schedule.objects.count())

    with frozen(NOW):
        plan = MembershipPlan.objects.create(
            name="TEST-DEV example plan",
            season="2026/2027",
            annual_amount=Decimal("300"),
            installment_count=3,
            first_installment_month=5,
            skip_months="7,12",
        )
        discounted, owner_account = family("a", Decimal("60"), plan, smtp=smtp)
        zero, other_account = family("b", Decimal("300"), plan)
        owner, other = parent(owner_account), parent(other_account)
        inputs, download, pdf, _ = issue(issuer, discounted, "2026-05")
        issue(issuer, zero, "2026-05")
        doc = NativeInvoiceDocument.objects.get(billing_record=discounted)
        assert doc.amount == 80
        assert NativeInvoiceDocument.objects.get(billing_record=zero).amount == 0
        _, delivery_inputs = confirmation(sender, doc)
        assert not outgoing and not list(mail_directory.glob("*.eml"))
        if smtp:
            assert delivery_inputs["smtp_preview"]
        assert send(sender, doc, delivery_inputs).status_code in (200, 302, 303)
        if smtp:
            (mime_bytes,) = outgoing
            assert not list(mail_directory.glob("*.eml"))
            assert NativeInvoiceDeliveryAttempt.objects.get().outcome_code == "smtp_accepted"
        else:
            (mime_path,) = mail_directory.glob("*.eml")
            assert S_IMODE(mime_path.stat().st_mode) == 0o600
            mime_bytes = mime_path.read_bytes()
        message = BytesParser(policy=policy.default).parsebytes(mime_bytes)
        assert message["To"] == owner_account.email
        assert message["From"] == ("billing@example.invalid" if smtp else "login@example.invalid")
        (attachment,) = message.iter_attachments()
        assert attachment.get_payload(decode=True) == pdf
        parent_download = reverse("billing:native-parent-download", args=[doc.pk])
        assert f"https://club.example.invalid{parent_download}" in message.get_body().get_content()

        data = statement(
            transaction(BANK_REFERENCE, "40.00").replace(
                "TEST-W2-001", doc.number_display if smtp else PRIVATE_SENTINEL
            )
        )
        preview = bank.preview_statement(actor=importer, source=BANK_SOURCE, raw=data)
        assert NativePaymentReceipt.objects.count() == 0
        assert preview.receipts[0].suggested_document == (doc if smtp else None)
        bank.confirm_statement(actor=importer, token=preview.token, data=data)
        receipt = NativePaymentReceipt.objects.get()
        assert not receipt.allocations.exists()
        allocation_input = {
            "actor": allocator,
            "receipt_id": receipt.pk,
            "documents": [str(doc.pk)],
            "amounts": ["40.00"],
        }
        allocation = ledger.preview_allocation(**allocation_input)
        allocation_input.update(
            token=allocation.token, operation_id=allocation.operation_id
        )
        ledger.confirm_allocation(**allocation_input)

        # Reconnect and use fresh HTTP clients for the persisted state. The
        # separate startup and restore tests exercise whole process restarts.
        connections.close_all()
        call_command("check_w2_dev", expected_mode="test")
        user_model = get_user_model()
        issuer = Client()
        issuer.force_login(user_model.objects.get(username="test-dev-issuer"))
        assert confirm(issuer, discounted, inputs).status_code in (200, 302, 303)
        assert body(issuer.get(download)) == pdf
        sender = Client()
        sender.force_login(user_model.objects.get(username="test-dev-sender"))
        assert send(sender, doc, delivery_inputs).status_code in (200, 302, 303, 409)
        if smtp:
            assert outgoing == [mime_bytes]
            assert not list(mail_directory.glob("*.eml"))
        else:
            assert list(mail_directory.glob("*.eml")) == [mime_path]
            assert mime_path.read_bytes() == mime_bytes
        importer = user_model.objects.get(pk=importer.pk)
        imported = bank.preview_statement(actor=importer, source=BANK_SOURCE, raw=data)
        assert [row.action for row in imported.receipts] == ["existing"]
        replay = bank.confirm_statement(actor=importer, token=imported.token, data=data)
        assert replay.replayed
        with pytest.raises(ledger.ReconciliationRejected, match="^stale_preview$"):
            ledger.confirm_allocation(**allocation_input)

        original = NativeStatementOriginal.objects.get()
        assert ACCOUNT.encode() not in original.ciphertext
        original_url = reverse(
            "admin_hub:native-statement-original", args=[original.pk]
        )
        listing = import_client.get(reverse("admin_hub:native-statement-import"))
        assert original_url.encode() in listing.content
        original_response = import_client.get(original_url)
        assert original_response.status_code == 200 and body(original_response) == data
        assert other.get(original_url).status_code in (302, 403, 404)
        if not smtp:
            assert Client().get(f"/media/w2-mail/{mime_path.name}").status_code == 404
        assert Client().get(f"/media/{doc.number_display}.pdf").status_code == 404
        assert Client().get("/media/synthetic.xml").status_code == 404

        portal = reverse("registrations:parent-portal")
        owner = parent(owner_account)
        values = finance_rows(owner.get(portal))[doc.number_display]
        assert amounts(values) == {"paid": 40, "balance": 40, "credits": 0}
        assert doc.number_display not in finance_rows(other.get(portal))
        assert body(owner.get(parent_download)) == pdf
        assert other.get(parent_download).status_code in (403, 404)
        assert_register(exporter)

    assert NativeInvoiceDocument.objects.count() == 2
    assert NativeInvoiceDeliveryAttempt.objects.count() == 1
    assert NativeStatementImport.objects.count() == 1
    assert NativePaymentReceipt.objects.get().value_date == date(2026, 5, 8)
    assert NativePaymentAllocation.objects.count() == 1
    assert (OrmQ.objects.count(), Schedule.objects.count()) == queues_initial
    for secret in (ACCOUNT, BANK_REFERENCE, PRIVATE_SENTINEL, owner_account.email):
        assert secret not in caplog.text
