"""``recompute_billing_record`` must not trust a stale DRAFT snapshot.

The admin "Pārrēķināt no plāna" action hands the service an instance that was
loaded when the changelist was rendered. Two writers can commit after that
read and before the service's write:

* a confirmation (``confirm_view`` / ``push_view`` / admin ``save_model`` /
  ``push_billing_record`` claim) — confirmed billing must stay locked, so a
  stale draft-typed instance must never be recomputed;
* a draft reassignment (``reassign_draft_billing_record``) — the plan,
  season, first billing month and ``scheduled_installment_count`` may all
  have changed, so recomputing from the caller's cached plan/count would
  rewrite the freshly assigned amounts with the old plan's numbers.

A record that is still DRAFT can nonetheless have invoices the amounts can no
longer be resynchronised with (a push claim in flight, pushed invoices, sent
invoices, a synced record). Those are refused under the same lock with the same
fences reassignment uses, so a draft snapshot can never diverge from what
Invoice Ninja already holds.

Coverage:
  * deterministic stale-instance tests (every backend) proving the guards and
    the amount inputs are read from committed state;
  * the invoice/claim fences on a still-DRAFT record;
  * PostgreSQL-only tests proving a real row lock is taken and that a recompute
    waits for a concurrent confirm / reassignment and then uses the committed
    state (or refuses).
"""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest
from django.db import transaction
from django.utils import timezone

from apps.billing.models import BillingInvoice, BillingRecord, MembershipPlan
from apps.billing.services import (
    RecomputeRefusal,
    reassign_draft_billing_record,
    recompute_billing_record,
)

pytestmark = pytest.mark.django_db


def _plan(name="Recompute Plan", **overrides):
    defaults = dict(
        name=name,
        season="2026/2027",
        annual_amount=Decimal("300.00"),
        installment_count=10,
        first_installment_month=9,
        payment_due_day=20,
        skip_months="7,12",
        billing_start_cutoff_day=20,
        is_active=True,
    )
    defaults.update(overrides)
    return MembershipPlan.objects.create(**defaults)


def _draft(member, plan, **overrides):
    defaults = dict(
        member=member,
        plan=plan,
        season=plan.season,
        base_amount=Decimal("90.00"),
        final_amount=Decimal("90.00"),
        first_billing_month="2026-09",
        scheduled_installment_count=3,
        status=BillingRecord.Status.DRAFT,
    )
    defaults.update(overrides)
    return BillingRecord.objects.create(**defaults)


# ---------------------------------------------------------------------------
# Stale instance vs a concurrent confirmation
# ---------------------------------------------------------------------------


class TestRecomputeRefusesStaleConfirmedRow:
    def test_stale_draft_instance_is_not_recomputed_after_confirm(self, member):
        """A record loaded as DRAFT, then confirmed by another writer, must not
        be rewritten from the stale instance. Before the fix the guard read
        ``record.status`` from the caller's object and wrote the new amounts
        onto a confirmed row."""
        plan = _plan(name="Recompute Stale Confirm")
        record = _draft(member, plan)
        stale = BillingRecord.objects.get(pk=record.pk)

        BillingRecord.objects.filter(pk=record.pk).update(
            status=BillingRecord.Status.CONFIRMED
        )
        plan.annual_amount = Decimal("400.00")
        plan.save()

        assert recompute_billing_record(stale) is RecomputeRefusal.NOT_DRAFT

        record.refresh_from_db()
        assert record.status == BillingRecord.Status.CONFIRMED
        assert record.base_amount == Decimal("90.00")
        assert record.final_amount == Decimal("90.00")

    def test_stale_draft_instance_is_not_recomputed_after_push_claim(self, member):
        """A committed push claim means the worker owns the amounts; a
        confirmed record with ``external_status="pending"`` still refuses."""
        plan = _plan(name="Recompute Stale Pending")
        record = _draft(member, plan)
        stale = BillingRecord.objects.get(pk=record.pk)

        BillingRecord.objects.filter(pk=record.pk).update(
            status=BillingRecord.Status.CONFIRMED, external_status="pending"
        )
        plan.annual_amount = Decimal("400.00")
        plan.save()

        assert recompute_billing_record(stale) is RecomputeRefusal.NOT_DRAFT

        record.refresh_from_db()
        assert record.base_amount == Decimal("90.00")
        assert record.external_status == "pending"


# ---------------------------------------------------------------------------
# Stale instance vs a concurrent draft reassignment
# ---------------------------------------------------------------------------


