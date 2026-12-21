"""Reusable synthetic seed and acceptance checks for the D9 recovery rehearsal."""

import csv
import hashlib
import io
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.db import connection
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.accounts.services import issue_one_time_code, verify_one_time_code
from apps.agreements.models import Agreement, AgreementLifecycleEvent
from apps.billing import native_corrections as corrections
from apps.billing import native_delivery as delivery
from apps.billing import native_reconciliation as ledger
from apps.billing import native_statement_import as bank
from apps.billing import payer_memory, receipt_review, statement_details
from apps.billing.models import (
    BillingRecord,
    MembershipPlan,
    NativeInvoiceDocument,
    NativePaymentReceipt,
    NativeReceiptReview,
)
from apps.members.models import Member
from apps.registrations.models import RegistrationApplication
from tests.acceptance.w2_batch.test_batch import fields
from tests.acceptance.w2_delivery.test_delivery import parent
from tests.acceptance.w2_native.test_native_issuance import (
    body,
    confirm,
    frozen,
    issue,
    pdf_text,
)
from tests.billing.test_fidavista_statement_import import (
    ACCOUNT,
    SOURCE,
    statement,
    transaction,
)
from tests.support import make_guardian

NOW = "2026-05-09T12:00:00"
SAMPLE_ISSUER = {
    "name": "D9 Parauga klubs",
    "registration_id": "TEST-D9",
    "bank_name": "TEST",
    "bank_swift": "TEST",
    "bank_iban": "TEST-NEMAKSĀT",
    "email": "club@example.invalid",
    "web": "example.invalid",
    "phone": "TEST",
    "street": "Parauga iela",
    "postcode": "TEST",
}
REGISTER_QUERY = {
    "start": "2026-05-01",
    "end": "2026-05-31",
    "as_of": "2026-05-31T23:59:59+03:00",
}
EXPECTED_TOTALS = {
    "receipts": Decimal("160.00"),
    "allocations": Decimal("60.00"),
    "unallocated": Decimal("100.00"),
    "outstanding": Decimal("200.00"),
}
SYNTHETIC_SETTINGS = {
    "NATIVE_INVOICE_TEST_DELIVERY_ENABLED": True,
    "NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED": True,
    "NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED": True,
    "NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES": {SOURCE: "Synthetic D9"},
    "NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED": True,
    "NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS": {SOURCE: ACCOUNT},
    "NATIVE_INVOICE_TEST_FIDAVISTA_KEYS": {SOURCE: "ab" * 32},
    "NATIVE_INVOICE_TEST_REGISTER_ENABLED": True,
    "NATIVE_INVOICE_TEST_REGISTER_QUARANTINE": [],
    "W2_PAYER_KEY": "synthetic-d9-payer-key",
    "SITE_URL": "https://club.example.invalid",
    "EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend",
}


def _verify_guardian(guardian):
    account = guardian.parent_account
    assert (
        verify_one_time_code(account.email, issue_one_time_code(account.email)).pk
        == account.pk
    )


def _seed_records():
    actor = get_user_model().objects.create_superuser(username="w2-d9-staff")
    client = Client(enforce_csrf_checks=True)
    client.force_login(actor)
    guardian = make_guardian(
        full_name="D9 Ģimenes Paraugs", email="d9-family@example.invalid"
    )
    other = make_guardian(full_name="D9 Cits Paraugs", email="d9-other@example.invalid")
    for item in (guardian, other):
        _verify_guardian(item)

    plan = MembershipPlan.objects.create(
        name="D9 synthetic plan",
        season="2026/2027",
        annual_amount=Decimal("300"),
        installment_count=3,
        first_installment_month=4,
        payment_due_day=20,
        skip_months="7,12",
    )
    records = []
    for name, owner, discount in (
        ("D9 Pirmais Paraugs", guardian, Decimal("0")),
        ("D9 Otrais Paraugs", guardian, Decimal("60")),
        ("D9 Trešais Paraugs", other, Decimal("300")),
    ):
        member = Member.objects.create(full_name=name, guardian=owner)
        agreement = Agreement.objects.create(
            member=member,
            generated_at=timezone.now(),
            billing_plan=plan,
            first_billing_month="2026-04",
        )
        RegistrationApplication.objects.create(approved_member=member)
        records.append(
            BillingRecord.objects.create(
                member=member,
                agreement=agreement,
                plan=plan,
                season=plan.season,
                base_amount=plan.annual_amount,
                discount_amount=discount,
                final_amount=plan.annual_amount - discount,
                payment_mode="installments",
                status="confirmed",
                first_billing_month="2026-04",
                scheduled_installment_count=3,
            )
        )
    return (
        actor,
        client,
        records,
        parent(guardian.parent_account),
        parent(other.parent_account),
    )


