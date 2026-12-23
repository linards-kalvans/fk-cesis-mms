import pytest
from decimal import Decimal
from unittest.mock import patch

pytestmark = pytest.mark.django_db


def _record(active_plan, guardian, status, external_status=""):
    from apps.members.models import Member
    from apps.billing.models import BillingRecord

    member = Member.objects.create(full_name="Jānis", guardian=guardian)
    return BillingRecord.objects.create(
        member=member, plan=active_plan, season="2026/2027",
        base_amount=Decimal("300.00"), final_amount=Decimal("300.00"),
        status=status, external_status=external_status,
    )


def test_action_enqueues_only_confirmed(active_plan, guardian):
    from django.contrib.admin.sites import AdminSite
    from apps.billing.admin import BillingRecordAdmin
    from apps.billing.models import BillingRecord

    confirmed = _record(active_plan, guardian, BillingRecord.Status.CONFIRMED)
    draft = _record(active_plan, guardian, BillingRecord.Status.DRAFT)

    admin = BillingRecordAdmin(BillingRecord, AdminSite())
    request = type("R", (), {"user": None, "META": {}})()
    with patch("apps.integrations.tasks.enqueue_push_billing_record") as enqueue, \
         patch.object(admin, "message_user"):
        admin.push_to_invoice_ninja(request, BillingRecord.objects.all())

    called_ids = {c.args[0] for c in enqueue.call_args_list}
    assert called_ids == {confirmed.pk}


def test_action_skips_a_pending_claim_without_auditing(active_plan, guardian):
    """A committed push claim is not re-enqueued, not counted as pushed, and
    not audited as a new push trigger."""
    from django.contrib.admin.sites import AdminSite

    from apps.billing.admin import BillingRecordAdmin
    from apps.billing.models import BillingRecord
    from apps.core.models import AuditEvent

    pending = _record(
        active_plan,
        guardian,
        BillingRecord.Status.CONFIRMED,
        external_status="pending",
    )

    record_admin = BillingRecordAdmin(BillingRecord, AdminSite())
    request = type("R", (), {"user": None, "META": {}})()
    with patch("apps.integrations.tasks.enqueue_push_billing_record") as enqueue, \
         patch.object(record_admin, "message_user") as message_user:
        record_admin.push_to_invoice_ninja(
            request, BillingRecord.objects.filter(pk=pending.pk)
        )

    enqueue.assert_not_called()
    message = message_user.call_args.args[1]
    assert "Jau notiek: 1." in message
    assert not AuditEvent.objects.filter(
        action=str(AuditEvent.Action.BILLING_PUSH_TRIGGERED),
        target_id=str(pending.pk),
    ).exists()


def test_action_skips_already_synced(active_plan, guardian):
    """A confirmed record already pushed (external_status='synced') is not
    re-enqueued; a confirmed record that previously failed still is (retry)."""
    from django.contrib.admin.sites import AdminSite
    from apps.billing.admin import BillingRecordAdmin
    from apps.billing.models import BillingRecord

    synced = _record(active_plan, guardian, BillingRecord.Status.CONFIRMED, external_status="synced")
    failed = _record(active_plan, guardian, BillingRecord.Status.CONFIRMED, external_status="failed")

    admin = BillingRecordAdmin(BillingRecord, AdminSite())
    request = type("R", (), {"user": None, "META": {}})()
    with patch("apps.integrations.tasks.enqueue_push_billing_record") as enqueue, \
         patch.object(admin, "message_user"):
        admin.push_to_invoice_ninja(request, BillingRecord.objects.all())

    called_ids = {c.args[0] for c in enqueue.call_args_list}
    assert called_ids == {failed.pk}