class TestRecomputeUsesCommittedReassignment:
    def test_stale_instance_uses_the_concurrently_assigned_plan(self, member):
        """After a reassignment commits, the recompute must derive from the new
        plan + new scheduled count, not the stale instance's plan/count."""
        old_plan = _plan(name="Recompute Old Plan")
        new_plan = _plan(
            name="Recompute New Plan",
            season="2027/2028",
            annual_amount=Decimal("350.00"),
        )
        record = _draft(member, old_plan)
        stale = BillingRecord.objects.get(pk=record.pk)

        reassign_draft_billing_record(
            record, new_plan, first_billing_month="2027-01", actor=None
        )

        assert recompute_billing_record(stale) is None

        record.refresh_from_db()
        assert record.plan_id == new_plan.pk
        assert record.season == "2027/2028"
        assert record.first_billing_month == "2027-01"
        assert record.scheduled_installment_count == 10
        # 350 × 10/10 — the new plan's full calendar-year base, not the stale
        # 300 × 3/10 = 90 the caller's instance would have produced.
        assert record.base_amount == Decimal("350.00")
        assert record.final_amount == Decimal("350.00")


# ---------------------------------------------------------------------------
# Stale instance vs a concurrent manual override
# ---------------------------------------------------------------------------


class TestRecomputeUsesCommittedOverride:
    def test_concurrently_set_override_wins_over_stale_none(self, member):
        plan = _plan(name="Recompute Override Set")
        record = _draft(member, plan)
        stale = BillingRecord.objects.get(pk=record.pk)
        assert stale.manual_amount_override is None

        BillingRecord.objects.filter(pk=record.pk).update(
            manual_amount_override=Decimal("100.00"),
            manual_override_reason="Committed elsewhere",
        )

        assert recompute_billing_record(stale) is None

        record.refresh_from_db()
        assert record.final_amount == Decimal("100.00")

    def test_concurrently_cleared_override_restores_natural_total(self, member):
        plan = _plan(name="Recompute Override Cleared")
        record = _draft(
            member,
            plan,
            manual_amount_override=Decimal("250.00"),
            manual_override_reason="Stale reason",
        )
        stale = BillingRecord.objects.get(pk=record.pk)

        BillingRecord.objects.filter(pk=record.pk).update(
            manual_amount_override=None, manual_override_reason=""
        )

        assert recompute_billing_record(stale) is None

        record.refresh_from_db()
        assert record.final_amount == Decimal("90.00")


# ---------------------------------------------------------------------------
# Still-DRAFT records whose invoices can no longer be resynchronised
# ---------------------------------------------------------------------------


def _invoice(record, **overrides):
    defaults = dict(
        billing_record=record,
        sequence=1,
        due_date=datetime.date(2026, 9, 20),
        amount=Decimal("30.00"),
    )
    defaults.update(overrides)
    return BillingInvoice.objects.create(**defaults)


class TestRecomputeRefusesDraftWithCommittedInvoices:
    def test_draft_with_a_push_claim_in_flight_is_refused(self, member):
        """A committed ``pending`` claim means the worker owns the snapshot; the
        amounts must not move underneath it."""
        plan = _plan(name="Fence Pending")
        record = _draft(member, plan)
        BillingRecord.objects.filter(pk=record.pk).update(external_status="pending")
        plan.annual_amount = Decimal("400.00")
        plan.save()

        assert recompute_billing_record(record) is RecomputeRefusal.PUSH_IN_FLIGHT

        record.refresh_from_db()
        assert record.base_amount == Decimal("90.00")
        assert record.final_amount == Decimal("90.00")
        assert record.external_status == "pending"

    def test_draft_with_a_pushed_invoice_is_refused(self, member):
        plan = _plan(name="Fence Pushed")
        record = _draft(member, plan)
        _invoice(record, external_invoice_id="ext-1", external_status="created")
        plan.annual_amount = Decimal("400.00")
        plan.save()

        assert recompute_billing_record(record) is RecomputeRefusal.PUSHED_OR_SENT

        record.refresh_from_db()
        assert record.base_amount == Decimal("90.00")
        assert record.final_amount == Decimal("90.00")

    def test_draft_with_a_sent_invoice_is_refused(self, member):
        plan = _plan(name="Fence Sent")
        record = _draft(member, plan)
        _invoice(record, sent_at=timezone.now())
        plan.annual_amount = Decimal("400.00")
        plan.save()

        assert recompute_billing_record(record) is RecomputeRefusal.PUSHED_OR_SENT

        record.refresh_from_db()
        assert record.base_amount == Decimal("90.00")

    def test_draft_with_a_synced_record_is_refused(self, member):
        plan = _plan(name="Fence Synced")
        record = _draft(member, plan)
        BillingRecord.objects.filter(pk=record.pk).update(external_status="synced")
        plan.annual_amount = Decimal("400.00")
        plan.save()

        assert recompute_billing_record(record) is RecomputeRefusal.SYNCED

        record.refresh_from_db()
        assert record.base_amount == Decimal("90.00")
        assert record.external_status == "synced"

    def test_deleted_record_is_refused_without_raising(self, member):
        """A record deleted between the changelist render and the action must be
        skipped, not crash the whole selection."""
        plan = _plan(name="Fence Deleted")
        record = _draft(member, plan)
        stale = BillingRecord.objects.get(pk=record.pk)
        BillingRecord.objects.filter(pk=record.pk).delete()

        assert recompute_billing_record(stale) is RecomputeRefusal.MISSING


