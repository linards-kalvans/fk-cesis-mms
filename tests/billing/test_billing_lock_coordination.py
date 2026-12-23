"""Lock coordination between draft reassignment and the confirm/push/sign writers.

These are regression tests for the TOCTOU holes an independent review found:
the reassignment and billing-setup guards used to read the caller's instance
(stale) and mutate without a row lock, so a concurrent confirm / push / signing
could land between the check and the write and violate "confirmed and pushed
billing stays locked".

Two kinds of coverage:

* deterministic stale-instance tests (run on every backend) proving each guard
  re-reads committed state instead of trusting the object it was handed;
* one PostgreSQL-only test proving a real row lock is taken and that a
  reassignment waits for a concurrent confirm and then refuses.
"""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest
from django.db import transaction
from django.utils import timezone

from apps.agreements.models import Agreement
from apps.agreements.services import (
    create_agreement_for_member,
    mark_agreement_signed,
    set_billing_setup,
)
from apps.billing.models import BillingInvoice, BillingRecord, MembershipPlan
from apps.billing.services import reassign_draft_billing_record

pytestmark = pytest.mark.django_db


def _plan(name="Lock Plan", **overrides):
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
        base_amount=plan.annual_amount,
        final_amount=plan.annual_amount,
        first_billing_month="2026-09",
        scheduled_installment_count=3,
        status=BillingRecord.Status.DRAFT,
    )
    defaults.update(overrides)
    return BillingRecord.objects.create(**defaults)


# ---------------------------------------------------------------------------
# Deterministic stale-instance coverage (all backends)
# ---------------------------------------------------------------------------


class TestReassignReReadsCommittedState:
    def test_stale_draft_instance_refused_after_concurrent_confirm(self, member):
        """A record loaded as DRAFT, then confirmed by another writer, must not
        be reassigned from the stale instance. Before the fix the guard read
        ``record.status`` from the caller's object and proceeded."""
        plan = _plan(name="Stale Confirm")
        record = _draft(member, plan)
        stale = BillingRecord.objects.get(pk=record.pk)

        BillingRecord.objects.filter(pk=record.pk).update(
            status=BillingRecord.Status.CONFIRMED
        )

        with pytest.raises(ValueError, match="confirmed"):
            reassign_draft_billing_record(stale, plan, first_billing_month="2026-10")

        record.refresh_from_db()
        assert record.status == BillingRecord.Status.CONFIRMED
        assert record.plan_id == plan.pk
        assert record.first_billing_month == "2026-09"

    def test_stale_draft_instance_refused_after_concurrent_invoice_push(self, member):
        """An invoice pushed after the caller loaded the record must still
        block reassignment: the invoice guard has to run under the lock."""
        plan = _plan(name="Stale Push")
        record = _draft(member, plan)
        stale = BillingRecord.objects.get(pk=record.pk)

        BillingInvoice.objects.create(
            billing_record=record,
            sequence=0,
            due_date=datetime.date(2026, 10, 20),
            amount=Decimal("30.00"),
            external_invoice_id="ext-concurrent",
        )

        with pytest.raises(ValueError, match="pushed or sent"):
            reassign_draft_billing_record(stale, plan, first_billing_month="2026-10")

        record.refresh_from_db()
        assert record.first_billing_month == "2026-09"
        assert record.invoices.count() == 1

    def test_inflight_push_claim_blocks_reassignment(self, member):
        """A record moved back to DRAFT while its push claim is committed must
        not have its installments deleted underneath the worker."""
        plan = _plan(name="Inflight Push")
        record = _draft(member, plan, external_status="pending")

        with pytest.raises(ValueError, match="push is in flight"):
            reassign_draft_billing_record(record, plan, first_billing_month="2026-10")

        record.refresh_from_db()
        assert record.first_billing_month == "2026-09"
        assert record.status == BillingRecord.Status.DRAFT


