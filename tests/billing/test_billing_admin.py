import pytest
from decimal import Decimal

pytestmark = pytest.mark.django_db


def _member_with_app(guardian, name):
    from apps.members.models import Member
    from apps.registrations.models import RegistrationApplication

    member = Member.objects.create(full_name=name, guardian=guardian)
    RegistrationApplication.objects.create(
        approved_member=member,
    )
    return member


def test_recompute_updates_draft_after_plan_edit(active_plan, guardian):
    from apps.billing.services import create_draft_billing_for_member, recompute_billing_record

    member = _member_with_app(guardian, "Jānis")
    rec = create_draft_billing_for_member(member, agreement=None)
    assert rec.final_amount == Decimal("300.00")

    active_plan.annual_amount = Decimal("400.00")
    active_plan.save()
    recompute_billing_record(rec)
    rec.refresh_from_db()
    assert rec.base_amount == Decimal("400.00")
    assert rec.final_amount == Decimal("400.00")


def test_recompute_skips_confirmed(active_plan, guardian):
    from apps.billing.models import BillingRecord
    from apps.billing.services import create_draft_billing_for_member, recompute_billing_record

    member = _member_with_app(guardian, "Jānis")
    rec = create_draft_billing_for_member(member, agreement=None)
    rec.status = BillingRecord.Status.CONFIRMED
    rec.save()
    active_plan.annual_amount = Decimal("400.00")
    active_plan.save()
    recompute_billing_record(rec)
    rec.refresh_from_db()
    assert rec.base_amount == Decimal("300.00")  # untouched


def test_recompute_preserves_manual_override(active_plan, guardian):
    from apps.billing.services import create_draft_billing_for_member, recompute_billing_record

    member = _member_with_app(guardian, "Jānis")
    rec = create_draft_billing_for_member(member, agreement=None)
    rec.manual_amount_override = Decimal("250.00")
    rec.save()

    active_plan.annual_amount = Decimal("400.00")
    active_plan.save()
    recompute_billing_record(rec)
    rec.refresh_from_db()
    # Natural amounts re-derive from the plan, but final_amount honors the override.
    assert rec.base_amount == Decimal("400.00")
    assert rec.final_amount == Decimal("250.00")


def test_admin_registered():
    from django.contrib import admin
    from apps.billing.models import BillingRecord, MembershipPlan

    assert admin.site.is_registered(BillingRecord)
    assert admin.site.is_registered(MembershipPlan)


def test_billing_record_delete_permission_denied(active_plan, guardian, staff_client):
    """BillingRecord direct deletion is denied in the Django admin: the
    delete URL 403s and the ModelAdmin denies delete permission for any
    request user (superuser included)."""
    from django.contrib.admin.sites import AdminSite
    from django.contrib.auth.models import User
    from django.test import RequestFactory
    from django.urls import reverse

    from apps.billing.admin import BillingRecordAdmin
    from apps.billing.models import BillingRecord
    from apps.members.models import Member

    member = Member.objects.create(full_name="Delete Test", guardian=guardian)
    rec = BillingRecord.objects.create(
        member=member,
        plan=active_plan,
        season=active_plan.season,
        base_amount=active_plan.annual_amount,
        final_amount=active_plan.annual_amount,
        status=BillingRecord.Status.CONFIRMED,
    )

    # A real ModelAdmin request: has_delete_permission is False for any
    # authenticated staff user (superuser included).
    admin_obj = BillingRecordAdmin(BillingRecord, AdminSite())
    factory = RequestFactory()
    staff_user = User.objects.get(username="staff")
    request = factory.get("/")
    request.user = staff_user
    assert admin_obj.has_delete_permission(request, rec) is False
    assert admin_obj.has_delete_permission(request, None) is False
    superuser = User.objects.create_superuser(
        username="super_delete_test", email="s@example.test", password="x"
    )
    request_super = factory.get("/")
    request_super.user = superuser
    assert admin_obj.has_delete_permission(request_super, rec) is False

    # The admin delete URL is not reachable (PermissionDenied → 403).
    url = reverse("admin:billing_billingrecord_delete", args=[rec.pk])
    resp = staff_client.get(url, raise_request_exception=False)
    assert resp.status_code == 403

    # The record still exists (nothing was deleted).
    assert BillingRecord.objects.filter(pk=rec.pk).exists()