# ---------------------------------------------------------------------------
# Admin action honesty + closed-row behaviour
# ---------------------------------------------------------------------------


def _admin_action_messages(admin_obj, request, queryset, monkeypatch):
    captured: list[tuple[str, object]] = []

    def _message_user(request, message, level=None):
        captured.append((str(message), level))

    monkeypatch.setattr(admin_obj, "message_user", _message_user)
    admin_obj.recompute_from_plan(request, queryset)
    return captured


def _admin_request():
    from django.contrib.auth.models import User
    from django.test import RequestFactory

    request = RequestFactory().post("/admin/billing/billingrecord/")
    request.user = User.objects.create_user(
        username="recompute-lock-admin", is_staff=True
    )
    return request


class TestRecomputeAdminAction:
    def test_counts_only_records_it_actually_recomputed(self, member, monkeypatch):
        """A confirmed row in the selection is not recomputed and is reported
        separately instead of being counted as a success."""
        from django.contrib import admin as django_admin

        from apps.members.models import Member

        admin_obj = django_admin.site._registry[BillingRecord]
        plan = _plan(name="Recompute Action Plan")
        other_member = Member.objects.create(
            full_name="Pēteris Bērziņš", guardian=member.guardian
        )
        draft = _draft(member, plan)
        confirmed = _draft(
            other_member, plan, status=BillingRecord.Status.CONFIRMED
        )
        plan.annual_amount = Decimal("400.00")
        plan.save()

        messages_sent = _admin_action_messages(
            admin_obj,
            _admin_request(),
            BillingRecord.objects.filter(pk__in=[draft.pk, confirmed.pk]),
            monkeypatch,
        )

        draft.refresh_from_db()
        confirmed.refresh_from_db()
        assert draft.base_amount == Decimal("120.00")  # 400 × 3/10
        assert confirmed.base_amount == Decimal("90.00")  # untouched
        body = " ".join(message for message, _level in messages_sent)
        assert "Pārrēķināti 1 ieraksti." in body
        assert "Izlaisti 1" in body
        assert "apstiprināti" in body

    def test_refusal_message_names_the_real_reason(self, member, monkeypatch):
        """A draft refused for an in-flight invoice push must not be reported as
        a confirmed record — the message has to say what actually happened."""
        from django.contrib import admin as django_admin

        admin_obj = django_admin.site._registry[BillingRecord]
        plan = _plan(name="Recompute Action Pending")
        record = _draft(member, plan)
        BillingRecord.objects.filter(pk=record.pk).update(external_status="pending")
        plan.annual_amount = Decimal("400.00")
        plan.save()

        messages_sent = _admin_action_messages(
            admin_obj,
            _admin_request(),
            BillingRecord.objects.filter(pk=record.pk),
            monkeypatch,
        )

        record.refresh_from_db()
        assert record.base_amount == Decimal("90.00")
        body = " ".join(message for message, _level in messages_sent)
        assert "Pārrēķināti 0 ieraksti." in body
        assert "notiek rēķinu izrakstīšana" in body
        assert "apstiprināti" not in body

    def test_stale_selection_does_not_overwrite_a_concurrent_confirm(
        self, member, monkeypatch
    ):
        """The queryset was rendered as draft; a confirm commits before the
        action runs. The action must leave the confirmed amounts alone."""
        from django.contrib import admin as django_admin

        admin_obj = django_admin.site._registry[BillingRecord]
        plan = _plan(name="Recompute Action Stale")
        record = _draft(member, plan)
        queryset = BillingRecord.objects.filter(pk=record.pk)

        BillingRecord.objects.filter(pk=record.pk).update(
            status=BillingRecord.Status.CONFIRMED
        )
        plan.annual_amount = Decimal("400.00")
        plan.save()

        _admin_action_messages(admin_obj, _admin_request(), queryset, monkeypatch)

        record.refresh_from_db()
        assert record.status == BillingRecord.Status.CONFIRMED
        assert record.base_amount == Decimal("90.00")


# ---------------------------------------------------------------------------
# Preserved behaviour: past first billing months keep their partial base
# ---------------------------------------------------------------------------