def _issue_documents(client, records):
    record = records[0]
    inputs, download, pdf, _ = issue(client, record, "2026-04")
    assert "10.05.2026" in pdf_text(pdf)
    assert confirm(client, record, inputs).status_code in (200, 302, 303)
    assert body(client.get(download)) == pdf
    april = NativeInvoiceDocument.objects.get(
        billing_record=record, covered_month="2026-04"
    )

    preview = client.get(
        reverse("admin_hub:native-batch-preview"),
        {"month": "2026-05", "records": [r.pk for r in records]},
    )
    assert preview.status_code == 200
    assert NativeInvoiceDocument.objects.count() == 1
    data = fields(preview)
    data["records"] = [r.pk for r in records]
    endpoint = reverse("admin_hub:native-batch-confirm")
    for _ in range(2):
        response = client.post(endpoint, data, follow=True)
        assert response.status_code == 200
        assert NativeInvoiceDocument.objects.count() == 4

    docs = [
        NativeInvoiceDocument.objects.get(billing_record=r, covered_month="2026-05")
        for r in records
    ]
    all_docs = sorted([*docs, april], key=lambda doc: doc.pk)
    assert all_docs[0].pk == april.pk
    assert len({doc.number_display for doc in all_docs}) == 4
    assert [doc.number for doc in all_docs] == [1, 2, 3, 4]
    return april, docs


def _delivery_checks(actor, client, owner, other, april, docs):
    first, second, zero = docs
    mail.outbox = []
    for doc in (first, zero):
        attempt, created = delivery.deliver(doc, actor=actor)
        assert created and attempt.status == "accepted"
        assert not delivery.deliver(doc, actor=actor)[1]
        assert mail.outbox[-1].attachments[0][1] == bytes(doc.pdf_bytes)
        assert (
            reverse("billing:native-parent-download", args=[doc.pk])
            in mail.outbox[-1].body
        )
    assert len(mail.outbox) == 2

    with patch.object(
        delivery, "send_test_message", side_effect=[delivery.VerifiedSinkRejection(), 1]
    ) as sink:
        rejected, _ = delivery.deliver(second, actor=actor)
        assert rejected.status == "rejected"
        assert not delivery.deliver(second, actor=actor)[1]
        assert (
            delivery.retry_attempt(
                second.pk, attempt_id=rejected.pk, actor=actor
            ).status
            == "accepted"
        )
        assert not delivery.deliver(second, actor=actor)[1]
        assert sink.call_count == 2

    with patch.object(delivery, "send_test_message", return_value=0) as sink:
        unknown, _ = delivery.deliver(april, actor=actor)
        assert unknown.status == "unknown"
        assert not delivery.retry_allowed(unknown)
        assert (
            delivery.close_attempt(april.pk, attempt_id=unknown.pk, actor=actor).status
            == "closed"
        )
        assert not delivery.deliver(april, actor=actor)[1]
        assert sink.call_count == 1

    parent_url = reverse("billing:native-parent-download", args=[first.pk])
    owner_download = owner.get(parent_url)
    assert owner_download.status_code == 200 and body(owner_download) == bytes(
        first.pdf_bytes
    )
    assert "no-store" in owner_download["Cache-Control"]
    assert other.get(parent_url).status_code in (403, 404)
    assert Client().get(parent_url).status_code == 302
    assert owner.get(
        reverse("billing:native-parent-download", args=[april.pk])
    ).status_code in (403, 404)
    staff_url = reverse("billing:native-download", args=[first.pk])
    assert body(client.get(staff_url)) == bytes(first.pdf_bytes)
    unauthorized = Client()
    unauthorized.force_login(
        get_user_model().objects.create_user(username="w2-d9-limited", is_staff=True)
    )
    assert unauthorized.get(staff_url).status_code in (403, 404)
    assert unauthorized.get(
        reverse("admin_hub:native-register-export"), REGISTER_QUERY
    ).status_code in (403, 404)


