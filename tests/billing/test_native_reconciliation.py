"""Focused developer tests for W2 D5 manual TEST reconciliation."""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse

from apps.billing import native_corrections, native_reconciliation
from apps.billing.models import (
    BillingRecord,
    MembershipPlan,
    NativeInvoiceDocument,
    NativePaymentAllocation,
    NativePaymentAllocationReversal,
    NativePaymentReceipt,
)
from apps.core.models import AuditEvent
from tests.support import make_guardian

pytestmark = pytest.mark.django_db

RIGA = ZoneInfo("Europe/Riga")
PDF = b"%PDF-1.4\nsynthetic D5 unit test\n%%EOF\n"
SOURCE = "fixture:d5-account"
REFERENCE = "fixture:d5-synthetic-tx-private-42"
REASON = "D5 synthetic private reversal reason"


def frozen(instant: str):
    return patch(
        "django.utils.timezone.now",
        return_value=datetime.fromisoformat(instant).replace(tzinfo=RIGA),
    )


@pytest.fixture
def configured(settings):
    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {
        SOURCE: "Synthetic account",
        "fixture:d5-other-account": "Second synthetic account",
    }
    settings.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES = {}
    return settings


@pytest.fixture
def staff(db):
    return get_user_model().objects.create_superuser(
        username="d5staff", password="synthetic"
    )


@pytest.fixture
def scenario(configured, staff):
    guardian = make_guardian(
        full_name="D5 Synthetic Guardian", email="d5@example.invalid"
    )
    plan = MembershipPlan.objects.create(
        name="Synthetic D5",
        season="2026/2027",
        annual_amount=Decimal("100.00"),
        installment_count=1,
        first_installment_month=5,
        payment_due_day=20,
        skip_months="7,12",
    )
    records = []
    documents = []
    for index in (1, 2):
        from apps.members.models import Member

        member = Member.objects.create(
            full_name=f"D5 Synthetic Child {index}", guardian=guardian
        )
        record = BillingRecord.objects.create(
            member=member,
            plan=plan,
            season=plan.season,
            base_amount=Decimal("100.00"),
            final_amount=Decimal("100.00"),
            payment_mode=BillingRecord.PaymentMode.INSTALLMENTS,
            status=BillingRecord.Status.CONFIRMED,
            first_billing_month="2026-05",
            scheduled_installment_count=1,
        )
        document = NativeInvoiceDocument.objects.create(
            billing_record=record,
            series="TEST-W2",
            number=index,
            covered_month="2026-05",
            issue_date=date(2026, 5, 9),
            due_date=date(2026, 5, 20),
            amount=Decimal("100.00"),
            currency="EUR",
            member_name=member.full_name,
            member_personal_id="D5-SYNTHETIC-ID",
            guardian_name=guardian.display_name,
            plan_name=plan.name,
            season=plan.season,
            pdf_bytes=PDF,
            file_size=len(PDF),
            sha256=hashlib.sha256(PDF).hexdigest(),
            issued_by=staff,
        )
        records.append(record)
        documents.append(document)
    return records, documents, staff


def test_record_identity_replay_conflict_and_validation(configured, scenario):
    _records, _docs, staff = scenario
    receipt = native_reconciliation.record_receipt(
        actor=staff,
        source=SOURCE,
        reference=REFERENCE,
        amount="120",
        currency="EUR",
        value_date="2026-05-08",
    )
    assert receipt.amount == Decimal("120.00")
    replay = native_reconciliation.record_receipt(
        actor=staff,
        source=SOURCE,
        reference=REFERENCE,
        amount="120.0",
        currency="EUR",
        value_date="2026-05-08",
    )
    assert replay.pk == receipt.pk
    assert AuditEvent.objects.filter(
        action="native_payment_receipt_recorded"
    ).count() == 1
    with pytest.raises(native_reconciliation.ReconciliationRejected) as exc:
        native_reconciliation.record_receipt(
            actor=staff,
            source=SOURCE,
            reference=REFERENCE,
            amount="120.01",
            currency="EUR",
            value_date="2026-05-08",
        )
    assert exc.value.status == 409
    with pytest.raises(native_reconciliation.ReconciliationRejected):
        native_reconciliation.record_receipt(
            actor=staff,
            source=SOURCE,
            reference="unmarked-reference",
            amount="120.00",
            currency="EUR",
            value_date="2026-05-08",
        )
    assert NativePaymentReceipt.objects.count() == 1