def test_membership_plan_admin_shows_schedule_fields(active_plan, staff_client):
    from django.urls import reverse

    url = reverse("admin:billing_membershipplan_change", args=[active_plan.pk])
    resp = staff_client.get(url)
    assert resp.status_code == 200
    assert b"payment_due_day" in resp.content
    assert b"skip_months" in resp.content


# ---------------------------------------------------------------------------
# P14 — Admin override: BillingRecordAdminForm validation + audit
# ---------------------------------------------------------------------------


def test_admin_form_requires_reason_for_non_null_override(active_plan, guardian):
    """P14: Setting manual_amount_override (including zero) requires a trimmed reason."""
    from apps.billing.admin import BillingRecordAdminForm
    from apps.billing.models import BillingRecord
    from apps.members.models import Member

    member = Member.objects.create(full_name="Test", guardian=guardian)
    rec = BillingRecord.objects.create(
        member=member,
        plan=active_plan,
        season=active_plan.season,
        base_amount=active_plan.annual_amount,
        final_amount=active_plan.annual_amount,
        status=BillingRecord.Status.DRAFT,
    )

    form = BillingRecordAdminForm(
        data={
            "manual_amount_override": "250.00",
            "manual_override_reason": "",
            "status": BillingRecord.Status.DRAFT,
        },
        instance=rec,
    )
    assert not form.is_valid()
    assert "manual_override_reason" in form.errors


def test_admin_form_requires_trimmed_reason(active_plan, guardian):
    """P14: Whitespace-only reason is rejected."""
    from apps.billing.admin import BillingRecordAdminForm
    from apps.billing.models import BillingRecord
    from apps.members.models import Member

    member = Member.objects.create(full_name="Test", guardian=guardian)
    rec = BillingRecord.objects.create(
        member=member,
        plan=active_plan,
        season=active_plan.season,
        base_amount=active_plan.annual_amount,
        final_amount=active_plan.annual_amount,
        status=BillingRecord.Status.DRAFT,
    )

    form = BillingRecordAdminForm(
        data={
            "manual_amount_override": "250.00",
            "manual_override_reason": "   ",
            "status": BillingRecord.Status.DRAFT,
        },
        instance=rec,
    )
    assert not form.is_valid()
    assert "manual_override_reason" in form.errors


def test_admin_form_zero_override_requires_reason(active_plan, guardian):
    """P14: Zero override also requires a reason."""
    from apps.billing.admin import BillingRecordAdminForm
    from apps.billing.models import BillingRecord
    from apps.members.models import Member

    member = Member.objects.create(full_name="Test", guardian=guardian)
    rec = BillingRecord.objects.create(
        member=member,
        plan=active_plan,
        season=active_plan.season,
        base_amount=active_plan.annual_amount,
        final_amount=active_plan.annual_amount,
        status=BillingRecord.Status.DRAFT,
    )

    form = BillingRecordAdminForm(
        data={
            "manual_amount_override": "0.00",
            "manual_override_reason": "",
            "status": BillingRecord.Status.DRAFT,
        },
        instance=rec,
    )
    assert not form.is_valid()
    assert "manual_override_reason" in form.errors


def test_admin_draft_override_updates_final_amount(active_plan, guardian, staff_client):
    """P14: Draft override updates final_amount."""
    from apps.billing.models import BillingRecord
    from apps.members.models import Member
    from django.urls import reverse

    member = Member.objects.create(full_name="Test", guardian=guardian)
    rec = BillingRecord.objects.create(
        member=member,
        plan=active_plan,
        season=active_plan.season,
        base_amount=active_plan.annual_amount,
        final_amount=active_plan.annual_amount,
        status=BillingRecord.Status.DRAFT,
    )

    url = reverse("admin:billing_billingrecord_change", args=[rec.pk])
    resp = staff_client.post(
        url,
        {
            "manual_amount_override": "250.00",
            "manual_override_reason": "Student discount",
            "status": BillingRecord.Status.DRAFT,
            "invoices-TOTAL_FORMS": "0",
            "invoices-INITIAL_FORMS": "0",
            "invoices-MIN_NUM_FORMS": "0",
            "invoices-MAX_NUM_FORMS": "0",
        },
    )
    assert resp.status_code in (200, 302)
    rec.refresh_from_db()
    assert rec.final_amount == Decimal("250.00")


