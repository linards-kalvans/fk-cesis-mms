from datetime import date
from decimal import Decimal

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from apps.agreements.models import Agreement
from apps.agreements.services import create_agreement_for_member, mark_agreement_signed, upload_signed_artifact
from apps.billing import native_issuance
from apps.billing.models import BillingRecord, MembershipPlan
from apps.billing.native_issuance import validate_record
from apps.members.models import Guardian, Member
from tests.agreements.test_local_lifecycle import PDF, _ready_document
from tests.billing.test_native_issuance import frozen, issue, state_hash


pytestmark = pytest.mark.django_db


@pytest.fixture
def family(django_user_model, settings):
    from apps.accounts.models import ParentAccount

    settings.LOCAL_BILLING_ENABLED = True
    account = ParentAccount.objects.create(email="import-family@example.invalid")
    guardian = Guardian.objects.create(parent_account=account)
    plan = MembershipPlan.objects.create(
        name="Fixture", season="2026/2027", is_active=True,
        annual_amount=Decimal("480"), installment_count=10,
    )
    actor = django_user_model.objects.create_superuser(username="import-staff")
    return guardian, plan, actor


def _external_child(guardian, actor, name):
    from apps.members.models import ExternalMembership

    member = Member.objects.create(full_name=name, guardian=guardian, personal_id="010100-00000")
    ExternalMembership.objects.create(
        member=member, guardian=guardian, confirmed_by=actor,
        confirmed_email=guardian.parent_account.email,
    )
    return member


def test_import_mixed_sibling_prices_and_next_registration(family):
    from apps.billing.external_members import create_external_billing, external_family_size
    from apps.billing.services import compute_family_tier

    guardian, plan, actor = family
    registered = Member.objects.create(full_name="First", guardian=guardian)
    Agreement.objects.create(
        member=registered, billing_plan=plan, state=Agreement.State.SIGNED,
        signed_at=plan.created_at, generated_at=plan.created_at,
    )
    assert external_family_size(guardian, plan, "2026-09") == 1
    imported = _external_child(guardian, actor, "Second")
    record = create_external_billing(imported, plan, "2026-09")
    assert record.sibling_discount_percent_applied == Decimal("50.00")
    assert record.first_billing_month == "2026-09"
    assert record.scheduled_installment_count == 3
    assert record.final_amount == Decimal("72.00")
    third = Member.objects.create(full_name="Third", guardian=guardian)
    Agreement.objects.create(
        member=third, billing_plan=plan, state=Agreement.State.SIGNED,
        signed_at=record.created_at, generated_at=record.created_at,
    )
    assert compute_family_tier(third, plan, date(2026, 9, 20)) == 2


def test_replacement_signing_keeps_record_and_installments(family, settings, tmp_path):
    from apps.billing.external_members import create_external_billing
    from apps.billing.services import materialize_installments

    settings.AGREEMENT_DOCUMENT_MODE = "local"
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path
    settings.NATIVE_INVOICE_SERIES = "FKC"
    settings.LOCAL_BILLING_IBAN = "LV66BANK0000000000000"
    guardian, plan, actor = family
    member = _external_child(guardian, actor, "Imported")
    record = create_external_billing(member, plan, "2026-09")
    before = [(row.pk, row.due_date, row.amount) for row in materialize_installments(record)]
    assert validate_record(record) is None

    agreement = create_agreement_for_member(member, Agreement.SigningPath.PAPER)
    assert agreement.billing_plan_id == plan.pk
    assert agreement.first_billing_month == "2026-09"
    assert validate_record(record) is None

    plan.skip_months = "7,10,12"
    plan.save(update_fields=["skip_months"])
    record.refresh_from_db()

    with frozen("2026-09-10T12:00:00"):
        invoice, created = issue(record, month="2026-09", series="FKC", actor=actor)
        assert created
        original_pdf = bytes(invoice.pdf_bytes)
        preview = state_hash(record, month="2026-10", series="FKC")
        with pytest.raises(ValueError):
            mark_agreement_signed(agreement, actor)
        assert validate_record(record) is None

        _ready_document(agreement)
        upload_signed_artifact(
            agreement, SimpleUploadedFile("signed.pdf", PDF, content_type="application/pdf"), actor,
        )
        mark_agreement_signed(agreement, actor)
        with pytest.raises(native_issuance.StalePreview):
            issue(record, month="2026-10", series="FKC", actor=actor, digest=preview)
        record.refresh_from_db()
        october, created = issue(record, month="2026-10", series="FKC", actor=actor)
        assert created
        assert october.amount == Decimal("48.00")

    invoice.refresh_from_db()
    assert bytes(invoice.pdf_bytes) == original_pdf
    record.refresh_from_db()
    assert BillingRecord.objects.filter(member=member).count() == 1
    assert record.agreement_id == agreement.pk
    assert validate_record(record).pk == agreement.pk
    assert [(row.pk, row.due_date, row.amount) for row in record.invoices.order_by("sequence")] == before
    member.external_membership.refresh_from_db()
    assert member.external_membership.replaced_at is not None