def test_recompute_keeps_a_past_month_partial_base(member):
    """The past-month feature (no cutoff floor) must survive the lock change:
    the saved calendar-year count drives the partial base."""
    plan = _plan(name="Recompute Past Month")
    record = _draft(
        member,
        plan,
        first_billing_month="2026-03",
        scheduled_installment_count=10,
        base_amount=Decimal("300.00"),
        final_amount=Decimal("300.00"),
    )
    plan.annual_amount = Decimal("400.00")
    plan.save()

    assert recompute_billing_record(record) is None

    record.refresh_from_db()
    assert record.first_billing_month == "2026-03"
    assert record.scheduled_installment_count == 10
    assert record.base_amount == Decimal("400.00")


# ---------------------------------------------------------------------------
# PostgreSQL-only: a real row lock is taken and ordered with the confirm writer
# ---------------------------------------------------------------------------


def _set_pg_session_timeouts():
    """Bound real concurrent DB work so a broken lock fails fast, not hangs."""
    from django.db import connection

    if connection.vendor != "postgresql":
        return
    with connection.cursor() as cursor:
        cursor.execute("SET statement_timeout = 20000")
        cursor.execute("SET lock_timeout = 10000")
        cursor.execute("SET idle_in_transaction_session_timeout = 20000")


@pytest.mark.django_db(transaction=True)
def test_recompute_waits_for_concurrent_confirm_then_refuses(member):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import time

    from django.db import close_old_connections, connection

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL row locks required")

    plan = _plan(name="Recompute PG Lock")
    record = _draft(member, plan)
    locked = Event()
    release = Event()
    outcome: dict[str, object] = {}

    def confirmer():
        close_old_connections()
        try:
            _set_pg_session_timeouts()
            with transaction.atomic():
                row = BillingRecord.objects.select_for_update().get(pk=record.pk)
                row.status = BillingRecord.Status.CONFIRMED
                row.save(update_fields=["status", "updated_at"])
                locked.set()
                if not release.wait(10):
                    raise RuntimeError("release timeout")
        finally:
            connection.close()

    def recomputer():
        close_old_connections()
        try:
            _set_pg_session_timeouts()
            row = BillingRecord.objects.get(pk=record.pk)
            outcome["result"] = recompute_billing_record(row)
        finally:
            connection.close()

    plan.annual_amount = Decimal("400.00")
    plan.save()

    with ThreadPoolExecutor(max_workers=2) as pool:
        confirm = pool.submit(confirmer)
        assert locked.wait(10), "confirmer never took the row lock"
        recompute = pool.submit(recomputer)
        time.sleep(0.3)
        assert not recompute.done(), "recompute must wait for the record row lock"
        release.set()
        confirm.result(timeout=30)
        recompute.result(timeout=30)

    assert outcome["result"] is RecomputeRefusal.NOT_DRAFT
    record.refresh_from_db()
    assert record.status == BillingRecord.Status.CONFIRMED
    assert record.base_amount == Decimal("90.00")


@pytest.mark.django_db(transaction=True)
def test_recompute_waits_for_concurrent_reassignment_then_uses_the_new_plan(member):
    """The reviewer's ordering case: a reassignment holds the row while it runs,
    the recompute waits, and after the commit the recompute derives from the
    reassigned plan/count instead of the snapshot the caller had loaded."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import time

    from django.db import close_old_connections, connection

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL row locks required")

    old_plan = _plan(name="Recompute PG Old Plan")
    new_plan = _plan(
        name="Recompute PG New Plan",
        season="2027/2028",
        annual_amount=Decimal("350.00"),
    )
    record = _draft(member, old_plan)
    stale = BillingRecord.objects.get(pk=record.pk)
    locked = Event()
    release = Event()
    outcome: dict[str, object] = {}

    def reassigner():
        close_old_connections()
        try:
            _set_pg_session_timeouts()
            # The outer atomic keeps the reassignment's row lock open after the
            # service returns, so the competing recompute is provably ordered
            # against a committed reassignment.
            with transaction.atomic():
                row = BillingRecord.objects.get(pk=record.pk)
                reassign_draft_billing_record(
                    row, new_plan, first_billing_month="2027-01", actor=None
                )
                locked.set()
                if not release.wait(10):
                    raise RuntimeError("release timeout")
        finally:
            connection.close()

    def recomputer():
        close_old_connections()
        try:
            _set_pg_session_timeouts()
            outcome["result"] = recompute_billing_record(stale)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        reassign = pool.submit(reassigner)
        assert locked.wait(10), "reassignment never took the row lock"
        recompute = pool.submit(recomputer)
        time.sleep(0.3)
        assert not recompute.done(), "recompute must wait for the record row lock"
        release.set()
        reassign.result(timeout=30)
        recompute.result(timeout=30)

    assert outcome["result"] is None
    record.refresh_from_db()
    assert record.plan_id == new_plan.pk
    assert record.scheduled_installment_count == 10
    assert record.base_amount == Decimal("350.00")