def _import_receipts(actor):
    def row(reference, amount):
        return (
            transaction(reference, amount)
            .replace("TEST-W2-001", "D9 dalītā treniņu maksa")
            .replace(
                "</TrxSet>",
                "<CPartySet><AccNo>GB82WEST12345698765432</AccNo></CPartySet></TrxSet>",
            )
        )

    main = statement(row("1200000000000001", "80.00"), row("1200000000000002", "40.00"))
    overlapping = statement(
        row("1200000000000002", "40.00"), row("1200000000000003", "40.00")
    )
    for data, expected in (
        (main, ["create", "create"]),
        (overlapping, ["create", "existing"]),
    ):
        preview = bank.preview_statement(actor=actor, source=SOURCE, raw=data)
        assert sorted(line.action for line in preview.receipts) == expected
        assert not preview.quarantines
        bank.confirm_statement(actor=actor, token=preview.token, data=data)
    retry = bank.preview_statement(actor=actor, source=SOURCE, raw=main)
    assert all(line.action == "existing" for line in retry.receipts)
    bank.confirm_statement(actor=actor, token=retry.token, data=main)
    receipts = list(NativePaymentReceipt.objects.order_by("pk"))
    assert [r.amount for r in receipts] == [80, 40, 40]
    assert all(not r.allocations.exists() for r in receipts)
    return receipts


def _allocate(actor, receipt, documents, amounts):
    ids = [str(d.pk) for d in documents]
    preview = ledger.preview_allocation(
        actor=actor, receipt_id=receipt.pk, documents=ids, amounts=amounts
    )
    data = dict(
        actor=actor,
        receipt_id=receipt.pk,
        documents=ids,
        amounts=amounts,
        token=preview.token,
        operation_id=preview.operation_id,
    )
    ledger.confirm_allocation(**data)
    with pytest.raises(ledger.ReconciliationRejected, match="^stale_preview$"):
        ledger.confirm_allocation(**data)
    assert receipt.allocations.count() == len(amounts)


def _reconcile(actor, records, docs, receipts):
    split, mistaken, repeated = receipts
    _allocate(actor, split, docs[:2], ["30.00", "30.00"])
    statement_details.attach(actor, [split, repeated])
    token = payer_memory.consent_token(actor, split)
    member_ids = [r.member_id for r in records[:2]]
    assert len(payer_memory.remember(actor, split.pk, member_ids, token=token)) == 2
    assert payer_memory.supported_members(repeated) == dict.fromkeys(member_ids, 1)
    assert ledger.receipt_remaining(split) == 20

    _allocate(actor, mistaken, [docs[0]], ["10.00"])
    allocation = mistaken.allocations.get()
    reason = "Synthetic wrong allocation"
    reversal = ledger.preview_reversal(
        actor=actor, receipt_id=mistaken.pk, allocation_id=allocation.pk, reason=reason
    )
    data = dict(
        actor=actor,
        receipt_id=mistaken.pk,
        allocation_id=allocation.pk,
        token=reversal.token,
        operation_id=reversal.operation_id,
        reason=reason,
    )
    ledger.confirm_reversal(**data)
    with pytest.raises(
        ledger.ReconciliationRejected,
        match="^(stale_preview|allocation_already_reversed)$",
    ):
        ledger.confirm_reversal(**data)
    assert ledger.receipt_remaining(mistaken) == 40

    index = receipt_review.refresh(actor)
    inspection = receipt_review.inspect_receipt(actor, repeated, index)
    assert inspection and inspection["token"] and inspection["remaining"] == 40
    receipt_review.decide(actor, repeated.pk, inspection["token"], "advance", "advance")
    assert NativeReceiptReview.objects.get(receipt=repeated).action == "advance"
    assert not repeated.allocations.exists()