def test_renewal_uses_external_evidence_even_with_pending_agreement(family):
    from apps.billing.admin import BillingRecordAdminForm
    from apps.billing.external_members import create_external_billing
    from apps.billing.services import (
        RecomputeRefusal,
        reassign_draft_billing_record,
        recompute_billing_record,
        renew_member_billing,
    )

    guardian, plan, actor = family
    member = _external_child(guardian, actor, "Renewed")
    original = create_external_billing(member, plan, "2026-09")
    pending = create_agreement_for_member(member, Agreement.SigningPath.PAPER)
    next_plan = MembershipPlan.objects.create(
        name="Renewal", season="2027/2028", is_active=True,
        annual_amount=Decimal("480"), installment_count=10,
    )
    renewed = renew_member_billing(member, next_plan, first_billing_month="2027-01", actor=actor)
    assert renewed.external_membership_id == original.external_membership_id
    assert renewed.status == BillingRecord.Status.DRAFT
    override = BillingRecordAdminForm(
        data={"status": "confirmed", "manual_amount_override": "11", "manual_override_reason": "Fixture"},
        instance=renewed,
    )
    assert not override.is_valid()
    assert "manual_amount_override" in override.errors
    assert recompute_billing_record(renewed) == RecomputeRefusal.IMPORTED_SNAPSHOT
    with pytest.raises(ValueError, match="cannot be reassigned"):
        reassign_draft_billing_record(renewed, next_plan, first_billing_month="2027-02")
    renewed.refresh_from_db()
    assert renewed.final_amount == Decimal("480.00")
    renewed.status = BillingRecord.Status.CONFIRMED
    renewed.save(update_fields=["status"])
    assert validate_record(renewed) is None
    assert renew_member_billing(member, next_plan, actor=actor) is None

    mark_agreement_signed(pending, actor)
    for record in (original, renewed):
        record.refresh_from_db()
        assert validate_record(record).pk == pending.pk
    assert BillingRecord.objects.filter(member=member).count() == 2


def test_older_installments_stay_billable_after_newer_replacement(family, client):
    from django.urls import reverse

    from apps.billing.external_members import create_external_billing
    from apps.billing.services import renew_member_billing

    guardian, plan, actor = family
    member = _external_child(guardian, actor, "Older installments")
    original = create_external_billing(member, plan, "2026-09")
    next_plan = MembershipPlan.objects.create(
        name="Renewal", season="2027/2028", is_active=True,
        annual_amount=Decimal("480"), installment_count=10,
    )
    renewed = renew_member_billing(member, next_plan, first_billing_month="2027-01", actor=actor)
    client.force_login(actor)
    response = client.post(reverse("admin:billing_billingrecord_confirm", args=[renewed.pk]))
    assert response.status_code == 302
    pending = create_agreement_for_member(member, Agreement.SigningPath.PAPER)
    assert pending.billing_plan_id == renewed.plan_id
    mark_agreement_signed(pending, actor)
    original.refresh_from_db()
    assert original.agreement_id is None
    installment = native_issuance.select_installment(original, "2026-10", issue_date=date(2027, 1, 15))
    assert installment.amount == Decimal("48.00")

    member.guardian = Guardian.objects.create(
        parent_account=type(guardian.parent_account).objects.create(email="other-family@example.invalid"),
    )
    member.save(update_fields=["guardian"])
    original.refresh_from_db()
    renewed.refresh_from_db()
    for record in (original, renewed):
        with pytest.raises(native_issuance.IneligibleInstallment, match="agreement_requires_review"):
            validate_record(record)


