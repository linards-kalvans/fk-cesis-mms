"""Regression coverage for individual discounts in local billing."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from unittest.mock import patch

import pymupdf
import pytest
from django.contrib.auth.models import Permission
from django.core import signing
from django.db import connection, connections
from django.forms.models import model_to_dict
from django.test import Client
from django.urls import reverse

from apps.billing import discounts, native_batch, native_corrections, native_issuance
from apps.billing.external_members import create_external_billing
from apps.billing.models import LocalDiscount, NativeInvoiceDocument
from apps.billing.services import materialize_installments
from apps.core.models import AuditEvent
from apps.members.models import ExternalMembership, Member
from tests.billing.test_local_corrections import (
    local_profile as local_profile,
    record_local_termination,
)
from tests.billing.test_native_issuance import (
    frozen,
    issue,
    native_settings as native_settings,
    scenario as scenario,
)

pytestmark = pytest.mark.django_db

NOW = "2026-05-05T12:00:00"
SERIES = "FKC-2026"
MAY = "2026-05"
JUNE = "2026-06"
REASON = "Approved individual rate"


@pytest.fixture
def imported(scenario, admin_user, local_profile):
    scenario.plan.is_active = True
    scenario.plan.save(update_fields=["is_active"])
    member = Member.objects.create(
        full_name="Otra Parauga", guardian=scenario.member.guardian, personal_id="020200-00000",
    )
    ExternalMembership.objects.create(
        member=member,
        guardian=member.guardian,
        confirmed_by=admin_user,
        confirmed_email=member.guardian.parent_account.email,
    )
    return create_external_billing(member, scenario.plan, MAY)


@pytest.fixture
def discount_staff(django_user_model):
    user = django_user_model.objects.create_user(username="discount-operator", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(content_type__app_label="billing", codename="change_billingrecord")
    )
    return user


def preview(actor, *records, start=MAY, end=MAY, kind="percent", value="25"):
    return discounts.preview(
        actor=actor,
        record_ids=[record.pk for record in records],
        start=start,
        end=end,
        kind=kind,
        value=Decimal(value),
        reason=REASON,
    )


def test_confirm_bulk_discount_changes_issued_total_for_derived_and_imported_rows(
    scenario, imported, discount_staff, admin_user, local_profile
):
    records = (scenario, imported)
    original_final_totals = [record.final_amount for record in records]
    with frozen(NOW):
        old_batch = native_batch.build_preview(
            month=MAY, record_ids=[record.pk for record in records], series=SERIES
        )
        proposal = preview(discount_staff, *records, end=JUNE)
        assert not LocalDiscount.objects.exists()
        assert len(proposal.rows) == 4
        expected = {}
        for record in records:
            original = native_issuance.installment_obligations(record)
            for month in (MAY, JUNE):
                amount = original[month]
                expected[record.pk, month] = (amount, (amount * Decimal("0.75")).quantize(Decimal("0.01")))
        assert {
            (row.record.pk, row.month): (row.original_amount, row.amount) for row in proposal.rows
        } == expected

        audit_before = AuditEvent.objects.count()
        discounts.confirm(actor=discount_staff, token=proposal.token)
        assert AuditEvent.objects.count() == audit_before + 4
        events = AuditEvent.objects.filter(action="local_discount_applied", actor=discount_staff)
        assert events.count() == 4
        assert all(REASON not in str(event.metadata) for event in events)
        audit_after = AuditEvent.objects.count()
        with pytest.raises(discounts.DiscountError):
            discounts.confirm(actor=discount_staff, token=proposal.token)
        assert AuditEvent.objects.count() == audit_after
        assert LocalDiscount.objects.count() == 4
        assert {
            (row.billing_record_id, row.month): (row.original_amount, row.amount)
            for row in LocalDiscount.objects.filter(actor=discount_staff, reason=REASON, series=SERIES)
        } == expected

        fresh_batch = native_batch.build_preview(
            month=MAY, record_ids=[record.pk for record in records], series=SERIES
        )
        assert {row.record_id: row.amount for row in fresh_batch.rows if row.eligible} == {
            record.pk: expected[record.pk, MAY][1] for record in records
        }
        old_hashes = {row.record_id: row.state_hash for row in old_batch.rows}
        for record, original_total in zip(records, original_final_totals, strict=True):
            with pytest.raises(native_issuance.StalePreview):
                issue(record, series=SERIES, actor=admin_user, digest=old_hashes[record.pk])
            record.refresh_from_db()
            assert record.final_amount == original_total
            original, created = issue(record, series=SERIES, actor=admin_user)
            assert created
            assert original.amount == expected[record.pk, MAY][1]
            with pymupdf.open(stream=bytes(original.pdf_bytes), filetype="pdf") as pdf:
                assert native_issuance.format_money(original.amount) in pdf[0].get_text()
            june, created = issue(record, month=JUNE, series=SERIES, actor=admin_user)
            assert created
            assert june.amount == expected[record.pk, JUNE][1]


def test_full_percentage_discount_can_reduce_billable_month_to_zero(scenario, admin_user, local_profile):
    with frozen(NOW):
        proposal = preview(admin_user, scenario, value="100")
        discounts.confirm(actor=admin_user, token=proposal.token)
        assert LocalDiscount.objects.get().amount == Decimal("0.00")
        invoice, created = issue(scenario, actor=admin_user, series=SERIES)

    assert created and invoice.amount == Decimal("0.00")


def test_issuance_after_discount_preview_rejects_entire_bulk_confirmation(
    scenario, imported, admin_user, local_profile
):
    with frozen(NOW):
        proposal = preview(admin_user, scenario, imported)
        original, _ = issue(imported, actor=admin_user, series=SERIES)
        original_pdf = bytes(original.pdf_bytes)
        audit_before = AuditEvent.objects.count()
        with pytest.raises(discounts.DiscountError):
            discounts.confirm(actor=admin_user, token=proposal.token)
        assert AuditEvent.objects.count() == audit_before
        assert not LocalDiscount.objects.exists()

    original.refresh_from_db()
    assert original.amount > Decimal("0.00")
    assert bytes(original.pdf_bytes) == original_pdf
    assert NativeInvoiceDocument.objects.count() == 1


@pytest.mark.parametrize("setting", ["W2_FINANCIAL_PAUSED", "W2_RECOVERY_REQUIRED", "LOCAL_BILLING_ENABLED"])
def test_profile_or_financial_hold_rechecked_on_confirmation(
    scenario, discount_staff, local_profile, setting
):
    with frozen(NOW):
        proposal = preview(discount_staff, scenario)
        setattr(local_profile, setting, setting != "LOCAL_BILLING_ENABLED")
        with pytest.raises(discounts.DiscountError):
            discounts.confirm(actor=discount_staff, token=proposal.token)
        with pytest.raises(discounts.DiscountError):
            preview(discount_staff, scenario)

    assert not LocalDiscount.objects.exists()


@pytest.mark.parametrize(
    ("start", "end", "kind", "value"),
    [
        ("2026-04", MAY, "percent", "25"),
        (JUNE, MAY, "percent", "25"),
        ("2026-07", "2026-07", "percent", "25"),
        (MAY, MAY, "percent", "100.01"),
        (MAY, MAY, "fixed", "15"),
        (MAY, MAY, "percent", "-1"),
        (MAY, MAY, "percent", "NaN"),
    ],
)
def test_invalid_or_non_billable_adjustments_are_rejected(
    scenario, discount_staff, local_profile, start, end, kind, value
):
    with frozen(NOW), pytest.raises(discounts.DiscountError):
        preview(discount_staff, scenario, start=start, end=end, kind=kind, value=value)

    assert not LocalDiscount.objects.exists()


def test_hub_enforces_permission_and_token_ownership(scenario, discount_staff, django_user_model, local_profile):
    url = reverse("admin_hub:local-discounts")
    viewer = django_user_model.objects.create_user(username="discount-viewer", is_staff=True)
    viewer.user_permissions.add(
        Permission.objects.get(content_type__app_label="billing", codename="view_billingrecord")
    )
    client = Client(enforce_csrf_checks=True)
    with frozen(NOW):
        proposal = preview(discount_staff, scenario)
        client.force_login(discount_staff)
        assert client.get(url).status_code == 200
        csrf = client.cookies["csrftoken"].value
        data = {"intent": "confirm", "token": proposal.token, "csrfmiddlewaretoken": csrf}
        client.force_login(viewer)
        assert client.get(url).status_code == 404
        assert client.post(url, data).status_code == 404
        viewer.user_permissions.add(
            Permission.objects.get(content_type__app_label="billing", codename="change_billingrecord")
        )
        assert client.post(url, data).status_code == 409
        assert not LocalDiscount.objects.exists()
        client.force_login(discount_staff)
        response = client.post(url, data, follow=True)
        assert response.status_code == 200
        assert "Atlaides saglabātas." in response.content.decode()
        assert LocalDiscount.objects.get().actor_id == discount_staff.pk
        assert AuditEvent.objects.get(action="local_discount_applied").ip_address == "127.0.0.1"


def test_discount_audit_failure_rolls_back_all_rows(scenario, imported, discount_staff, local_profile):
    with frozen(NOW):
        proposal = preview(discount_staff, scenario, imported)
        record_audit_event = discounts.record_audit_event

        def fail_second_audit(**kwargs):
            if LocalDiscount.objects.count() == 2:
                return None
            return record_audit_event(**kwargs)

        with (
            patch("apps.billing.discounts.record_audit_event", side_effect=fail_second_audit),
            pytest.raises(discounts.DiscountError),
        ):
            discounts.confirm(actor=discount_staff, token=proposal.token)
    assert not LocalDiscount.objects.exists()
    assert not AuditEvent.objects.filter(action=AuditEvent.Action.LOCAL_DISCOUNT_APPLIED).exists()


@pytest.mark.django_db(transaction=True)
def test_overlapping_postgresql_confirmations_write_one_discount(
    scenario, discount_staff, local_profile
):
    if connection.vendor != "postgresql":
        pytest.skip("Concurrent record locking requires PostgreSQL.")
    barrier = Barrier(2)

    def confirm_in_thread(token):
        try:
            barrier.wait(timeout=10)
            try:
                discounts.confirm(actor=discount_staff, token=token)
            except discounts.DiscountError:
                return False
            return True
        finally:
            connections.close_all()

    with frozen(NOW):
        tokens = [preview(discount_staff, scenario, value=value).token for value in ("20", "25")]
        audit_before = AuditEvent.objects.count()
        with ThreadPoolExecutor(max_workers=2) as workers:
            assert sorted(workers.map(confirm_in_thread, tokens)) == [False, True]

    assert LocalDiscount.objects.count() == 1
    assert AuditEvent.objects.count() == audit_before + 1


@pytest.mark.parametrize("materialized", [False, True])
def test_cancellation_uses_discounted_amount_and_keeps_issued_document(
    scenario, admin_user, local_profile, materialized
):
    if materialized:
        materialize_installments(scenario)

    with frozen(NOW):
        original, _ = issue(scenario, actor=admin_user, series=SERIES)
        original_pdf = bytes(original.pdf_bytes)
        proposal = preview(admin_user, scenario, start=JUNE, end=JUNE, value="20")
        discounts.confirm(actor=admin_user, token=proposal.token)
        record_local_termination(scenario)
        termination = native_corrections.preview_termination_correction(
            record=scenario,
            actor=admin_user,
            covered_months=[JUNE],
            reason="Synthetic termination",
            unpaid_confirmed=True,
        )
        proposal_item, = termination.items
        assert proposal_item.amount == LocalDiscount.objects.get().amount
        result = native_corrections.confirm_termination_correction(
            record_id=scenario.pk, actor=admin_user, token=termination.token
        )
        assert result.corrections[0].amount == proposal_item.amount

    original.refresh_from_db()
    assert original.amount == Decimal("50.00")
    assert bytes(original.pdf_bytes) == original_pdf


def test_preview_can_include_later_billable_months_and_skips_calendar_gap(
    scenario, admin_user, local_profile
):
    with frozen(NOW):
        proposal = preview(admin_user, scenario, start=JUNE, end="2026-08")
        assert [row.month for row in proposal.rows] == [JUNE, "2026-08"]
        discounts.confirm(actor=admin_user, token=proposal.token)
        assert not NativeInvoiceDocument.objects.exists()
        with pytest.raises(native_issuance.IneligibleInstallment, match="month_in_future"):
            issue(scenario, month="2026-08", actor=admin_user, series=SERIES)


def test_plan_admin_preserves_discounted_calendar(scenario, admin_user, admin_client, local_profile):

    plan = scenario.plan
    url = reverse("admin:billing_membershipplan_change", args=[plan.pk])
    data = model_to_dict(plan)
    with frozen(NOW):
        proposal = preview(admin_user, scenario, start=JUNE, end=JUNE)
        discounts.confirm(actor=admin_user, token=proposal.token)
        response = admin_client.post(url, {**data, "skip_months": "6,7,12"})
        plan.refresh_from_db()
        assert plan.skip_months == data["skip_months"]
        assert "individuālās atlaides" in response.content.decode()
        assert admin_client.post(url, {**data, "name": "Revised"}).status_code == 302
        scenario.refresh_from_db()
        assert issue(scenario, month=MAY, actor=admin_user, series=SERIES)[1]

def test_percent_rounds_reduction_half_up_and_refuses_partial_overlap(
    scenario, discount_staff, local_profile
):
    with frozen(NOW):
        proposal = preview(discount_staff, scenario, value="12.35")
        # A 6.175 reduction on 50 rounds to 6.18, leaving 43.82.
        assert proposal.rows[0].amount == Decimal("43.82")
        discounts.confirm(actor=discount_staff, token=proposal.token)
        with pytest.raises(discounts.DiscountError):
            preview(discount_staff, scenario, end=JUNE, value="10")
        assert preview(discount_staff, scenario, start=JUNE, end=JUNE,
                       value="10").rows[0].amount == Decimal("45.00")


@pytest.mark.django_db(transaction=True)
def test_calendar_edit_and_discount_confirmation_cannot_both_commit(
    scenario, admin_client, discount_staff, local_profile
):
    if connection.vendor != "postgresql":
        pytest.skip("Concurrent plan changes require PostgreSQL.")

    plan = scenario.plan
    url = reverse("admin:billing_membershipplan_change", args=[plan.pk])
    data = {**model_to_dict(plan), "skip_months": "6,7,12"}
    barrier = Barrier(2)

    def edit_calendar():
        try:
            barrier.wait(timeout=10)
            response = admin_client.post(url, data)
            assert response.status_code in (200, 302)
            return response.status_code == 302
        finally:
            connections.close_all()

    with frozen(NOW):
        proposal = preview(discount_staff, scenario, start=JUNE, end=JUNE)
        with ThreadPoolExecutor(max_workers=1) as worker:
            edited = worker.submit(edit_calendar)
            barrier.wait(timeout=10)
            try:
                discounts.confirm(actor=discount_staff, token=proposal.token)
            except discounts.DiscountError:
                assert edited.result()
            else:
                assert not edited.result()
    plan.refresh_from_db()
    assert LocalDiscount.objects.exists() == (6 not in plan.skip_months_list)


def test_old_fixed_preview_cannot_confirm_even_if_amount_matches(
    scenario, discount_staff, local_profile
):
    scenario.final_amount = scenario.base_amount = Decimal("1000.00")
    scenario.save(update_fields=["base_amount", "final_amount"])
    with frozen(NOW):
        proposal = preview(discount_staff, scenario, value="25")
        # A previously signed €25 reduction on €100 produces the same net charge.
        payload = signing.loads(proposal.token, salt=discounts.SALT)
        payload.update(kind="fixed", value="25")
        old_token = signing.dumps(payload, salt=discounts.SALT)
        with pytest.raises(discounts.DiscountError):
            discounts.confirm(actor=discount_staff, token=old_token)
        assert not LocalDiscount.objects.exists()


def test_confirmed_legacy_fixed_reduction_retains_its_euro_amount(
    scenario, discount_staff, local_profile
):
    LocalDiscount.objects.create(
        billing_record=scenario, actor=discount_staff, series=SERIES, month=MAY,
        kind="fixed", value=Decimal("10"), reason=REASON,
        original_amount=Decimal("50"), amount=Decimal("40"),
    )
    assert native_issuance.installment_obligations(scenario)[MAY] == Decimal("40")


def test_hub_changes_and_revokes_discount_with_history_and_replay_protection(
    scenario, discount_staff, local_profile
):
    url = reverse("admin_hub:local-discounts")
    client = Client()
    client.force_login(discount_staff)
    with frozen(NOW):
        original_preview = preview(discount_staff, scenario)
        discounts.confirm(actor=discount_staff, token=original_preview.token)
        initial = LocalDiscount.objects.get()
        assert client.get(url, {"revise": initial.pk}).status_code == 200
        proposal = client.post(url, {
            "intent": "preview_change", "discount_id": initial.pk,
            "value": "50", "reason": "Corrected approval",
        })
        assert proposal.status_code == 200
        token = proposal.context["revision_preview"].token
        data = {"intent": "confirm_revision", "token": token}
        assert client.post(url, data).status_code == 302
        assert client.post(url, data).status_code == 409
        initial.refresh_from_db()
        assert initial.revoked_by_id == discount_staff.pk
        assert initial.amount == Decimal("37.50")
        replacement = LocalDiscount.objects.get(replaces=initial)
        assert replacement.original_amount == Decimal("50.00")
        assert replacement.amount == Decimal("25.00")
        assert replacement.revoked_at is None
        assert AuditEvent.objects.filter(action="local_discount_changed").count() == 1
        assert native_issuance.installment_obligations(scenario)[MAY] == Decimal("25.00")

        proposal = client.post(url, {
            "intent": "preview_revoke", "discount_id": replacement.pk,
            "reason": "Approval withdrawn",
        })
        assert proposal.status_code == 200
        token = proposal.context["revision_preview"].token
        assert client.post(url, {"intent": "confirm_revision", "token": token}).status_code == 302
        replacement.refresh_from_db()
        assert replacement.revocation_reason == "Approval withdrawn"
        assert replacement.revoked_by_id == discount_staff.pk
        assert AuditEvent.objects.filter(action="local_discount_revoked").count() == 1
        assert native_issuance.installment_obligations(scenario)[MAY] == Decimal("50.00")
        with pytest.raises(discounts.DiscountError):
            discounts.confirm(actor=discount_staff, token=original_preview.token)


def test_failed_revision_audit_rolls_back_replacement(scenario, admin_user, local_profile):
    with frozen(NOW):
        discounts.confirm(actor=admin_user, token=preview(admin_user, scenario).token)
        discount = LocalDiscount.objects.get()
        proposal = discounts.preview_revision(
            actor=admin_user, discount_id=discount.pk, value=Decimal("50"), reason="Corrected approval",
        )
        with (
            patch("apps.billing.discounts.record_audit_event", return_value=None),
            pytest.raises(discounts.DiscountError),
        ):
            discounts.confirm_revision(actor=admin_user, token=proposal.token)
    discount.refresh_from_db()
    assert discount.revoked_at is None
    assert LocalDiscount.objects.count() == 1


def test_discount_revision_refuses_if_invoice_is_issued_after_preview(
    scenario, admin_user, local_profile
):
    with frozen(NOW):
        discounts.confirm(actor=admin_user, token=preview(admin_user, scenario).token)
        discount = LocalDiscount.objects.get()
        proposal = discounts.preview_revision(
            actor=admin_user, discount_id=discount.pk, value=None, reason="Withdraw approval",
        )
        invoice, created = issue(scenario, actor=admin_user, series=SERIES)
        assert created
        pdf = bytes(invoice.pdf_bytes)
        with pytest.raises(discounts.DiscountError):
            discounts.confirm_revision(actor=admin_user, token=proposal.token)
        discount.refresh_from_db()
        assert discount.revoked_at is None
        invoice.refresh_from_db()
        assert invoice.amount == Decimal("37.50")
        assert bytes(invoice.pdf_bytes) == pdf


def test_upfront_discount_applies_once_to_full_unissued_amount(
    scenario, admin_user, local_profile
):
    scenario.payment_mode = scenario.PaymentMode.UPFRONT
    scenario.save(update_fields=["payment_mode"])
    first_month = "2026-01"
    with frozen(NOW):
        proposal = preview(admin_user, scenario, start=first_month, end=MAY)
        assert [(row.month, row.original_amount, row.amount) for row in proposal.rows] == [
            (first_month, Decimal("500.00"), Decimal("375.00")),
        ]
        discounts.confirm(actor=admin_user, token=proposal.token)
        invoice, created = issue(scenario, month=first_month, actor=admin_user, series=SERIES)
        assert created and invoice.amount == Decimal("375.00")
        assert LocalDiscount.objects.get().payment_mode == scenario.PaymentMode.UPFRONT
