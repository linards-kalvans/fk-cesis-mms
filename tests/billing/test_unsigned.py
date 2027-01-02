"""A staff approval permits local issuance while a particular agreement is pending."""

from decimal import Decimal

import pymupdf
import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import PermissionDenied
from django.utils import timezone

from apps.agreements.models import Agreement
from apps.billing import native_issuance
from apps.billing.models import BillingRecord, MembershipPlan, NativeInvoiceDocument
from apps.core.models import AuditEvent
from tests.billing.test_local_issuance import SERIES, local_settings as local_settings
from tests.billing.test_native_issuance import (
    frozen,
    issue,
    native_settings as native_settings,
    scenario as scenario,
    state_hash,
)


@pytest.fixture
def unsigned_record(scenario, local_settings, native_settings):
    local_settings.NATIVE_INVOICE_SERIES = SERIES
    agreement = Agreement.objects.create(
        member=scenario.member,
        generated_at=timezone.now(),
        billing_plan=scenario.plan,
        first_billing_month=scenario.first_billing_month,
        document_backend=Agreement.DocumentBackend.LOCAL,
    )
    scenario.agreement = agreement
    scenario.save(update_fields=["agreement"])
    return scenario


@pytest.fixture
def approver(db):
    user_model = get_user_model()
    staff = user_model.objects.create_user(username="approver", is_staff=True)
    staff.user_permissions.add(*Permission.objects.filter(
        codename__in=["approve_unsigned", "change_billingrecord", "view_member"],
        content_type__app_label__in=["billing", "members"],
    ))
    return staff


def test_unsigned_approval_then_local_issue(unsigned_record, approver):
    from apps.billing.models import UnsignedBillingApproval
    from apps.billing.unsigned import approve_unsigned, pending_approvals

    record = unsigned_record
    with frozen("2026-05-05T12:00:00"):
        with pytest.raises(native_issuance.IneligibleInstallment, match="agreement_requires_review"):
            state_hash(record, series=SERIES)
        candidate, = pending_approvals(approver)
        assert candidate.record.pk == record.pk
        approval = approve_unsigned(approver, record.pk, "  Training participation confirmed.  ", candidate.token)
        assert approval.actor == approver
        assert approval.reason == "Training participation confirmed."
        assert approval.agreement_id == record.agreement_id
        assert approval.snapshot["guardian"] == record.member.guardian_id
        assert approval.snapshot["final_amount"] == "500.00"
        assert not NativeInvoiceDocument.objects.exists()
        assert record.agreement.state == Agreement.State.GENERATED
        assert record.agreement.signed_at is None
        assert not pending_approvals(approver)
        assert AuditEvent.objects.filter(
            action="unsigned_billing_approved", target_id=str(record.pk), actor=approver
        ).count() == 1

        # A replay of the same approval leaves the first reason and actor intact.
        approve_unsigned(approver, record.pk, "Different reason", candidate.token)
        assert UnsignedBillingApproval.objects.filter(billing_record=record).count() == 1
        approval.refresh_from_db()
        assert approval.reason == "Training participation confirmed."

        issuer = get_user_model().objects.create_user(username="issuer", is_staff=True)
        issuer.user_permissions.add(Permission.objects.get(codename="issue_native_invoice"))
        document, created = issue(record, series=SERIES, actor=issuer)
        assert created
        assert document.amount == Decimal("50.00")
        with pymupdf.open(stream=bytes(document.pdf_bytes), filetype="pdf") as pdf:
            assert "Rūdis Paraugs" in pdf[0].get_text()


@pytest.mark.parametrize("reason", [" ", "x" * 241])
def test_reason_required(unsigned_record, approver, reason):
    from apps.billing.models import UnsignedBillingApproval
    from apps.billing.unsigned import approve_unsigned, pending_approvals

    candidate, = pending_approvals(approver)
    with pytest.raises(ValueError):
        approve_unsigned(approver, unsigned_record.pk, reason, candidate.token)
    assert not UnsignedBillingApproval.objects.exists()


def test_stale_financial_terms_and_lifecycle(unsigned_record, approver):
    from apps.billing.models import UnsignedBillingApproval
    from apps.billing.unsigned import approve_unsigned, pending_approvals

    record = unsigned_record
    candidate, = pending_approvals(approver)
    BillingRecord.objects.filter(pk=record.pk).update(final_amount=Decimal("480.00"))
    with pytest.raises(ValueError):
        approve_unsigned(approver, record.pk, "Attendance confirmed", candidate.token)
    assert not UnsignedBillingApproval.objects.exists()
    candidate, = pending_approvals(approver)
    approve_unsigned(approver, record.pk, "Attendance confirmed", candidate.token)

    Agreement.objects.filter(pk=record.agreement_id).update(state=Agreement.State.VOID)
    with pytest.raises(native_issuance.IneligibleInstallment, match="agreement_requires_review"):
        native_issuance.validate_record(record)
    assert UnsignedBillingApproval.objects.count() == 1