def test_admin_clear_override_restores_natural(active_plan, guardian, staff_client):
    """P14: Clearing override restores natural final_amount."""
    from apps.billing.models import BillingRecord
    from apps.members.models import Member
    from django.urls import reverse

    member = Member.objects.create(full_name="Test", guardian=guardian)
    rec = BillingRecord.objects.create(
        member=member,
        plan=active_plan,
        season=active_plan.season,
        base_amount=active_plan.annual_amount,
        final_amount=Decimal("250.00"),
        manual_amount_override=Decimal("250.00"),
        manual_override_reason="Previous reason",
        status=BillingRecord.Status.DRAFT,
    )

    url = reverse("admin:billing_billingrecord_change", args=[rec.pk])
    resp = staff_client.post(
        url,
        {
            "manual_amount_override": "",
            "manual_override_reason": "",
            "status": BillingRecord.Status.DRAFT,
            "invoices-TOTAL_FORMS": "0",
            "invoices-INITIAL_FORMS": "0",
            "invoices-MIN_NUM_FORMS": "0",
            "invoices-MAX_NUM_FORMS": "0",
        },
    )
    assert resp.status_code in (200, 302)
    rec.refresh_from_db()
    assert rec.final_amount == Decimal("300.00")


def test_admin_confirmed_cannot_change_amount_or_reason(active_plan, guardian, staff_client):
    """P14: Confirmed record cannot change amount/reason."""
    from apps.billing.models import BillingRecord
    from apps.members.models import Member
    from django.urls import reverse

    member = Member.objects.create(full_name="Test", guardian=guardian)
    rec = BillingRecord.objects.create(
        member=member,
        plan=active_plan,
        season=active_plan.season,
        base_amount=active_plan.annual_amount,
        final_amount=active_plan.annual_amount,
        status=BillingRecord.Status.CONFIRMED,
    )

    url = reverse("admin:billing_billingrecord_change", args=[rec.pk])
    resp = staff_client.post(
        url,
        {
            "manual_amount_override": "250.00",
            "manual_override_reason": "Should not work",
            "status": BillingRecord.Status.CONFIRMED,
            "invoices-TOTAL_FORMS": "0",
            "invoices-INITIAL_FORMS": "0",
            "invoices-MIN_NUM_FORMS": "0",
            "invoices-MAX_NUM_FORMS": "0",
        },
    )
    rec.refresh_from_db()
    # Confirmed: override not applied.
    assert rec.manual_amount_override is None
    assert rec.final_amount == Decimal("300.00")


def test_admin_confirmed_cannot_change_reason_only(active_plan, guardian, staff_client):
    """P14: Confirmed record cannot change reason even if amount unchanged."""
    from apps.billing.models import BillingRecord
    from apps.members.models import Member
    from django.urls import reverse

    member = Member.objects.create(full_name="Test", guardian=guardian)
    rec = BillingRecord.objects.create(
        member=member,
        plan=active_plan,
        season=active_plan.season,
        base_amount=active_plan.annual_amount,
        final_amount=active_plan.annual_amount,
        manual_amount_override=Decimal("250.00"),
        manual_override_reason="Original reason",
        status=BillingRecord.Status.CONFIRMED,
    )

    url = reverse("admin:billing_billingrecord_change", args=[rec.pk])
    resp = staff_client.post(
        url,
        {
            "manual_amount_override": "250.00",  # Same amount.
            "manual_override_reason": "Changed reason",  # Different reason.
            "status": BillingRecord.Status.CONFIRMED,
            "invoices-TOTAL_FORMS": "0",
            "invoices-INITIAL_FORMS": "0",
            "invoices-MIN_NUM_FORMS": "0",
            "invoices-MAX_NUM_FORMS": "0",
        },
    )
    rec.refresh_from_db()
    # Confirmed: reason not changed.
    assert rec.manual_override_reason == "Original reason"