def test_split_allocation_reversal_and_outstanding(configured, scenario):
    records, documents, staff = scenario
    one, two = documents
    receipt = native_reconciliation.record_receipt(
        actor=staff,
        source=SOURCE,
        reference=REFERENCE,
        amount="120.00",
        currency="EUR",
        value_date="2026-05-08",
    )
    preview = native_reconciliation.preview_allocation(
        actor=staff,
        receipt_id=str(receipt.pk),
        documents=[str(two.pk), str(one.pk)],
        amounts=["50.00", "50"],
    )
    assert preview.receipt_remaining_after == Decimal("20.00")
    assert [item.document.pk for item in preview.planned] == sorted(
        [one.pk, two.pk]
    )
    with patch(
        "apps.billing.native_reconciliation.append_reconciliation_audit",
        side_effect=RuntimeError("precommit failure"),
    ):
        with pytest.raises(RuntimeError):
            native_reconciliation.confirm_allocation(
                actor=staff,
                token=preview.token,
                receipt_id=str(receipt.pk),
                documents=[str(two.pk), str(one.pk)],
                amounts=["50.00", "50"],
                operation_id=preview.operation_id,
            )
    assert NativePaymentAllocation.objects.count() == 0
    assert AuditEvent.objects.filter(action="native_payment_allocated").count() == 0
    created = native_reconciliation.confirm_allocation(
        actor=staff,
        token=preview.token,
        receipt_id=str(receipt.pk),
        documents=[str(two.pk), str(one.pk)],
        amounts=["50.00", "50"],
        operation_id=preview.operation_id,
    )
    assert len(created) == 2
    assert native_reconciliation.receipt_remaining(receipt) == Decimal("20.00")
    assert native_corrections.net_valid_allocations(one) == Decimal("50.00")
    assert native_corrections.outstanding(one) == Decimal("50.00")
    assert AuditEvent.objects.filter(
        action="native_payment_allocated",
        target_type="native_payment_receipt",
        target_id=str(receipt.pk),
    ).count() == 1
    allocation = NativePaymentAllocation.objects.get(receipt=receipt, document=one)
    reversal_preview = native_reconciliation.preview_reversal(
        actor=staff,
        receipt_id=receipt.pk,
        allocation_id=allocation.pk,
        reason=REASON,
    )
    with patch(
        "apps.billing.native_reconciliation.append_reconciliation_audit",
        side_effect=RuntimeError("precommit failure"),
    ):
        with pytest.raises(RuntimeError):
            native_reconciliation.confirm_reversal(
                actor=staff,
                token=reversal_preview.token,
                receipt_id=str(receipt.pk),
                allocation_id=str(allocation.pk),
                reason=REASON,
                operation_id=reversal_preview.operation_id,
            )
    assert NativePaymentAllocationReversal.objects.count() == 0
    assert AuditEvent.objects.filter(
        action="native_payment_allocation_reversed"
    ).count() == 0
    reversal = native_reconciliation.confirm_reversal(
        actor=staff,
        token=reversal_preview.token,
        receipt_id=str(receipt.pk),
        allocation_id=str(allocation.pk),
        reason=REASON,
        operation_id=reversal_preview.operation_id,
    )
    assert reversal.allocation_id == allocation.pk
    assert reversal.actor_id == staff.pk and reversal.reason == REASON
    assert NativePaymentAllocation.objects.get(pk=allocation.pk).amount == Decimal("50.00")
    assert native_reconciliation.receipt_remaining(receipt) == Decimal("70.00")
    assert native_corrections.net_valid_allocations(one) == Decimal("0.00")
    assert native_corrections.outstanding(one) == Decimal("100.00")
    assert records[0].member.full_name