def _correct_and_terminate(actor, april, record):
    source = "fixture:d9-verified-zero"
    with override_settings(
        NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES={str(april.pk): {source: "verified_zero"}}
    ):
        corrections.record_synthetic_zero_evidence(
            document=april, actor=actor, source_id=source
        )
        preview = corrections.preview_document_correction(
            document=april,
            actor=actor,
            kind="credit",
            amount="20.00",
            reason="Synthetic partial credit",
        )
        data = dict(document_id=april.pk, actor=actor, token=preview.token)
        corrections.confirm_document_correction(**data)
        with pytest.raises(corrections.CorrectionRejected, match="^stale_preview$"):
            corrections.confirm_document_correction(**data)
    assert corrections.outstanding(april) == 80

    member, agreement = record.member, record.agreement
    effective = date(2026, 5, 15)
    member.status = Member.Status.DISCONTINUED
    member.discontinued_effective_date = effective
    member.discontinued_at = timezone.now()
    member.discontinuation_reason = "Synthetic termination"
    member.save()
    agreement.state = Agreement.State.DISCONTINUED
    agreement.save(update_fields=["state"])
    AgreementLifecycleEvent.objects.create(
        agreement=agreement,
        event_type="discontinued",
        note="Synthetic termination",
        effective_date=effective,
        actor_label="synthetic staff",
    )
    termination_source = "fixture:d9-termination"
    with override_settings(
        NATIVE_INVOICE_TEST_TERMINATION_FIXTURES={str(record.pk): termination_source}
    ):
        corrections.record_synthetic_termination_evidence(
            record=record, actor=actor, source_id=termination_source
        )
        preview = corrections.preview_termination_correction(
            record=record,
            actor=actor,
            covered_months=["2026-06"],
            reason="Synthetic termination",
        )
        data = dict(record_id=record.pk, actor=actor, token=preview.token)
        corrections.confirm_termination_correction(**data)
        with pytest.raises(
            corrections.CorrectionRejected, match="^month_not_billable$"
        ):
            corrections.confirm_termination_correction(**data)
    cancellation = record.native_corrections.get(kind="cancel", covered_month="2026-06")
    assert cancellation.amount == 100 and cancellation.document_id is None


def _verify_register(client):
    response = client.get(reverse("admin_hub:native-register-export"), REGISTER_QUERY)
    assert response.status_code == 200
    assert "no-store" in response["Cache-Control"]
    content = response.content
    assert b"1200000000000001" not in content and ACCOUNT.encode() not in content
    assert b"d9-family" not in content
    movements = defaultdict(Decimal)
    opening, closing = {}, {}
    for row in csv.DictReader(io.StringIO(content.decode("utf-8-sig"))):
        kind = row["type"]
        amount = Decimal(row["amount"])
        if kind == "closing_balance":
            closing[row["evidence_id"]] = amount
        elif kind == "opening_balance":
            opening[row["evidence_id"]] = amount
        else:
            movements[kind] += amount
    assert movements == dict(
        receipt=160, invoice=280, credit=-20, allocation=70, allocation_reversal=-10
    )
    assert opening == dict.fromkeys(EXPECTED_TOTALS, 0)
    net = movements["allocation"] + movements["allocation_reversal"]
    assert (
        closing
        == EXPECTED_TOTALS
        == {
            "receipts": movements["receipt"],
            "allocations": net,
            "unallocated": movements["receipt"] - net,
            "outstanding": movements["invoice"] + movements["credit"] - net,
        }
    )
    return content


def seed_cycle(*, output_dir: Path) -> dict:
    """Seed a freshly migrated synthetic PostgreSQL 18 database and export evidence."""
    assert settings.NATIVE_INVOICE_SERIES == "TEST-W2"
    assert connection.vendor == "postgresql" and connection.pg_version // 10000 == 18
    assert (
        not NativeInvoiceDocument.objects.exists()
        and not NativePaymentReceipt.objects.exists()
    )
    assert not get_user_model().objects.filter(username="w2-d9-staff").exists()
    output_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
    with (
        override_settings(**SYNTHETIC_SETTINGS),
        patch.dict("apps.billing.native_issuance.CLUB", SAMPLE_ISSUER),
        patch(
            "requests.sessions.Session.request",
            side_effect=AssertionError("Unexpected provider HTTP request"),
        ),
    ):
        with frozen(NOW):
            actor, client, records, owner, other = _seed_records()
            april, docs = _issue_documents(client, records)
            issued = [april, *docs]
            hashes = {doc.pk: doc.sha256 for doc in issued}
            with override_settings(W2_TEST_MAIL_DIRECTORY=""):
                _delivery_checks(actor, client, owner, other, april, docs)
            receipts = _import_receipts(actor)
        with frozen("2026-05-20T12:00:00"):
            _reconcile(actor, records, docs, receipts)
            _correct_and_terminate(actor, april, records[0])
            register = _verify_register(client)
        for doc in issued:
            doc.refresh_from_db()
            pdf = bytes(doc.pdf_bytes)
            assert pdf.startswith(b"%PDF-")
            assert "TEST-NEMAKSĀT" in pdf_text(pdf)
            assert hashlib.sha256(pdf).hexdigest() == hashes[doc.pk] == doc.sha256
            (output_dir / f"{doc.number_display}.pdf").write_bytes(pdf)
        (output_dir / "financial-register.csv").write_bytes(register)
    return {
        "actor_id": actor.pk,
        "record_ids": [r.pk for r in records],
        "document_ids": [doc.pk for doc in issued],
        "pdf_hashes": hashes,
        "receipt_ids": [r.pk for r in receipts],
        "totals": {key: str(amount) for key, amount in EXPECTED_TOTALS.items()},
    }