def test_permissions_and_mode(unsigned_record, approver, local_settings):
    from apps.billing.models import UnsignedBillingApproval
    from apps.billing.unsigned import approve_unsigned, pending_approvals

    record = unsigned_record
    candidate, = pending_approvals(approver)
    viewer = get_user_model().objects.create_user(username="viewer", is_staff=True)
    viewer.user_permissions.add(Permission.objects.get(codename="change_billingrecord"))
    with pytest.raises(PermissionDenied):
        approve_unsigned(viewer, record.pk, "Attendance confirmed", candidate.token)
    local_settings.LOCAL_BILLING_ENABLED = False
    with pytest.raises(PermissionDenied):
        approve_unsigned(approver, record.pk, "Attendance confirmed", candidate.token)
    assert not UnsignedBillingApproval.objects.exists()


def test_prior_season_pending_agreement(unsigned_record, approver):
    from apps.billing.unsigned import approve_unsigned, pending_approvals

    record = unsigned_record
    prior = MembershipPlan.objects.create(name="Prior season", season="2025/2026", annual_amount=500)
    agreement = record.agreement
    agreement.billing_plan = prior
    agreement.first_billing_month = "2025-01"
    agreement.save(update_fields=["billing_plan", "first_billing_month"])
    candidate, = pending_approvals(approver)
    approve_unsigned(approver, record.pk, "Attendance confirmed", candidate.token)
    assert native_issuance.validate_record(record) == agreement


def test_hold_blocks_confirmation_without_consuming_preview(unsigned_record, approver, local_settings):
    from apps.billing.controls import BillingPlanningBlocked
    from apps.billing.models import UnsignedBillingApproval
    from apps.billing.unsigned import approve_unsigned, pending_approvals

    candidate, = pending_approvals(approver)
    local_settings.W2_FINANCIAL_PAUSED = True
    with pytest.raises(BillingPlanningBlocked):
        approve_unsigned(approver, unsigned_record.pk, "Attendance confirmed", candidate.token)
    assert not UnsignedBillingApproval.objects.exists()

    local_settings.W2_FINANCIAL_PAUSED = False
    assert approve_unsigned(approver, unsigned_record.pk, "Attendance confirmed", candidate.token).pk


def test_new_terms_require_new_approval_and_invoice_preview(unsigned_record, approver):
    from apps.billing.models import UnsignedBillingApproval
    from apps.billing.unsigned import approve_unsigned, pending_approvals

    record = unsigned_record
    candidate, = pending_approvals(approver)
    first = approve_unsigned(approver, record.pk, "Attendance confirmed", candidate.token)
    with frozen("2026-05-05T12:00:00"):
        original_digest = state_hash(record, series=SERIES)
        record.final_amount = Decimal("480.00")
        record.save(update_fields=["final_amount"])
        with pytest.raises(native_issuance.IneligibleInstallment, match="agreement_requires_review"):
            state_hash(record, series=SERIES)

        candidate, = pending_approvals(approver)
        revised = approve_unsigned(approver, record.pk, "Revised amount confirmed", candidate.token)
        assert revised.pk != first.pk
        assert UnsignedBillingApproval.objects.filter(billing_record=record).count() == 2

        issuer = get_user_model().objects.create_superuser(username="unsigned-adjusted-issuer")
        with pytest.raises(native_issuance.StalePreview):
            issue(record, series=SERIES, actor=issuer, digest=original_digest)
        assert not NativeInvoiceDocument.objects.exists()
        document, created = issue(record, series=SERIES, actor=issuer)
        assert created
        assert document.amount == Decimal("48.00")
        assert AuditEvent.objects.get(
            action=AuditEvent.Action.NATIVE_INVOICE_ISSUED, target_id=str(document.pk)
        ).metadata["unsigned_approval"] == revised.pk


def test_approval_is_unavailable_for_conflicting_plan_and_in_test_mode(unsigned_record, approver, local_settings):
    from apps.billing.unsigned import approve_unsigned, pending_approvals

    record = unsigned_record
    agreement = record.agreement
    first_month = agreement.first_billing_month
    agreement.first_billing_month = "2026-02"
    agreement.save(update_fields=["first_billing_month"])
    assert not pending_approvals(approver)
    agreement.first_billing_month = first_month
    agreement.save(update_fields=["first_billing_month"])

    candidate, = pending_approvals(approver)
    approve_unsigned(approver, record.pk, "Attendance confirmed", candidate.token)
    local_settings.LOCAL_BILLING_ENABLED = False
    with pytest.raises(native_issuance.IneligibleInstallment, match="agreement_requires_review"):
        native_issuance.validate_record(record)
