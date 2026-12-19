"""Past first billing months are valid staff choices.

A first billing month that already started (an earlier month inside the plan's
season) must be accepted, because signing or approval routinely lands weeks
after the billing window opened. The snapshot (calendar-year partial base +
``scheduled_installment_count``) is still derived from the chosen month — never
from today's date, and never from the signing date.

What stays refused:
  * a month outside the plan's season start year (``next year plan required``);
  * a skip month is still normalized forward, not persisted raw;
  * ``set_billing_setup`` still refuses SIGNED / SUPERSEDED / DISCONTINUED
    agreements (the record owns billing after signing);
  * ``reassign_draft_billing_record`` still refuses confirmed records and any
    record with an invoice already pushed to Invoice Ninja or already emailed
    to a parent.
"""

from __future__ import annotations

import datetime
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.agreements.models import Agreement
from apps.agreements.services import (
    create_agreement_for_member,
    mark_agreement_signed,
    set_billing_setup,
)
from apps.billing.models import BillingInvoice, BillingRecord, MembershipPlan
from apps.billing.services import reassign_draft_billing_record
from apps.core.models import AuditEvent

pytestmark = pytest.mark.django_db

# The billing clock used by every test here. With ``billing_start_cutoff_day=20``
# the cutoff-derived default month is 2026-09, so anything from 2026-08 back is
# "past" and the previous behaviour refused it.
PINNED_TODAY = date(2026, 8, 21)
DERIVED_DEFAULT_MONTH = "2026-09"