def test_legacy_invoice_jobs_leave_imported_record_alone(family, settings, monkeypatch):
    from apps.billing.external_members import create_external_billing
    from apps.integrations import tasks

    guardian, plan, actor = family
    member = _external_child(guardian, actor, "Local only")
    record = create_external_billing(member, plan, "2026-09")
    settings.LOCAL_BILLING_ENABLED = False
    settings.W2_NATIVE_ONLY = False

    def unexpected(*args, **kwargs):
        pytest.fail("imported billing reached legacy queue or provider")

    monkeypatch.setattr(tasks, "async_task", unexpected)
    monkeypatch.setattr(tasks.invoice_platform, "ensure_product", unexpected)
    tasks.enqueue_push_billing_record(record.pk)
    tasks.push_billing_record(record.pk)
    tasks.enqueue_sync_billing_record_payments(record.pk)
    tasks.sync_billing_record_payments(record.pk)
    record.refresh_from_db()
    assert record.external_status == ""
    assert record.payment_status == ""


@pytest.mark.parametrize("skip_months", ("07,12", "7,12,garbage"))
def test_preview_rejects_malformed_plan_months(family, skip_months):
    from apps.billing.external_members import preview_external_billing

    _, plan, _ = family
    plan.skip_months = skip_months
    with pytest.raises(ValueError, match="invalid local billing plan"):
        preview_external_billing(plan, "2026-09", 0)


@pytest.mark.django_db(transaction=True)
def test_concurrent_renewal_refuses_stale_signing_and_allows_retry(family, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from django.db import connection, connections

    from apps.billing import external_members
    from apps.billing.services import renew_member_billing

    if connection.vendor != "postgresql":
        pytest.skip("requires independent PostgreSQL row locks")
    guardian, plan, actor = family
    member = _external_child(guardian, actor, "Concurrent renewal")
    original = external_members.create_external_billing(member, plan, "2026-09")
    pending = create_agreement_for_member(member, Agreement.SigningPath.PAPER)
    next_plan = MembershipPlan.objects.create(
        name="Renewal", season="2027/2028", is_active=True,
        annual_amount=Decimal("480"), installment_count=10,
    )
    locked_initial_cohort = Event()
    renewal_finished = Event()
    lock_records = external_members.lock_external_billing_for_signature

    def pause_after_lock(member_id):
        records = lock_records(member_id)
        locked_initial_cohort.set()
        assert renewal_finished.wait(timeout=10)
        return records

    def signing_worker():
        try:
            mark_agreement_signed(pending, actor)
        finally:
            connections.close_all()

    with monkeypatch.context() as patch:
        patch.setattr(external_members, "lock_external_billing_for_signature", pause_after_lock)
        with ThreadPoolExecutor(max_workers=1) as pool:
            signing = pool.submit(signing_worker)
            try:
                assert locked_initial_cohort.wait(timeout=10)
                renewed = renew_member_billing(
                    member, next_plan, first_billing_month="2027-01", actor=actor,
                )
            finally:
                renewal_finished.set()
            with pytest.raises(ValueError, match="external billing changed during signing"):
                signing.result(timeout=10)

    pending.refresh_from_db()
    assert pending.state == Agreement.State.GENERATED
    mark_agreement_signed(pending, actor)
    for record in (original, renewed):
        record.refresh_from_db()
        assert record.agreement_id == pending.pk


def test_hub_renewal_uses_external_evidence_and_preserves_old_schedule(family, settings):
    from apps.billing.external_members import create_external_billing
    from apps.billing.renewal import confirm_renewal, preview_renewal

    settings.NATIVE_INVOICE_SERIES = "FKC-2026"
    guardian, plan, actor = family
    child = _external_child(guardian, actor, "Renewed")
    old = create_external_billing(child, plan, "2026-01")
    original = list(old.invoices.values_list("due_date", "amount"))
    next_plan = MembershipPlan.objects.create(
        name="Renewal", season="2027/2028", is_active=True,
        annual_amount=Decimal("500"), installment_count=10,
    )
    preview = preview_renewal(actor, next_plan, "2027-09", [])
    assert preview.count == 1 and preview.total == Decimal("150")
    assert confirm_renewal(actor, next_plan, "2027-09", [], preview.token) == 1
    renewed = child.billing_records.get(plan=next_plan)
    assert renewed.status == BillingRecord.Status.CONFIRMED
    assert renewed.external_membership_id == old.external_membership_id
    assert renewed.invoices.count() == 3
    assert validate_record(renewed) is None
    assert list(old.invoices.values_list("due_date", "amount")) == original