def test_admin_refused_save_reports_error_without_success_or_change_log(
    active_plan, guardian, staff_client
):
    """A save refused under the row lock must not claim success or write an
    admin ChangeLog entry: nothing was written.

    The refusal is reached through the real change form: a CONFIRMED record is
    posted back as DRAFT (the form accepts it because the override fields are
    unchanged) and the locked ``save_model`` re-check refuses the downgrade.
    """
    from django.contrib.admin.models import LogEntry
    from django.urls import reverse

    from apps.billing.models import BillingRecord
    from apps.members.models import Member

    member = Member.objects.create(full_name="Refusal Test", guardian=guardian)
    rec = BillingRecord.objects.create(
        member=member,
        plan=active_plan,
        season=active_plan.season,
        base_amount=active_plan.annual_amount,
        final_amount=active_plan.annual_amount,
        status=BillingRecord.Status.CONFIRMED,
    )

    url = reverse("admin:billing_billingrecord_change", args=[rec.pk])
    response = staff_client.post(
        url,
        {
            "manual_amount_override": "",
            "manual_override_reason": "",
            "status": BillingRecord.Status.DRAFT,
            "invoices-TOTAL_FORMS": "0",
            "invoices-INITIAL_FORMS": "0",
            "invoices-MIN_NUM_FORMS": "0",
            "invoices-MAX_NUM_FORMS": "0",
        },
        follow=True,
    )

    body = response.content.decode()
    assert response.status_code == 200
    assert "Apstiprinātu ierakstu nevar pārvērst melnrakstā." in body
    assert "was changed successfully" not in body
    assert not LogEntry.objects.filter(object_id=str(rec.pk)).exists()

    rec.refresh_from_db()
    assert rec.status == BillingRecord.Status.CONFIRMED


def test_admin_successful_save_still_reports_and_logs(
    active_plan, guardian, staff_client
):
    """Control for the refusal path: a real change keeps the normal success
    banner and admin ChangeLog entry."""
    from django.contrib.admin.models import LogEntry
    from django.urls import reverse

    from apps.billing.models import BillingRecord
    from apps.members.models import Member

    member = Member.objects.create(full_name="Success Test", guardian=guardian)
    rec = BillingRecord.objects.create(
        member=member,
        plan=active_plan,
        season=active_plan.season,
        base_amount=active_plan.annual_amount,
        final_amount=active_plan.annual_amount,
        status=BillingRecord.Status.DRAFT,
    )

    url = reverse("admin:billing_billingrecord_change", args=[rec.pk])
    response = staff_client.post(
        url,
        {
            "manual_amount_override": "250.00",
            "manual_override_reason": "Student discount",
            "status": BillingRecord.Status.DRAFT,
            "invoices-TOTAL_FORMS": "0",
            "invoices-INITIAL_FORMS": "0",
            "invoices-MIN_NUM_FORMS": "0",
            "invoices-MAX_NUM_FORMS": "0",
        },
        follow=True,
    )

    body = response.content.decode()
    assert response.status_code == 200
    assert "was changed successfully" in body
    assert LogEntry.objects.filter(object_id=str(rec.pk)).exists()