def test_d4_corrections_blocked_while_allocation_active(configured, scenario):
    _records, documents, staff = scenario
    doc = documents[0]
    configured.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES = {
        str(doc.pk): {"fixture:zero": "verified_zero"}
    }
    native_corrections.record_synthetic_zero_evidence(
        document=doc, actor=staff, source_id="fixture:zero"
    )
    receipt = native_reconciliation.record_receipt(
        actor=staff,
        source=SOURCE,
        reference=REFERENCE,
        amount="100.00",
        currency="EUR",
        value_date="2026-05-08",
    )
    preview = native_reconciliation.preview_allocation(
        actor=staff,
        receipt_id=receipt.pk,
        documents=[doc.pk],
        amounts=["25.00"],
    )
    native_reconciliation.confirm_allocation(
        actor=staff,
        token=preview.token,
        receipt_id=str(receipt.pk),
        documents=[str(doc.pk)],
        amounts=["25.00"],
        operation_id=preview.operation_id,
    )
    with pytest.raises(native_corrections.CorrectionRejected):
        native_corrections.preview_document_correction(
            document=doc,
            actor=staff,
            kind="credit",
            amount="1.00",
            reason="synthetic",
        )
    with pytest.raises(native_corrections.CorrectionRejected):
        native_corrections.preview_document_correction(
            document=doc,
            actor=staff,
            kind="void",
            amount="75.00",
            reason="synthetic",
        )


def test_view_requires_permission_and_gate(configured, scenario):
    _records, documents, staff = scenario
    url = reverse("admin_hub:native-reconciliation")
    client = Client(enforce_csrf_checks=True)
    client.force_login(staff)
    assert client.get(url).status_code == 200
    reader = get_user_model().objects.create_user("d5reader", is_staff=True)
    unrelated = Client()
    unrelated.force_login(reader)
    assert unrelated.get(url).status_code == 404
    reader.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="billing",
            codename="view_nativepaymentreceipt",
        )
    )
    reader_client = Client()
    reader_client.force_login(reader)
    page = reader_client.get(url)
    assert page.status_code == 200
    assert not re.search(
        r"<form\b[^>]*\bdata-d5-form=", page.content.decode()
    )
    response = reader_client.post(
        url,
        {
            "intent": "record",
            "source": SOURCE,
            "reference": REFERENCE,
            "amount": "120.00",
            "currency": "EUR",
            "value_date": "2026-05-08",
        },
    )
    assert response.status_code == 403
    configured.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = False
    assert reader_client.get(url).status_code == 404
    response = client.post(
        url,
        {
            "csrfmiddlewaretoken": client.cookies.get("csrftoken").value
            if "csrftoken" in client.cookies
            else "",
            "intent": "record",
            "source": SOURCE,
            "reference": REFERENCE,
            "amount": "120.00",
            "currency": "EUR",
            "value_date": "2026-05-08",
        },
    )
    assert response.status_code == 403
    assert not NativePaymentReceipt.objects.exists()