def _plan(**overrides):
    """The shared 2026/2027 plan: €300 over 10 installments, skips Jul + Dec."""
    defaults = dict(
        name="Past-Month Plan",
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


@pytest.fixture
def pinned_clock(monkeypatch):
    """Pin the billing clock so "past" is deterministic, not run-date dependent."""
    monkeypatch.setattr(
        "apps.billing.services.timezone.localdate", lambda: PINNED_TODAY
    )
    return PINNED_TODAY


@pytest.fixture
def plan(db):
    return _plan()


@pytest.fixture
def unsigned_agreement(db, member):
    """A GENERATED agreement with no billing intent (no default plan exists)."""
    return create_agreement_for_member(member, Agreement.SigningPath.PAPER)


def _signed_agreement(member, plan, first_billing_month=DERIVED_DEFAULT_MONTH):
    agreement = create_agreement_for_member(member, Agreement.SigningPath.PAPER)
    agreement.billing_plan = plan
    agreement.first_billing_month = first_billing_month
    agreement.state = Agreement.State.SIGNED
    agreement.signed_at = timezone.now()
    agreement.save(
        update_fields=[
            "billing_plan",
            "first_billing_month",
            "state",
            "signed_at",
        ]
    )
    return agreement


def _draft_record(member, plan, agreement=None, **overrides):
    defaults = dict(
        member=member,
        plan=plan,
        agreement=agreement,
        season=plan.season,
        base_amount=plan.annual_amount,
        final_amount=plan.annual_amount,
        first_billing_month="",
        status=BillingRecord.Status.DRAFT,
    )
    defaults.update(overrides)
    return BillingRecord.objects.create(**defaults)


# ---------------------------------------------------------------------------
# 1. set_billing_setup accepts past months on an unsigned agreement
# ---------------------------------------------------------------------------


class TestSetBillingSetupAcceptsPastMonths:
    def test_past_month_inside_the_season_year_is_persisted(
        self, pinned_clock, unsigned_agreement, plan
    ):
        """2026-03 is months before the 2026-09 cutoff default, but it is in
        the plan's season start year, so it must be accepted and persisted
        verbatim rather than refused as a backdate."""
        set_billing_setup(unsigned_agreement, plan, "2026-03", actor=None)

        unsigned_agreement.refresh_from_db()
        assert unsigned_agreement.billing_plan_id == plan.pk
        assert unsigned_agreement.first_billing_month == "2026-03"

    def test_current_month_before_the_cutoff_floor_is_persisted(
        self, pinned_clock, unsigned_agreement, plan
    ):
        """2026-08 is the current month while the cutoff-derived default is
        2026-09; staff must still be able to bill from the month that is
        already running."""
        set_billing_setup(unsigned_agreement, plan, "2026-08", actor=None)

        unsigned_agreement.refresh_from_db()
        assert unsigned_agreement.first_billing_month == "2026-08"

    def test_raw_skip_month_still_normalizes_forward(
        self, pinned_clock, unsigned_agreement, plan
    ):
        """Normalization survives the change: raw 2026-07 (a skip month) lands
        on 2026-08, and that normalized past month is accepted."""
        set_billing_setup(unsigned_agreement, plan, "2026-07", actor=None)

        unsigned_agreement.refresh_from_db()
        assert unsigned_agreement.first_billing_month == "2026-08"

    def test_audit_records_the_past_month_snapshot_count(
        self, pinned_clock, unsigned_agreement, plan
    ):
        """The audit event carries the count derived from the *chosen* past
        month (Mar–Nov 2026 = 8 billable months), not from today."""
        set_billing_setup(unsigned_agreement, plan, "2026-03", actor=None)

        audit = AuditEvent.objects.get(
            action=str(AuditEvent.Action.BILLING_PLAN_ASSIGNED)
        )
        # ``AuditEvent.target_id`` is a CharField, so compare as strings.
        assert str(audit.target_id) == str(unsigned_agreement.pk)
        assert audit.metadata["new_first_billing_month"] == "2026-03"
        assert audit.metadata["scheduled_installment_count"] == 8

    def test_signing_snapshots_the_past_month_partial_amount(
        self, pinned_clock, unsigned_agreement, plan, member
    ):
        """End to end: a past month set on the agreement becomes the signed
        record's snapshot — count 8, base €300 × 8 / 10 = €240.00 — and the
        agreement's own month is untouched by the signing date."""
        set_billing_setup(unsigned_agreement, plan, "2026-03", actor=None)
        mark_agreement_signed(unsigned_agreement, actor=None)

        unsigned_agreement.refresh_from_db()
        assert unsigned_agreement.state == Agreement.State.SIGNED
        assert unsigned_agreement.first_billing_month == "2026-03"

        record = BillingRecord.objects.get(member=member)
        assert record.plan_id == plan.pk
        assert record.first_billing_month == "2026-03"
        assert record.scheduled_installment_count == 8
        assert record.base_amount == Decimal("240.00")
        assert record.final_amount == Decimal("240.00")


# ---------------------------------------------------------------------------
# 2. set_billing_setup keeps its remaining guards
# ---------------------------------------------------------------------------


class TestSetBillingSetupGuardsThatStay:
    def test_month_in_a_later_season_year_is_refused(
        self, pinned_clock, unsigned_agreement, plan
    ):
        """Season-year validation is preserved: 2027 is not the 2026/2027
        plan's start year, so staff must pick a next-year plan."""
        with pytest.raises(ValueError, match="next year plan required"):
            set_billing_setup(unsigned_agreement, plan, "2027-09", actor=None)

        unsigned_agreement.refresh_from_db()
        assert unsigned_agreement.billing_plan_id is None
        assert unsigned_agreement.first_billing_month == ""
        assert not AuditEvent.objects.filter(
            action=str(AuditEvent.Action.BILLING_PLAN_ASSIGNED)
        ).exists()

    def test_month_in_an_earlier_year_is_refused_as_a_year_mismatch(
        self, pinned_clock, unsigned_agreement, plan
    ):
        """An earlier year is a *year* mismatch, not a backdate: 2025 falls
        outside the 2026/2027 season, so the refusal must be the season-year
        one that the admin maps to the Latvian 'choose a next-year plan'
        message."""
        with pytest.raises(ValueError, match="next year plan required"):
            set_billing_setup(unsigned_agreement, plan, "2025-06", actor=None)

        unsigned_agreement.refresh_from_db()
        assert unsigned_agreement.first_billing_month == ""

    def test_signed_agreement_still_refuses_billing_setup(
        self, pinned_clock, member, plan
    ):
        """After signing the record owns billing; the agreement's billing
        intent is locked even for an accepted past month."""
        agreement = _signed_agreement(member, plan)

        with pytest.raises(ValueError, match="after signing"):
            set_billing_setup(agreement, plan, "2026-03", actor=None)

        agreement.refresh_from_db()
        assert agreement.first_billing_month == DERIVED_DEFAULT_MONTH


# ---------------------------------------------------------------------------
# 3. reassign_draft_billing_record accepts past months on a DRAFT record
# ---------------------------------------------------------------------------


class TestReassignDraftAcceptsPastMonths:
    def test_reassign_to_a_past_month_updates_snapshot_and_agreement(
        self, pinned_clock, member
    ):
        """A signed agreement cannot use set_billing_setup, so a still-DRAFT
        record is the safe edit path: reassigning to 2026-03 must recompute
        the snapshot (count 8, base €240.00) and carry the new plan/month onto
        the linked agreement in the same transaction."""
        old_plan = _plan(name="Past-Month Old", annual_amount=Decimal("300.00"))
        new_plan = _plan(name="Past-Month New", annual_amount=Decimal("300.00"))
        agreement = _signed_agreement(member, old_plan)
        record = _draft_record(member, old_plan, agreement=agreement)

        reassign_draft_billing_record(
            record, new_plan, first_billing_month="2026-03", actor=None
        )

        record.refresh_from_db()
        assert record.plan_id == new_plan.pk
        assert record.season == new_plan.season
        assert record.first_billing_month == "2026-03"
        assert record.scheduled_installment_count == 8
        assert record.base_amount == Decimal("240.00")
        assert record.discount_amount == Decimal("0.00")
        assert record.final_amount == Decimal("240.00")

        agreement.refresh_from_db()
        assert agreement.billing_plan_id == new_plan.pk
        assert agreement.first_billing_month == "2026-03"

        audit = AuditEvent.objects.get(
            action=str(AuditEvent.Action.BILLING_RECORD_REASSIGNED)
        )
        assert audit.metadata["new_first_billing_month"] == "2026-03"
        assert audit.metadata["scheduled_installment_count"] == 8

    def test_reassign_to_a_past_month_keeps_the_stored_tier_snapshot(
        self, pinned_clock, member
    ):
        """The stored 50 % family tier is applied to the past-month partial
        base: €240.00 − €120.00 = €120.00, and the percent itself never
        recomputes."""
        old_plan = _plan(name="Tier Old")
        new_plan = _plan(name="Tier New")
        agreement = _signed_agreement(member, old_plan)
        record = _draft_record(
            member,
            old_plan,
            agreement=agreement,
            sibling_discount_percent_applied=Decimal("50.00"),
            discount_amount=Decimal("150.00"),
            final_amount=Decimal("150.00"),
        )

        reassign_draft_billing_record(
            record, new_plan, first_billing_month="2026-03", actor=None
        )

        record.refresh_from_db()
        assert record.sibling_discount_percent_applied == Decimal("50.00")
        assert record.base_amount == Decimal("240.00")
        assert record.discount_amount == Decimal("120.00")
        assert record.final_amount == Decimal("120.00")

    def test_reassign_normalizes_a_skip_month_to_a_past_billable_month(
        self, pinned_clock, member
    ):
        """A raw skip month is still normalized forward on reassignment — raw
        2026-07 becomes 2026-08, count 4, base €120.00."""
        old_plan = _plan(name="Skip Old")
        new_plan = _plan(name="Skip New")
        agreement = _signed_agreement(member, old_plan)
        record = _draft_record(member, old_plan, agreement=agreement)

        reassign_draft_billing_record(
            record, new_plan, first_billing_month="2026-07", actor=None
        )

        record.refresh_from_db()
        assert record.first_billing_month == "2026-08"
        assert record.scheduled_installment_count == 4
        assert record.base_amount == Decimal("120.00")

        agreement.refresh_from_db()
        assert agreement.first_billing_month == "2026-08"


# ---------------------------------------------------------------------------
# 4. reassign_draft_billing_record keeps its safety fence
# ---------------------------------------------------------------------------


class TestReassignGuardsThatStay:
    def test_confirmed_record_still_refused_for_a_past_month(
        self, pinned_clock, member, plan
    ):
        new_plan = _plan(name="Confirmed Guard")
        agreement = _signed_agreement(member, plan)
        record = _draft_record(
            member,
            plan,
            agreement=agreement,
            status=BillingRecord.Status.CONFIRMED,
        )

        with pytest.raises(ValueError, match="confirmed"):
            reassign_draft_billing_record(
                record, new_plan, first_billing_month="2026-03", actor=None
            )

        record.refresh_from_db()
        assert record.plan_id == plan.pk
        assert record.first_billing_month == ""

    def test_pushed_invoice_still_refused_for_a_past_month(
        self, pinned_clock, member, plan
    ):
        new_plan = _plan(name="Pushed Guard")
        agreement = _signed_agreement(member, plan)
        record = _draft_record(member, plan, agreement=agreement)
        BillingInvoice.objects.create(
            billing_record=record,
            sequence=1,
            due_date=datetime.date(2026, 3, 20),
            amount=Decimal("30.00"),
            external_invoice_id="ext-past-month",
        )

        with pytest.raises(ValueError, match="invoice"):
            reassign_draft_billing_record(
                record, new_plan, first_billing_month="2026-03", actor=None
            )

        record.refresh_from_db()
        assert record.plan_id == plan.pk
        assert record.first_billing_month == ""

    def test_sent_invoice_still_refused_for_a_past_month(
        self, pinned_clock, member, plan
    ):
        new_plan = _plan(name="Sent Guard")
        agreement = _signed_agreement(member, plan)
        record = _draft_record(member, plan, agreement=agreement)
        BillingInvoice.objects.create(
            billing_record=record,
            sequence=1,
            due_date=datetime.date(2026, 3, 20),
            amount=Decimal("30.00"),
            sent_at=timezone.now(),
        )

        with pytest.raises(ValueError, match="sent"):
            reassign_draft_billing_record(
                record, new_plan, first_billing_month="2026-03", actor=None
            )

        record.refresh_from_db()
        assert record.plan_id == plan.pk
        assert record.first_billing_month == ""

    def test_month_in_another_season_year_still_refused_on_reassign(
        self, pinned_clock, member, plan
    ):
        """Season-year validation is preserved on the record path too: a month
        in 2025/2027 is refused and nothing is mutated or audited."""
        new_plan = _plan(name="Year Guard")
        agreement = _signed_agreement(member, plan)
        record = _draft_record(member, plan, agreement=agreement)

        with pytest.raises(ValueError, match="next year plan required"):
            reassign_draft_billing_record(
                record, new_plan, first_billing_month="2025-06", actor=None
            )

        record.refresh_from_db()
        assert record.plan_id == plan.pk
        assert record.first_billing_month == ""
        assert record.scheduled_installment_count is None
        assert not AuditEvent.objects.filter(
            action=str(AuditEvent.Action.BILLING_RECORD_REASSIGNED)
        ).exists()
        agreement.refresh_from_db()
        assert agreement.billing_plan_id == plan.pk


# ---------------------------------------------------------------------------
# 5. User-facing month controls
# ---------------------------------------------------------------------------


class TestAdminMonthControlsAcceptPastMonths:
    def test_reassign_view_persists_a_past_month(
        self, pinned_clock, staff_client, member, plan
    ):
        """The admin reassignment form is the staff control for a signed
        agreement's DRAFT record: posting 2026-03 must succeed and persist."""
        new_plan = _plan(name="Admin Past-Month", annual_amount=Decimal("300.00"))
        agreement = _signed_agreement(member, plan)
        record = _draft_record(member, plan, agreement=agreement)

        url = reverse("admin:billing_billingrecord_reassign", args=[record.pk])
        response = staff_client.post(
            url,
            {"billing_plan": new_plan.pk, "first_billing_month": "2026-03"},
            follow=True,
        )

        assert response.status_code == 200
        body = response.content.decode()
        # The refusal this change removes must be gone from the response.
        assert "pirms pirmā pieejamā rēķina mēneša" not in body

        record.refresh_from_db()
        assert record.plan_id == new_plan.pk
        assert record.first_billing_month == "2026-03"
        assert record.scheduled_installment_count == 8
        assert record.base_amount == Decimal("240.00")


# Templates that offer the first-billing-month control to staff. A client-side
# ``min`` floor would make every past month unselectable even after the service
# accepts it, so the control must stay unbounded.
_MONTH_CONTROL_TEMPLATES = [
    "templates/registrations/admin/_agreement_module.html",
    "templates/admin/billing/billingrecord/reassign_confirm.html",
    "templates/admin_hub/agreement.html",
    "templates/admin/members/guardian/family_hub.html",
]


@pytest.mark.parametrize("template", _MONTH_CONTROL_TEMPLATES)
def test_month_control_has_no_client_side_floor(template):
    repo_root = Path(__file__).resolve().parents[2]
    source = (repo_root / template).read_text(encoding="utf-8")

    match = re.search(
        r'<input[^>]*name="first_billing_month"[^>]*>', source, re.IGNORECASE
    )
    assert match is not None, f"expected a first_billing_month input in {template}"
    tag = match.group(0)
    assert 'type="month"' in tag, f"{template} must keep the native month input"
    assert "min=" not in tag, (
        f"{template} must not block past months with a client-side min floor"
    )