class TestSetBillingSetupReReadsCommittedState:
    def test_stale_generated_instance_refused_after_concurrent_signing(self, member):
        """Billing intent must not be written onto an agreement that another
        writer has already signed, even from a stale instance."""
        plan = _plan(name="Stale Signing")
        agreement = create_agreement_for_member(member, Agreement.SigningPath.PAPER)
        stale = Agreement.objects.get(pk=agreement.pk)

        Agreement.objects.filter(pk=agreement.pk).update(
            state=Agreement.State.SIGNED, signed_at=timezone.now()
        )

        with pytest.raises(ValueError, match="after signing"):
            set_billing_setup(stale, plan, "2026-10", actor=None)

        agreement.refresh_from_db()
        assert agreement.billing_plan_id is None
        assert agreement.first_billing_month == ""


class TestSigningSnapshotsCommittedIntent:
    def test_signing_uses_the_month_committed_by_a_concurrent_setup(self, member):
        """``mark_agreement_signed`` re-reads the agreement under its lock, so a
        billing-setup write that committed after the caller loaded the instance
        is the value snapshotted onto the record.

        Before the fix the stale instance's month (2026-09) won, which is
        exactly the "signing snapshots a stale intent" race."""
        plan = _plan(name="Fresh Intent")
        agreement = create_agreement_for_member(member, Agreement.SigningPath.PAPER)
        set_billing_setup(agreement, plan, "2026-09", actor=None)
        stale = Agreement.objects.get(pk=agreement.pk)

        # A concurrent writer moves the intent forward before signing runs.
        Agreement.objects.filter(pk=agreement.pk).update(
            first_billing_month="2026-10"
        )

        mark_agreement_signed(stale, actor=None)

        agreement.refresh_from_db()
        assert agreement.state == Agreement.State.SIGNED
        assert agreement.first_billing_month == "2026-10"
        record = BillingRecord.objects.get(member=member)
        assert record.first_billing_month == "2026-10"
        assert record.scheduled_installment_count == 2  # Oct + Nov; Dec skipped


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
def test_reassign_waits_for_concurrent_confirm_then_refuses(member):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import time

    from django.db import close_old_connections, connection

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL row locks required")

    plan = _plan(name="PG Lock")
    record = _draft(member, plan)
    locked = Event()
    release = Event()
    outcome: dict[str, str] = {}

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

    def reassigner():
        close_old_connections()
        try:
            _set_pg_session_timeouts()
            row = BillingRecord.objects.get(pk=record.pk)
            try:
                reassign_draft_billing_record(
                    row, plan, first_billing_month="2026-10", actor=None
                )
            except ValueError as exc:
                outcome["error"] = str(exc)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        confirm = pool.submit(confirmer)
        assert locked.wait(10), "confirmer never took the row lock"
        reassign = pool.submit(reassigner)
        time.sleep(0.3)
        assert not reassign.done(), "reassignment must wait for the record row lock"
        release.set()
        confirm.result(timeout=30)
        reassign.result(timeout=30)

    assert "confirmed" in outcome.get("error", "")
    record.refresh_from_db()
    assert record.status == BillingRecord.Status.CONFIRMED
    assert record.first_billing_month == "2026-09"
    assert record.season == plan.season


# ---------------------------------------------------------------------------
# Fail-safe audit stays confined to its savepoint
# ---------------------------------------------------------------------------


class _BrokenAuditQuerySet:
    """Raise a real database error from the audit insert.

    The audit helper swallows the exception; the point of the regression is
    that the surrounding service transaction must stay usable afterwards.
    """

    @staticmethod
    def create(**_kwargs):
        from django.db import connection

        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM audit_events_table_that_is_missing")


class _BrokenAuditEvent:
    objects = _BrokenAuditQuerySet()


def _force_audit_db_error(monkeypatch):
    import apps.core.models as core_models

    monkeypatch.setattr(core_models, "AuditEvent", _BrokenAuditEvent)


def _require_postgresql_for_aborted_transaction():
    """SQLite tolerates a failed statement inside a transaction; PostgreSQL
    aborts it until a savepoint rollback, which is the behaviour under test."""
    from django.db import connection

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL aborted-transaction semantics required")