def test_admin_override_audit_emitted(active_plan, guardian, staff_client):
    """P14: Successful admin save emits BILLING_RECORD_AMOUNT_OVERRIDDEN audit."""
    from apps.billing.models import BillingRecord
    from apps.core.models import AuditEvent
    from apps.members.models import Member
    from django.urls import reverse

    member = Member.objects.create(full_name="Test", guardian=guardian)
    rec = BillingRecord.objects.create(
        member=member,
        plan=active_plan,
        season=active_plan.season,
        base_amount=active_plan.annual_amount,
        final_amount=active_plan.annual_amount,
        status=BillingRecord.Status.DRAFT,
    )

    url = reverse("admin:billing_billingrecord_change", args=[rec.pk])
    resp = staff_client.post(
        url,
        {
            "manual_amount_override": "250.00",
            "manual_override_reason": "Student discount",
            "status": BillingRecord.Status.DRAFT,
            "invoices-TOTAL_FORMS": "0",
            "invoices-INITIAL_FORMS": "0",
            "invoices-MIN_NUM_FORMS": "0",
            "invoices-MAX_NUM_FORMS": "0",
        },
    )
    assert resp.status_code in (200, 302)

    # Assert changed amount.
    rec.refresh_from_db()
    assert rec.final_amount == Decimal("250.00")

    audit = AuditEvent.objects.filter(
        action=str(AuditEvent.Action.BILLING_RECORD_AMOUNT_OVERRIDDEN),
        target_id=rec.pk,
    ).first()
    assert audit is not None

    # Assert actor is staff_client user.
    from django.contrib.auth.models import User
    staff_user = User.objects.get(username="staff")
    assert audit.actor == staff_user

    # Metadata contains old/new override, no reason text.
    assert "old_override" in audit.metadata
    assert "new_override" in audit.metadata
    assert "reason" not in audit.metadata

    # Assert no free-text behavior — "Student discount" not in metadata.
    assert "Student discount" not in str(audit.metadata)


def test_pause_refuses_direct_admin_plan_delete_and_billing_override(
    active_plan, guardian, staff_client, settings
):
    from django.urls import reverse

    from apps.billing.models import BillingRecord, MembershipPlan
    from apps.members.models import Member

    member = Member.objects.create(full_name="Synthetic test", guardian=guardian)
    record = BillingRecord.objects.create(
        member=member,
        plan=active_plan,
        season=active_plan.season,
        base_amount=active_plan.annual_amount,
        final_amount=active_plan.annual_amount,
        status=BillingRecord.Status.DRAFT,
    )
    settings.W2_FINANCIAL_PAUSED = True
    response = staff_client.post(
        reverse("admin:billing_billingrecord_change", args=[record.pk]),
        {
            "manual_amount_override": "250.00",
            "manual_override_reason": "Synthetic override",
            "status": BillingRecord.Status.DRAFT,
            "invoices-TOTAL_FORMS": "0",
            "invoices-INITIAL_FORMS": "0",
            "invoices-MIN_NUM_FORMS": "0",
            "invoices-MAX_NUM_FORMS": "0",
        },
        follow=True,
    )
    record.refresh_from_db()
    assert record.manual_amount_override is None
    assert "Finanšu darbības ir apturētas".encode() in response.content
    assert staff_client.post(
        reverse("admin:billing_membershipplan_delete", args=[active_plan.pk]),
        {"post": "yes"},
    ).status_code == 403
    assert MembershipPlan.objects.filter(pk=active_plan.pk).exists()


def test_bulk_delete_rechecks_after_confirmation(active_plan, staff_client, monkeypatch, settings):
    from django.contrib.admin.models import LogEntry
    from django.urls import reverse

    from apps.billing.admin import MembershipPlanAdmin
    from apps.billing.models import MembershipPlan

    original = MembershipPlanAdmin.log_deletions

    def pause_after_log(self, request, queryset):
        original(self, request, queryset)
        settings.W2_FINANCIAL_PAUSED = True

    monkeypatch.setattr(MembershipPlanAdmin, "log_deletions", pause_after_log)
    count = LogEntry.objects.count()
    response = staff_client.post(
        reverse("admin:billing_membershipplan_changelist"),
        {"action": "delete_selected", "post": "yes", "_selected_action": active_plan.pk},
    )
    assert response.status_code == 403
    assert MembershipPlan.objects.filter(pk=active_plan.pk).exists()
    assert LogEntry.objects.count() == count


def test_recompute_refuses_allocation_scope_conflict(active_plan, guardian, monkeypatch):
    from apps.billing import controls, services

    member = _member_with_app(guardian, "Sintētisks")
    record = services.create_draft_billing_for_member(member, agreement=None)
    active_plan.annual_amount = Decimal("400.00")
    active_plan.save()
    monkeypatch.setattr(controls, "allocation_scope_conflict", lambda: True)
    assert services.recompute_billing_record(record) == "allocation_scope_conflict"
    record.refresh_from_db()
    assert record.final_amount == Decimal("300.00")