def test_read_scope_filters_removed_sources_and_ineligible_documents(
    configured, scenario
):
    _records, documents, staff = scenario
    allowed, excluded = documents
    url = reverse("admin_hub:native-reconciliation")
    receipt = native_reconciliation.record_receipt(
        actor=staff,
        source=SOURCE,
        reference=REFERENCE,
        amount="120.00",
        currency="EUR",
        value_date="2026-05-08",
    )
    preview = native_reconciliation.preview_allocation(
        actor=staff,
        receipt_id=receipt.pk,
        documents=[excluded.pk],
        amounts=["10.00"],
    )
    allocation = native_reconciliation.confirm_allocation(
        actor=staff,
        token=preview.token,
        receipt_id=str(receipt.pk),
        documents=[str(excluded.pk)],
        amounts=["10.00"],
        operation_id=preview.operation_id,
    )[0]
    reverse_preview = native_reconciliation.preview_reversal(
        actor=staff,
        receipt_id=receipt.pk,
        allocation_id=allocation.pk,
        reason=REASON,
    )
    native_reconciliation.confirm_reversal(
        actor=staff,
        token=reverse_preview.token,
        receipt_id=str(receipt.pk),
        allocation_id=str(allocation.pk),
        reason=REASON,
        operation_id=reverse_preview.operation_id,
    )
    NativeInvoiceDocument.objects.filter(pk=excluded.pk).update(
        series="LIVE-READ-SENTINEL"
    )
    reader = get_user_model().objects.create_user("d5scope", is_staff=True)
    reader.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="billing",
            codename="view_nativepaymentreceipt",
        )
    )
    reader_client = Client()
    reader_client.force_login(reader)
    detail = reader_client.get(url, {"receipt": receipt.pk})
    assert detail.status_code == 200
    content = detail.content.decode()
    assert allowed.number_display in content
    assert excluded.number_display not in content
    assert f'data-d5-invoice="{excluded.pk}"' not in content
    assert f'data-d5-document="{excluded.pk}"' not in content
    configured.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {}
    assert reader_client.get(url).status_code == 404
    assert reader_client.get(url, {"receipt": receipt.pk}).status_code == 404


def _view_reader_client(username: str = "d5viewer") -> Client:
    reader = get_user_model().objects.create_user(username, is_staff=True)
    reader.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="billing",
            codename="view_nativepaymentreceipt",
        )
    )
    client = Client()
    client.force_login(reader)
    return client


@pytest.mark.parametrize(
    "raw",
    ["²", "١٢", "9" * 20, "9223372036854775808", "0", "-1", "abc"],
)
def test_receipt_selection_rejects_non_ascii_or_unbounded_ids(
    configured, scenario, raw
):
    _records, _documents, staff = scenario
    url = reverse("admin_hub:native-reconciliation")
    reader = _view_reader_client("d5bad-id-reader")
    assert reader.get(url, {"receipt": raw}).status_code in (400, 403, 404)
    admin = Client()
    admin.force_login(staff)
    for intent in (
        "preview_allocate",
        "confirm_allocate",
        "preview_reverse",
        "confirm_reverse",
    ):
        response = admin.post(
            url,
            {
                "intent": intent,
                "receipt": raw,
                "allocation": "1",
                "reason": "test",
                "document": [],
                "amount": [],
            },
        )
        assert response.status_code in (400, 403, 404, 422)