@pytest.mark.django_db(transaction=True)
def test_signing_survives_audit_database_error(member, monkeypatch):
    """A failing audit INSERT must not poison the signing transaction.

    Before the nested savepoint, the database error aborted the transaction
    even though the helper swallowed the exception, so the email/signal that
    follow the audit write could not run. State, email and signal must stay
    consistent and the audit row is simply absent.
    """
    _require_postgresql_for_aborted_transaction()

    from apps.agreements import services as agreement_services
    from apps.agreements.signals import agreement_signed
    from apps.core.models import AuditEvent

    plan = _plan(name="Audit Failure")
    agreement = create_agreement_for_member(member, Agreement.SigningPath.PAPER)
    set_billing_setup(agreement, plan, "2026-09", actor=None)

    fired: list[int] = []

    def receiver(sender, agreement, **kwargs):  # noqa: ARG001
        fired.append(agreement.pk)

    agreement_signed.connect(receiver, weak=False)
    sent: list[str] = []

    try:
        _force_audit_db_error(monkeypatch)
        monkeypatch.setattr(
            agreement_services,
            "send_mail",
            lambda **kwargs: sent.append(kwargs["subject"]),
        )
        stale = Agreement.objects.get(pk=agreement.pk)
        mark_agreement_signed(stale, actor=None)
    finally:
        agreement_signed.disconnect(receiver)

    agreement.refresh_from_db()
    assert agreement.state == Agreement.State.SIGNED
    assert agreement.signed_at is not None
    record = BillingRecord.objects.get(member=member)
    assert record.first_billing_month == "2026-09"
    assert sent, "the signing email must still be sent"
    assert fired == [agreement.pk], "the agreement_signed signal must still fire"
    assert not AuditEvent.objects.filter(
        action=str(AuditEvent.Action.AGREEMENT_SIGNED)
    ).exists(), "the failed audit insert must not appear"


@pytest.mark.django_db(transaction=True)
def test_billing_setup_survives_audit_database_error(member, monkeypatch):
    """The same savepoint protection applies to the newly transactional
    ``set_billing_setup``: the month persists, only the audit row is lost."""
    _require_postgresql_for_aborted_transaction()

    from apps.core.models import AuditEvent

    plan = _plan(name="Setup Audit Failure")
    agreement = create_agreement_for_member(member, Agreement.SigningPath.PAPER)

    _force_audit_db_error(monkeypatch)
    set_billing_setup(agreement, plan, "2026-03", actor=None)

    agreement.refresh_from_db()
    assert agreement.billing_plan_id == plan.pk
    assert agreement.first_billing_month == "2026-03"
    assert not AuditEvent.objects.filter(
        action=str(AuditEvent.Action.BILLING_PLAN_ASSIGNED)
    ).exists()


# ---------------------------------------------------------------------------
# Billing admin save writes only its own fields on a freshly locked row
# ---------------------------------------------------------------------------


def _save_via_admin(record_admin, request, obj, monkeypatch):
    messages_sent: list[str] = []
    monkeypatch.setattr(
        record_admin,
        "message_user",
        lambda request, message, level=None: messages_sent.append(str(message)),
    )
    record_admin.save_model(request, obj, form=None, change=True)
    return messages_sent


def _admin_request():
    from django.contrib.auth.models import User
    from django.test import RequestFactory

    request = RequestFactory().post("/admin/billing/billingrecord/")
    request.user = User.objects.create_user(
        username="billing-lock-admin", is_staff=True
    )
    return request


