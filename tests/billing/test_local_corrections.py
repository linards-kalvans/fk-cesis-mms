"""Regression coverage for staff corrections in the local billing profile."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from threading import Barrier
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection, connections
from django.urls import reverse
from django.utils import timezone

from apps.agreements.models import Agreement, AgreementLifecycleEvent
from apps.billing import native_corrections, native_financial_register, native_issuance
from apps.billing.models import (
    BillingInvoice,
    NativeInvoiceCorrection,
    NativeInvoiceDeliveryAttempt,
    NativeInvoiceDocument,
    NativeInvoicePaymentEvidence,
    NativeInvoiceTerminationEvidence,
    NativePaymentAllocation,
    NativePaymentAllocationReversal,
    NativePaymentReceipt,
)
from apps.core.models import AuditEvent
from tests.billing.test_native_delivery import body, parent_client, parent_url
from tests.billing.test_native_issuance import (
    frozen,
    issue,
    native_settings as native_settings,
    scenario as scenario,
)

pytestmark = pytest.mark.django_db

SERIES = "FKC-2026"
REASON = "Synthetic correction"


@pytest.fixture
def local_profile(native_settings):
    native_settings.LOCAL_BILLING_ENABLED = True
    native_settings.LOCAL_BILLING_IBAN = "LV66BANK0000000000000"
    native_settings.NATIVE_INVOICE_SERIES = SERIES
    native_settings.W2_NATIVE_ONLY = True
    native_settings.W2_OPERATIONS_READY = True
    native_settings.W2_ISSUANCE_ENABLED = True
    native_settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = False
    native_settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {"local:manual": "Synthetic manual receipt"}
    return native_settings


@pytest.fixture
def local_document(local_profile, scenario, admin_user):
    with frozen("2026-05-05T12:00:00"):
        document, created = issue(scenario, series=SERIES, actor=admin_user)
    assert created
    return document


def staff_with_permission(codename):
    actor = get_user_model().objects.create_user(username=codename, is_staff=True)
    actor.user_permissions.add(Permission.objects.get(content_type__app_label="billing", codename=codename))
    return actor


def preview(document, actor, *, kind="credit", amount="20.00", unpaid_confirmed=True):
    return native_corrections.preview_document_correction(
        document=document,
        actor=actor,
        kind=kind,
        amount=amount,
        reason=REASON,
        unpaid_confirmed=unpaid_confirmed,
    )


def confirm(document, actor, token):
    return native_corrections.confirm_document_correction(
        document_id=document.pk, actor=actor, token=token
    )


def test_local_credit_preserves_original(local_document):
    actor = staff_with_permission("correct_local_invoice")
    original_pdf = bytes(local_document.pdf_bytes)
    original_number = local_document.number_display
    original_hash = local_document.sha256
    with frozen("2026-05-06T12:00:00"):
        result = confirm(local_document, actor, preview(local_document, actor).token)
        register = native_financial_register.build_snapshot(
            native_financial_register.parse_bounds("2026-05-01", "2026-05-31")
        )

    correction, = result.corrections
    assert correction.kind == "credit"
    assert correction.amount == Decimal("20.00")
    assert correction.actor_id == actor.pk
    assert correction.reason == REASON
    assert native_corrections.outstanding(local_document) == Decimal("30.00")
    assert register.totals["outstanding"] == Decimal("30.00")
    assert [(row.type, row.amount) for row in register.movements] == [
        ("invoice", Decimal("50.00")), ("credit", Decimal("-20.00")),
    ]
    assert not NativeInvoicePaymentEvidence.objects.filter(document=local_document).exists()
    audit = AuditEvent.objects.get(action="native_invoice_correction", target_id=str(correction.pk))
    assert audit.actor_id == actor.pk
    assert audit.metadata["local_series"] == SERIES
    assert audit.metadata["unpaid_confirmed"] is True
    assert REASON not in str(audit.metadata)

    local_document.refresh_from_db()
    assert local_document.amount == Decimal("50.00")
    assert local_document.number_display == original_number
    assert local_document.sha256 == original_hash
    assert bytes(local_document.pdf_bytes) == original_pdf
    portal = parent_client(local_document.billing_record.member.guardian.parent_account)
    home = portal.get(reverse("registrations:parent-portal"))
    assert home.context["native_summary"]["balance"] == Decimal("30.00")
    assert body(portal.get(parent_url(local_document))) == original_pdf


def test_local_credit_replay_changes_neither_ledger_nor_audit(local_document, admin_user):
    token = preview(local_document, admin_user).token
    confirm(local_document, admin_user, token)
    audit_count = AuditEvent.objects.count()
    with pytest.raises(native_corrections.CorrectionRejected):
        confirm(local_document, admin_user, token)
    assert NativeInvoiceCorrection.objects.filter(document=local_document).count() == 1
    assert AuditEvent.objects.count() == audit_count
    assert native_corrections.outstanding(local_document) == Decimal("30.00")


def test_local_credit_requires_staff_attestation_and_separate_permission(local_document, admin_user):
    test_operator = staff_with_permission("correct_native_invoice")
    with pytest.raises(native_corrections.CorrectionRejected, match="correction_forbidden"):
        preview(local_document, test_operator)
    with pytest.raises(native_corrections.CorrectionRejected):
        preview(local_document, admin_user, unpaid_confirmed=False)
    assert not NativeInvoiceCorrection.objects.exists()


@pytest.mark.parametrize(("kind", "amount"), [("void", "50.00"), ("credit", "20.00")])
def test_local_correction_will_not_confirm_after_delivery_is_reserved(local_document, admin_user, kind, amount):
    token = preview(local_document, admin_user, kind=kind, amount=amount).token
    NativeInvoiceDeliveryAttempt.objects.create(
        document=local_document, status=NativeInvoiceDeliveryAttempt.Status.PENDING, requested_by=admin_user
    )
    with pytest.raises(native_corrections.CorrectionRejected):
        confirm(local_document, admin_user, token)
    with pytest.raises(native_corrections.CorrectionRejected):
        preview(local_document, admin_user, kind=kind, amount=amount)
    assert not NativeInvoiceCorrection.objects.exists()
    assert native_corrections.outstanding(local_document) == Decimal("50.00")


def test_local_void_is_atomic_and_sets_outstanding_to_zero(local_document, admin_user):
    token = preview(local_document, admin_user, kind="void", amount="50.00").token
    with patch("apps.billing.native_corrections.append_correction_audit", side_effect=RuntimeError("audit failure")):
        with pytest.raises(RuntimeError, match="audit failure"):
            confirm(local_document, admin_user, token)
    assert not NativeInvoiceCorrection.objects.exists()
    assert native_corrections.outstanding(local_document) == Decimal("50.00")

    result = confirm(local_document, admin_user, token)
    assert result.corrections[0].kind == "void"
    assert native_corrections.outstanding(local_document) == Decimal("0.00")


@pytest.mark.parametrize("reversed_payment", [False, True])
def test_local_credit_requires_fresh_preview_after_payment_activity(local_document, admin_user, reversed_payment):
    token = preview(local_document, admin_user).token
    receipt = NativePaymentReceipt.objects.create(
        source="local:manual", reference="synthetic", amount="10.00", value_date=date(2026, 5, 6),
    )
    allocation = NativePaymentAllocation.objects.create(
        document=local_document, receipt=receipt, amount="10.00", actor=admin_user,
    )
    if reversed_payment:
        NativePaymentAllocationReversal.objects.create(allocation=allocation, actor=admin_user, reason=REASON)
    with pytest.raises(native_corrections.CorrectionRejected):
        confirm(local_document, admin_user, token)
    assert not NativeInvoiceCorrection.objects.exists()
    if not reversed_payment:
        with pytest.raises(native_corrections.CorrectionRejected):
            preview(local_document, admin_user)
        assert native_corrections.net_valid_allocations(local_document) == Decimal("10.00")
    else:
        assert native_corrections.net_valid_allocations(local_document) == Decimal("0.00")


def test_local_corrections_refuse_test_series_and_synthetic_evidence(scenario, admin_user, native_settings):
    with frozen("2026-05-05T12:00:00"):
        document, _ = issue(scenario, actor=admin_user)
    native_settings.LOCAL_BILLING_ENABLED = True
    native_settings.NATIVE_INVOICE_SERIES = SERIES
    native_settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = False

    with pytest.raises(native_corrections.CorrectionRejected):
        preview(document, admin_user)
    with pytest.raises(PermissionError):
        native_corrections.record_synthetic_zero_evidence(
            document=document, actor=admin_user, source_id="fixture:zero"
        )
    assert not NativeInvoiceCorrection.objects.exists()


def test_synthetic_payment_evidence_does_not_authorize_local_credit(local_document, admin_user, local_profile):
    source_id = "fixture:zero"
    local_profile.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = True
    local_profile.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES = {str(local_document.pk): {source_id: "verified_zero"}}
    with pytest.raises(PermissionError):
        native_corrections.record_synthetic_zero_evidence(
            document=local_document, actor=admin_user, source_id=source_id
        )
    NativeInvoicePaymentEvidence.objects.create(
        document=local_document, actor=admin_user, source_id=source_id, state="verified_zero",
    )
    with pytest.raises(native_corrections.CorrectionRejected, match="conflicting_payment_evidence"):
        preview(local_document, admin_user)
    assert not NativeInvoiceCorrection.objects.exists()


def record_local_termination(record, *, mismatched_event_date=False):
    member = record.member
    effective_date = date(2026, 4, 30)
    record.agreement = Agreement.objects.create(
        member=member,
        billing_plan=record.plan,
        first_billing_month=record.first_billing_month,
        generated_at=timezone.now(),
        state=Agreement.State.DISCONTINUED,
        is_current=True,
    )
    record.save(update_fields=["agreement"])
    member.status = member.Status.DISCONTINUED
    member.discontinued_effective_date = effective_date
    member.discontinued_at = timezone.now()
    member.discontinuation_reason = REASON
    member.save()
    AgreementLifecycleEvent.objects.create(
        agreement=record.agreement,
        event_type="discontinued",
        effective_date=date(2026, 4, 29) if mismatched_event_date else effective_date,
        note=REASON,
        actor_label="staff",
    )


@pytest.mark.parametrize("mismatched_event_date", [False, True])
def test_local_termination_credits_issued_and_cancels_only_selected_future_months(
    local_document, admin_user, mismatched_event_date,
):
    record = local_document.billing_record
    with frozen("2026-05-06T12:00:00"):
        record_local_termination(record, mismatched_event_date=mismatched_event_date)
        plan = dict(native_issuance.installment_obligations(record))
        months = ["2026-05", "2026-06"]
        with pytest.raises(native_corrections.CorrectionRejected):
            native_corrections.preview_termination_correction(
                record=record, actor=admin_user, covered_months=months, reason=REASON,
                unpaid_confirmed=False,
            )
        if mismatched_event_date:
            with pytest.raises(native_corrections.CorrectionRejected):
                native_corrections.preview_termination_correction(
                    record=record, actor=admin_user, covered_months=months, reason=REASON,
                    unpaid_confirmed=True,
                )
            assert not NativeInvoiceCorrection.objects.exists()
            return
        proposed = native_corrections.preview_termination_correction(
            record=record, actor=admin_user, covered_months=months, reason=REASON,
            unpaid_confirmed=True,
        )
        assert [(item.month, item.kind) for item in proposed.items] == [
            ("2026-05", "credit"), ("2026-06", "cancel"),
        ]
        result = native_corrections.confirm_termination_correction(
            record_id=record.pk, actor=admin_user, token=proposed.token
        )
        with pytest.raises(native_corrections.CorrectionRejected):
            native_corrections.confirm_termination_correction(
                record_id=record.pk, actor=admin_user, token=proposed.token
            )
        assert len(result.corrections) == 2
        assert not NativeInvoiceTerminationEvidence.objects.filter(record=record).exists()
        assert native_corrections.outstanding(local_document) == Decimal("0.00")
        assert not record.invoices.exists()
        del plan["2026-06"]
        assert native_issuance.installment_obligations(record) == plan


@pytest.mark.parametrize("duplicate_month", [False, True])
def test_local_termination_resolves_stored_installment_by_month(
    scenario, local_profile, admin_user, duplicate_month,
):
    with frozen("2026-05-06T12:00:00"):
        record_local_termination(scenario)
        month = date(2026, 6, 1)
        installment = BillingInvoice.objects.create(
            billing_record=scenario, sequence=1, due_date=month, covered_month=month, amount="50.00",
        )
        other_month = month if duplicate_month else date(2026, 8, 1)
        other = BillingInvoice.objects.create(
            billing_record=scenario, sequence=2, due_date=other_month, covered_month=other_month, amount="50.00",
        )

        def preview_month():
            return native_corrections.preview_termination_correction(
                record=scenario, actor=admin_user, covered_months=["2026-06"], reason=REASON,
            )

        if duplicate_month:
            with pytest.raises(native_corrections.CorrectionRejected):
                preview_month()
            assert not NativeInvoiceCorrection.objects.exists()
            assert not scenario.invoices.exclude(cancelled_at=None).exists()
            return

        proposed = preview_month()
        assert proposed.items[0].installment_id == installment.pk
        result = native_corrections.confirm_termination_correction(
            record_id=scenario.pk, actor=admin_user, token=proposed.token
        )
        event, = result.corrections
        assert event.kind == "cancel"
        assert event.installment_id == installment.pk
        assert event.local_series == SERIES
        installment.refresh_from_db()
        other.refresh_from_db()
        assert installment.cancelled_at is not None
        assert other.cancelled_at is None


def test_local_credit_refuses_corrupt_invoice_evidence(local_document, admin_user):
    token = preview(local_document, admin_user).token
    NativeInvoiceDocument.objects.filter(pk=local_document.pk).update(pdf_bytes=b"corrupted")
    local_document.refresh_from_db()
    with pytest.raises(native_corrections.CorrectionRejected, match="evidence_integrity"):
        preview(local_document, admin_user)
    with pytest.raises(native_corrections.CorrectionRejected, match="evidence_integrity"):
        confirm(local_document, admin_user, token)
    assert not NativeInvoiceCorrection.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_concurrent_local_credit_confirmation_writes_once(local_document, admin_user):
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL row locks")

    token = preview(local_document, admin_user).token
    ready = Barrier(2)

    def submit():
        try:
            actor = get_user_model().objects.get(pk=admin_user.pk)
            ready.wait(timeout=10)
            try:
                confirm(local_document, actor, token)
            except native_corrections.CorrectionRejected:
                return "refused"
            return "applied"
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(submit)
        second = pool.submit(submit)
        assert sorted([first.result(timeout=15), second.result(timeout=15)]) == ["applied", "refused"]
    correction = NativeInvoiceCorrection.objects.get(document=local_document)
    assert AuditEvent.objects.filter(action="native_invoice_correction", target_id=str(correction.pk)).count() == 1
    assert native_corrections.outstanding(local_document) == Decimal("30.00")


def test_local_legacy_discontinuation_cannot_bypass_correction(scenario, local_profile):
    from apps.billing.services import DiscontinuationInvoiceError, create_discontinuation_adjustments

    row = BillingInvoice.objects.create(
        billing_record=scenario, sequence=1, due_date=date(2026, 6, 1), amount="50.00",
    )
    with pytest.raises(DiscontinuationInvoiceError, match="Pārtraukšanas korekcija"):
        create_discontinuation_adjustments(scenario.member, None, [row.pk], REASON)
    row.refresh_from_db()
    assert row.cancelled_at is None
    assert not NativeInvoiceCorrection.objects.exists()


def test_local_credit_rechecks_receipt_reference_after_preview(local_document, admin_user):
    from apps.billing.models import NativeReceiptClassification

    token = preview(local_document, admin_user).token
    receipt = NativePaymentReceipt.objects.create(
        source="local:bank", reference="synthetic", amount="50.00", value_date=date(2026, 5, 6),
    )
    NativeReceiptClassification.objects.create(
        receipt=receipt, document=local_document, actor=admin_user, action="import",
        kind="invoice", reason="Synthetic reference",
    )
    with pytest.raises(native_corrections.CorrectionRejected, match="stale_preview"):
        confirm(local_document, admin_user, token)
    assert not NativeInvoiceCorrection.objects.exists()


def test_local_credit_limits_and_pause(local_document, local_profile, admin_user):
    confirm(local_document, admin_user, preview(local_document, admin_user).token)
    with pytest.raises(native_corrections.CorrectionRejected, match="insufficient_outstanding"):
        preview(local_document, admin_user, amount="30.01")
    with pytest.raises(native_corrections.CorrectionRejected, match="existing_correction_blocks_void"):
        preview(local_document, admin_user, kind="void", amount="30.00")
    second = preview(local_document, admin_user, amount="30.00")
    local_profile.W2_FINANCIAL_PAUSED = True
    with pytest.raises(native_corrections.CorrectionRejected, match="financial_paused"):
        confirm(local_document, admin_user, second.token)
    assert native_corrections.outstanding(local_document) == Decimal("30")
    local_profile.W2_FINANCIAL_PAUSED = False
    confirm(local_document, admin_user, second.token)
    assert native_corrections.outstanding(local_document) == Decimal("0")


def test_family_corrections_without_registration(local_document, admin_client, client, scenario):
    from tests.support import make_guardian
    from apps.registrations.models import RegistrationApplication

    assert not RegistrationApplication.objects.filter(approved_member=scenario.member).exists()
    guardian = scenario.member.guardian
    family = reverse("admin:members_guardian_family_hub", args=[guardian.pk])
    page = admin_client.get(family)
    assert page.status_code == 200
    assert "Korekcija" in page.content.decode()
    correction = reverse("admin_hub:family-correction", args=[guardian.pk, local_document.pk])
    termination = reverse("admin_hub:family-termination-correction", args=[guardian.pk, scenario.pk])
    for link in (correction, termination):
        assert link.encode() in page.content
        assert admin_client.get(link).status_code == 200
    foreign = make_guardian(full_name="Other", email="another@example.invalid")
    for route, pk in (("family-correction", local_document.pk), ("family-termination-correction", scenario.pk)):
        assert admin_client.get(reverse(f"admin_hub:{route}", args=[foreign.pk, pk])).status_code == 404
    client.force_login(staff_with_permission("correct_local_invoice"))
    assert client.get(correction).status_code == 404
    result = admin_client.post(correction, {
        "intent": "preview", "kind": "credit", "amount": "10.00",
        "unpaid_confirmed": "yes", "reason": REASON,
    })
    assert result.status_code == 200
    assert admin_client.post(correction, {
        "intent": "confirm", "preview_token": result.context["preview"].token,
    }).status_code == 200
    assert native_corrections.outstanding(local_document) == Decimal("40")