def test_hidden_active_allocation_refuses_detail_and_post_responses(
    configured, scenario
):
    _records, documents, staff = scenario
    hidden, visible = documents
    url = reverse("admin_hub:native-reconciliation")
    receipt = native_reconciliation.record_receipt(
        actor=staff,
        source=SOURCE,
        reference=REFERENCE,
        amount="120.00",
        currency="EUR",
        value_date="2026-05-08",
    )
    first_preview = native_reconciliation.preview_allocation(
        actor=staff,
        receipt_id=receipt.pk,
        documents=[hidden.pk],
        amounts=["10.00"],
    )
    native_reconciliation.confirm_allocation(
        actor=staff,
        token=first_preview.token,
        receipt_id=str(receipt.pk),
        documents=[str(hidden.pk)],
        amounts=["10.00"],
        operation_id=first_preview.operation_id,
    )
    second_preview = native_reconciliation.preview_allocation(
        actor=staff,
        receipt_id=receipt.pk,
        documents=[visible.pk],
        amounts=["5.00"],
    )
    NativeInvoiceDocument.objects.filter(pk=hidden.pk).update(
        series="LIVE-HIDDEN-ACTIVE"
    )
    reader = _view_reader_client("d5hidden-reader")
    with (
        patch.object(
            native_corrections, "outstanding", wraps=native_corrections.outstanding
        ) as balance,
        patch.object(
            native_reconciliation,
            "receipt_remaining",
            wraps=native_reconciliation.receipt_remaining,
        ) as remaining,
    ):
        detail = reader.get(url, {"receipt": receipt.pk})
    assert detail.status_code in (403, 404)
    assert REFERENCE not in detail.content.decode()
    assert balance.call_count == 0 and remaining.call_count == 0
    # The accounting ledger is untouched and still includes the hidden active
    # allocation; only the rendered read surface is refused.
    assert native_reconciliation.receipt_remaining(receipt) == Decimal("110.00")
    admin = Client()
    admin.force_login(staff)
    before_allocations = NativePaymentAllocation.objects.count()
    before_audits = AuditEvent.objects.filter(
        action="native_payment_allocated"
    ).count()
    preview_response = admin.post(
        url,
        {
            "intent": "preview_allocate",
            "receipt": str(receipt.pk),
            "document": [str(visible.pk)],
            "amount": ["5.00"],
        },
    )
    assert preview_response.status_code in (403, 404)
    assert REFERENCE not in preview_response.content.decode()
    confirm_response = admin.post(
        url,
        {
            "intent": "confirm_allocate",
            "receipt": str(receipt.pk),
            "document": [str(visible.pk)],
            "amount": ["5.00"],
            "preview_token": second_preview.token,
            "operation_id": second_preview.operation_id,
        },
    )
    assert confirm_response.status_code in (403, 404)
    assert NativePaymentAllocation.objects.count() == before_allocations
    assert (
        AuditEvent.objects.filter(action="native_payment_allocated").count()
        == before_audits
    )
    assert native_reconciliation.receipt_remaining(receipt) == Decimal("110.00")


def test_reversed_hidden_allocation_keeps_useful_detail(configured, scenario):
    _records, documents, staff = scenario
    hidden, _visible = documents
    url = reverse("admin_hub:native-reconciliation")
    receipt = native_reconciliation.record_receipt(
        actor=staff,
        source=SOURCE,
        reference=REFERENCE,
        amount="120.00",
        currency="EUR",
        value_date="2026-05-08",
    )
    preview = native_reconciliation.preview_allocation(
        actor=staff,
        receipt_id=receipt.pk,
        documents=[hidden.pk],
        amounts=["10.00"],
    )
    allocation = native_reconciliation.confirm_allocation(
        actor=staff,
        token=preview.token,
        receipt_id=str(receipt.pk),
        documents=[str(hidden.pk)],
        amounts=["10.00"],
        operation_id=preview.operation_id,
    )[0]
    reverse_preview = native_reconciliation.preview_reversal(
        actor=staff,
        receipt_id=receipt.pk,
        allocation_id=allocation.pk,
        reason=REASON,
    )
    native_reconciliation.confirm_reversal(
        actor=staff,
        token=reverse_preview.token,
        receipt_id=str(receipt.pk),
        allocation_id=str(allocation.pk),
        reason=REASON,
        operation_id=reverse_preview.operation_id,
    )
    NativeInvoiceDocument.objects.filter(pk=hidden.pk).update(
        series="LIVE-HIDDEN-REVERSED"
    )
    reader = _view_reader_client("d5hidden-reversed-reader")
    detail = reader.get(url, {"receipt": receipt.pk})
    assert detail.status_code == 200
    content = detail.content.decode()
    assert REFERENCE in content and "120.00" in content
    assert hidden.number_display not in content
    assert f'data-d5-document="{hidden.pk}"' not in content
    assert native_reconciliation.receipt_remaining(receipt) == Decimal("120.00")