def test_admin_save_preserves_a_concurrent_reassignment(member, monkeypatch):
    """The change form owns three fields; saving it must not restore the stale
    plan/month/amounts another writer committed after the form loaded."""
    from django.contrib import admin as django_admin

    record_admin = django_admin.site._registry[BillingRecord]
    old_plan = _plan(name="Admin Stale Old")
    new_plan = _plan(name="Admin Stale New")
    record = _draft(member, old_plan)
    stale = BillingRecord.objects.get(pk=record.pk)

    # A concurrent reassignment commits a new plan/month + partial amounts.
    reassign_draft_billing_record(
        record, new_plan, first_billing_month="2026-03", actor=None
    )

    stale.manual_amount_override = Decimal("100.00")
    stale.manual_override_reason = "Stale form override"
    stale.final_amount = Decimal("100.00")
    messages_sent = _save_via_admin(
        record_admin, _admin_request(), stale, monkeypatch
    )
    assert messages_sent == []

    record.refresh_from_db()
    assert record.plan_id == new_plan.pk
    assert record.first_billing_month == "2026-03"
    assert record.base_amount == Decimal("240.00")
    assert record.manual_amount_override == Decimal("100.00")
    # The override is applied to the *locked* partial base, not the stale 300.
    assert record.final_amount == Decimal("100.00")
    assert record.scheduled_installment_count == 8


def test_admin_save_preserves_a_concurrent_push_claim(member, monkeypatch):
    """A committed ``pending`` claim must not be overwritten by a stale admin
    form save (the model row is otherwise written wholesale)."""
    from django.contrib import admin as django_admin

    record_admin = django_admin.site._registry[BillingRecord]
    plan = _plan(name="Admin Pending")
    record = _draft(member, plan)
    stale = BillingRecord.objects.get(pk=record.pk)

    BillingRecord.objects.filter(pk=record.pk).update(
        external_status="pending", external_error_code=""
    )

    stale.manual_amount_override = Decimal("120.00")
    stale.manual_override_reason = "Concurrent pending"
    stale.external_status = ""  # stale form value; must not win
    _save_via_admin(record_admin, _admin_request(), stale, monkeypatch)

    record.refresh_from_db()
    assert record.external_status == "pending"
    assert record.manual_amount_override == Decimal("120.00")


def test_admin_save_confirms_and_audits_without_stale_month(member, monkeypatch):
    """A status change through the admin still confirms and audits, while a
    concurrently reassigned month survives the save."""
    from django.contrib import admin as django_admin

    from apps.core.models import AuditEvent

    record_admin = django_admin.site._registry[BillingRecord]
    old_plan = _plan(name="Admin Confirm Old")
    new_plan = _plan(name="Admin Confirm New")
    record = _draft(member, old_plan)
    stale = BillingRecord.objects.get(pk=record.pk)

    reassign_draft_billing_record(
        record, new_plan, first_billing_month="2026-03", actor=None
    )
    stale.status = BillingRecord.Status.CONFIRMED

    _save_via_admin(record_admin, _admin_request(), stale, monkeypatch)

    record.refresh_from_db()
    assert record.status == BillingRecord.Status.CONFIRMED
    assert record.first_billing_month == "2026-03"
    assert AuditEvent.objects.filter(
        action=str(AuditEvent.Action.BILLING_RECORD_CONFIRMED),
        target_id=str(record.pk),
    ).exists()


def test_admin_save_refuses_override_after_concurrent_confirmation(member, monkeypatch):
    """The form validated against DRAFT; if a confirmation committed since, the
    locked re-check refuses the override AND refuses to reopen the record as a
    draft (a stale form must not undo the confirmation)."""
    from django.contrib import admin as django_admin

    record_admin = django_admin.site._registry[BillingRecord]
    plan = _plan(name="Admin Late Confirm")
    record = _draft(member, plan)
    stale = BillingRecord.objects.get(pk=record.pk)

    BillingRecord.objects.filter(pk=record.pk).update(
        status=BillingRecord.Status.CONFIRMED
    )
    stale.manual_amount_override = Decimal("90.00")
    stale.manual_override_reason = "Late override"
    stale.status = BillingRecord.Status.DRAFT

    messages_sent = _save_via_admin(record_admin, _admin_request(), stale, monkeypatch)

    record.refresh_from_db()
    assert record.status == BillingRecord.Status.CONFIRMED
    assert record.manual_amount_override is None
    assert record.final_amount == Decimal("300.00")
    assert "Apstiprinātiem ierakstiem pārēķins nav pieejams." in messages_sent
    assert "Apstiprinātu ierakstu nevar pārvērst melnrakstā." in messages_sent