def post_backup(evidence: dict) -> dict:
    """Create late issue, payment, accepted and uncertain delivery evidence."""
    assert settings.NATIVE_INVOICE_SERIES == "TEST-W2"
    assert connection.vendor == "postgresql" and connection.pg_version // 10000 == 18
    assert {
        doc.pk: doc.sha256 for doc in NativeInvoiceDocument.objects.all()
    } == evidence["pdf_hashes"]
    with (
        override_settings(**SYNTHETIC_SETTINGS),
        patch.dict("apps.billing.native_issuance.CLUB", SAMPLE_ISSUER),
        frozen("2026-06-11T12:00:00"),
        patch(
            "requests.sessions.Session.request",
            side_effect=AssertionError("Unexpected provider HTTP request"),
        ),
    ):
        actor = get_user_model().objects.get(
            pk=evidence["actor_id"], username="w2-d9-staff"
        )
        client = Client(enforce_csrf_checks=True)
        client.force_login(actor)
        issued = []
        for record_id in evidence["record_ids"][1:]:
            record = BillingRecord.objects.get(pk=record_id)
            _, _, pdf, _ = issue(client, record, "2026-06")
            assert "10.07.2026" in pdf_text(pdf)
            issued.append(
                NativeInvoiceDocument.objects.get(
                    billing_record=record, covered_month="2026-06"
                )
            )
        assert [doc.amount for doc in issued] == [80, 0]
        accepted, _ = delivery.deliver(issued[0], actor=actor)
        with patch.object(delivery, "send_test_message", return_value=0):
            unknown, _ = delivery.deliver(issued[1], actor=actor)
        assert [accepted.status, unknown.status] == ["accepted", "unknown"]
        source = "fixture:d9-late"
        with override_settings(
            NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES={
                SOURCE: "Synthetic D9",
                source: "Synthetic late activity",
            }
        ):
            receipt = ledger.record_receipt(
                actor=actor,
                source=source,
                reference="fixture:d9-late-payment",
                amount="40.00",
                currency="EUR",
                value_date="2026-06-11",
            )
            _allocate(actor, receipt, issued[:1], ["40.00"])
        assert ledger.receipt_remaining(receipt) == 0
    return {
        "document_ids": [doc.pk for doc in issued],
        "pdf_hashes": {doc.pk: doc.sha256 for doc in issued},
        "receipt_id": receipt.pk,
        "allocation_id": receipt.allocations.get().pk,
        "attempts": {accepted.pk: accepted.status, unknown.pk: unknown.status},
    }


def seed_fin15() -> dict:
    """Create the exact €100/€40 fixture for the proposed FIN-15 contract."""
    assert settings.NATIVE_INVOICE_SERIES == "TEST-W2"
    assert connection.vendor == "postgresql" and connection.pg_version // 10000 == 18
    assert (
        not NativeInvoiceDocument.objects.exists()
        and not NativePaymentReceipt.objects.exists()
    )
    with (
        override_settings(**SYNTHETIC_SETTINGS),
        patch.dict("apps.billing.native_issuance.CLUB", SAMPLE_ISSUER),
        frozen(NOW),
        patch(
            "requests.sessions.Session.request",
            side_effect=AssertionError("Unexpected provider HTTP request"),
        ),
    ):
        actor, client, records, _, _ = _seed_records()
        _, _, original, _ = issue(client, records[0], "2026-05")
        document = NativeInvoiceDocument.objects.get()
        source = "fixture:d9-fin15"
        with override_settings(
            NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES={source: "Synthetic FIN-15"}
        ):
            receipt = ledger.record_receipt(
                actor=actor,
                source=source,
                reference="fixture:d9-fin15-payment",
                amount="40.00",
                currency="EUR",
                value_date="2026-05-09",
            )
            _allocate(actor, receipt, [document], ["40.00"])
        assert document.amount == 100
        assert (
            corrections.outstanding(document) == 60
            and ledger.receipt_remaining(receipt) == 0
        )
        assert document.sha256 == hashlib.sha256(original).hexdigest()
    return {
        "document_id": document.pk,
        "sha256": document.sha256,
        "receipt_id": receipt.pk,
        "allocation_id": receipt.allocations.get().pk,
        "outstanding": "60.00",
    }