def test_post_scope_missing_and_hidden_targets_share_generic_404(
    configured, scenario
):
    _records, documents, staff = scenario
    allowed, hidden = documents
    url = reverse("admin_hub:native-reconciliation")
    receipt = native_reconciliation.record_receipt(
        actor=staff,
        source=SOURCE,
        reference=REFERENCE,
        amount="120.00",
        currency="EUR",
        value_date="2026-05-08",
    )
    NativeInvoiceDocument.objects.filter(pk=hidden.pk).update(
        series="LIVE-POST-HIDDEN-SENTINEL"
    )
    admin = Client()
    admin.force_login(staff)
    missing = 1_000_000_000
    before_allocations = NativePaymentAllocation.objects.count()
    before_audits = AuditEvent.objects.count()
    requests = {
        "missing receipt": {
            "intent": "preview_allocate",
            "receipt": str(missing),
            "document": [str(allowed.pk)],
            "amount": ["10.00"],
        },
        "missing document": {
            "intent": "preview_allocate",
            "receipt": str(receipt.pk),
            "document": [str(missing)],
            "amount": ["10.00"],
        },
        "hidden document": {
            "intent": "preview_allocate",
            "receipt": str(receipt.pk),
            "document": [str(hidden.pk)],
            "amount": ["10.00"],
        },
        "missing allocation": {
            "intent": "preview_reverse",
            "receipt": str(receipt.pk),
            "allocation": str(missing),
            "reason": REASON,
        },
    }
    responses = {
        label: admin.post(url, data) for label, data in requests.items()
    }
    assert {response.status_code for response in responses.values()} == {404}
    bodies = {response.content for response in responses.values()}
    assert len(bodies) == 1
    assert bodies == {reconciliation_scope_body()}
    assert NativePaymentAllocation.objects.count() == before_allocations
    assert AuditEvent.objects.count() == before_audits


def reconciliation_scope_body() -> bytes:
    from apps.billing import native_reconciliation as service

    return service.GENERIC_NOT_FOUND_CODE.encode()


def test_recovery_hold_blocks_recording_and_preserves_receipt_count(configured, scenario):
    from apps.billing.models import RecoveryHold

    _records, _docs, staff = scenario
    RecoveryHold.objects.create()
    with pytest.raises(native_reconciliation.ReconciliationRejected, match="recovery_required"):
        native_reconciliation.record_receipt(
            actor=staff, source=SOURCE, reference=REFERENCE, amount="120",
            currency="EUR", value_date="2026-05-08",
        )
    assert not NativePaymentReceipt.objects.exists()


def test_future_receipt_is_recorded_but_unavailable_until_riga_value_date(scenario):
    from apps.billing import native_financial_register as register
    from apps.billing.native_balances import with_balances

    _records, (document, _other), staff = scenario
    with frozen("2027-01-02T23:59:59"):
        receipt = native_reconciliation.record_receipt(
            actor=staff,
            source=SOURCE,
            reference=REFERENCE,
            amount="100",
            currency="EUR",
            value_date="2027-01-03",
        )
        selection = {
            "actor": staff, "receipt_id": receipt.pk,
            "documents": [document.pk], "amounts": ["100"],
        }
        with pytest.raises(native_reconciliation.ReconciliationRejected) as exc:
            native_reconciliation.preview_allocation(**selection)
        assert exc.value.code == "receipt_value_date_pending"
        assert receipt.value_date == date(2027, 1, 3)
        client = Client()
        client.force_login(staff)
        url = reverse("admin_hub:native-reconciliation")
        detail = client.get(url, {"receipt": receipt.pk})
        assert detail.status_code == 200 and detail.context["value_date_pending"]
        assert not detail.context["can_allocate"]
        listing = client.get(url)
        assert any(
            row.pk == receipt.pk and row.value_date_pending
            for row in listing.context["receipts"]
        )
        assert NativePaymentAllocation.objects.count() == 0
        assert with_balances(NativeInvoiceDocument.objects.all()).get(
            pk=document.pk
        ).paid_to_date == Decimal("0")
        snapshot = register.build_snapshot(register.parse_bounds(
            "2027-01-02", "2027-01-02", "2027-01-02T23:59:59+02:00",
        ))
        assert [snapshot.totals[key] for key in ("receipts", "allocations", "unallocated")] == [
            Decimal("0"), Decimal("0"), Decimal("0"),
        ]

    with frozen("2027-01-03T00:00:00"):
        preview = native_reconciliation.preview_allocation(**selection)
    with frozen("2027-01-02T23:59:59"):
        with pytest.raises(native_reconciliation.ReconciliationRejected) as exc:
            native_reconciliation.confirm_allocation(
                **selection, token=preview.token, operation_id=preview.operation_id,
            )
        assert exc.value.code == "receipt_value_date_pending"
        assert NativePaymentAllocation.objects.count() == 0
    with frozen("2027-01-03T00:00:00"):
        native_reconciliation.confirm_allocation(
            **selection, token=preview.token, operation_id=preview.operation_id,
        )
        assert NativePaymentAllocation.objects.get().amount == Decimal("100")