@pytest.mark.django_db(transaction=True)
def test_concurrent_sibling_signings_rank_in_commit_order(member, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from django.db import close_old_connections, connection

    from apps.billing import services as billing_services
    from apps.members.models import Member

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL row locks required")

    sibling = Member.objects.create(full_name="Synthetic sibling", guardian=member.guardian)
    plan = _plan()
    first, second = [
        Agreement.objects.create(
            member=child,
            state=Agreement.State.GENERATED,
            generated_at=timezone.now(),
            billing_plan=plan,
            first_billing_month="2026-09",
        )
        for child in (member, sibling)
    ]
    first_drafted = Event()
    release_first = Event()
    second_started = Event()
    second_drafted = Event()
    original = billing_services.create_draft_billing_for_member

    def observe_draft(child, agreement):
        if agreement.pk == first.pk:
            first_drafted.set()
            assert release_first.wait(10)
        else:
            second_drafted.set()
        return original(child, agreement)

    def sign(pk):
        close_old_connections()
        try:
            _set_pg_session_timeouts()
            row = Agreement.objects.get(pk=pk)
            if pk == second.pk:
                second_started.set()
            mark_agreement_signed(row, actor=None)
        finally:
            connection.close()

    monkeypatch.setattr(billing_services, "create_draft_billing_for_member", observe_draft)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first_result = pool.submit(sign, first.pk)
        try:
            assert first_drafted.wait(10)
            second_result = pool.submit(sign, second.pk)
            assert second_started.wait(10)
            assert not second_drafted.wait(0.5)
        finally:
            release_first.set()
        first_result.result(timeout=10)
        second_result.result(timeout=10)

    first.refresh_from_db()
    second.refresh_from_db()
    assert first.signed_at < second.signed_at
    assert BillingRecord.objects.get(member=member).sibling_discount_percent_applied == Decimal("0")
    assert BillingRecord.objects.get(member=sibling).sibling_discount_percent_applied == Decimal("50")


@pytest.mark.django_db(transaction=True)
def test_signing_allows_concurrent_billing_record_foreign_key_check(member, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from django.db import close_old_connections, connection

    from apps.agreements import services as agreement_services
    from apps.billing.services import renew_member_billing
    from apps.members.models import Guardian

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL row locks required")

    plan = _plan()
    renewal_plan = _plan(season="2027/2028")
    agreement = Agreement.objects.create(
        member=member,
        state=Agreement.State.GENERATED,
        generated_at=timezone.now(),
        billing_plan=plan,
        first_billing_month="2026-09",
    )
    signing_locked_agreement = Event()
    lock = agreement_services._lock_agreement

    def observe_lock(row, **kwargs):
        locked = lock(row, **kwargs)
        signing_locked_agreement.set()
        return locked

    def sign():
        close_old_connections()
        try:
            _set_pg_session_timeouts()
            mark_agreement_signed(agreement, actor=None)
        finally:
            connection.close()

    monkeypatch.setattr(agreement_services, "_lock_agreement", observe_lock)
    _set_pg_session_timeouts()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            Guardian.objects.select_for_update().get(pk=member.guardian_id)
            signing = pool.submit(sign)
            assert signing_locked_agreement.wait(10)
            renewal = renew_member_billing(member, renewal_plan, first_billing_month="2027-09")
            assert renewal.agreement_id == agreement.pk
            # The renewal's deferred FK check runs at this commit while
            # signing still holds the agreement lock and needs the guardian.
        signing.result(timeout=10)

    agreement.refresh_from_db()
    assert agreement.state == Agreement.State.SIGNED
    assert BillingRecord.objects.filter(member=member).count() == 2