def test_existing_premature_allocation_projects_from_value_date(configured, scenario):
    from apps.billing import native_financial_register as register
    from apps.billing.native_balances import with_balances

    _records, (document, _other), staff = scenario
    with frozen("2027-01-02T12:00:00"):
        receipt = native_reconciliation.record_receipt(
            actor=staff, source=SOURCE, reference=REFERENCE, amount="100",
            currency="EUR", value_date="2027-01-03",
        )
        allocation = NativePaymentAllocation.objects.create(
            receipt=receipt, document=document, amount=Decimal("100"),
        )
        snapshot = register.build_snapshot(register.parse_bounds(
            "2027-01-02", "2027-01-02", "2027-01-02T12:00:00+02:00",
        ))
        assert [snapshot.totals[key] for key in ("receipts", "allocations", "unallocated")] == [
            Decimal("0"), Decimal("0"), Decimal("0"),
        ]
        assert with_balances(NativeInvoiceDocument.objects.all()).get(
            pk=document.pk
        ).paid_to_date == Decimal("0")
        # Financial writes still reserve the historical allocation.
        assert native_corrections.outstanding(document) == Decimal("0")
        source = "fixture:legacy-date-evidence"
        configured.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES = {str(document.pk): {source: "verified_zero"}}
        native_corrections.record_synthetic_zero_evidence(
            document=document, actor=staff, source_id=source,
        )
        correction_balance = native_corrections.document_balance_context(document)
        assert correction_balance["outstanding_text"] == "100.00"
        assert correction_balance["reserved_text"] == "100.00"
        client = Client()
        client.force_login(staff)
        detail = client.get(reverse("admin_hub:native-reconciliation"), {"receipt": receipt.pk})
        row = next(item for item in detail.context["invoice_rows"] if item["document"].pk == document.pk)
        assert row["outstanding_text"] == "100.00"
        assert row["reserved_text"] == "100.00"
        assert not row["eligible"]
        with pytest.raises(native_corrections.CorrectionRejected) as exc:
            native_corrections.preview_document_correction(
                document=document, actor=staff, kind="credit", amount="100.00",
                reason="Synthetic correction of a reserved charge",
            )
        assert exc.value.code == "allocation_conflict"
        other_receipt = native_reconciliation.record_receipt(
            actor=staff, source=SOURCE, reference="fixture:already-valued",
            amount="100", currency="EUR", value_date="2027-01-02",
        )
        with pytest.raises(native_reconciliation.ReconciliationRejected) as exc:
            native_reconciliation.preview_allocation(
                actor=staff, receipt_id=other_receipt.pk,
                documents=[document.pk], amounts=["100.00"],
            )
        assert exc.value.code == "insufficient_outstanding"

    with frozen("2027-01-03T00:00:00"):
        snapshot = register.build_snapshot(register.parse_bounds(
            "2027-01-03", "2027-01-03", "2027-01-03T00:00:00+02:00",
        ))
        assert [snapshot.totals[key] for key in ("receipts", "allocations", "unallocated")] == [
            Decimal("200"), Decimal("100"), Decimal("100"),
        ]
        row = next(row for row in snapshot.movements if row.type == "allocation")
        assert row.evidence_id == str(allocation.pk)
        assert row.effective_date == receipt.value_date
        assert row.recorded_instant == allocation.created_at
        assert with_balances(NativeInvoiceDocument.objects.all()).get(
            pk=document.pk
        ).paid_to_date == Decimal("100")
