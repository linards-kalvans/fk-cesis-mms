"""Admin month control accepts a past first billing month before signing.

The staff-facing agreement module is the only place a *pre-signing* agreement
gets its billing intent. It posts the same ``set_billing_setup`` action the
Admin Hub step-5 form uses, so this covers the rendered control end to end:
a month that already started is a legitimate choice and must persist (with the
snapshot count for that month), instead of being rejected as a backdate.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse

from apps.agreements.models import Agreement
from apps.agreements.services import get_current_agreement
from apps.core.models import AuditEvent
from apps.registrations.services import approve_application

pytestmark = [pytest.mark.django_db, pytest.mark.admin_view]

PINNED_TODAY = date(2026, 8, 21)


@pytest.fixture
def reviewer(db):
    from django.contrib.auth.models import User

    return User.objects.create_user(username="reviewer_past_month", is_staff=True)


@pytest.fixture
def pinned_clock(monkeypatch):
    monkeypatch.setattr(
        "apps.billing.services.timezone.localdate", lambda: PINNED_TODAY
    )
    return PINNED_TODAY


@pytest.fixture
def plan(db):
    from apps.billing.models import MembershipPlan

    return MembershipPlan.objects.create(
        name="Past-Month Admin Plan",
        season="2026/2027",
        annual_amount=Decimal("300.00"),
        installment_count=10,
        first_installment_month=9,
        payment_due_day=20,
        skip_months="7,12",
        billing_start_cutoff_day=20,
        is_active=True,
    )


def _review_action_url(app_id):
    return reverse(
        "admin:registrations_registrationapplication_review-action", args=[app_id]
    )


def test_review_action_persists_a_past_first_billing_month(
    pinned_clock, staff_client, submitted_application, reviewer, plan
):
    """POSTing 2026-03 (well before the 2026-09 cutoff default) stores the plan
    and the month, audits the count derived from that month, and never renders
    the retired backdate refusal."""
    app = approve_application(submitted_application, reviewer)
    agreement = get_current_agreement(app.approved_member)
    assert agreement is not None
    assert agreement.state == Agreement.State.GENERATED

    response = staff_client.post(
        _review_action_url(app.pk),
        {
            "action": "set_billing_setup",
            "billing_plan": plan.pk,
            "first_billing_month": "2026-03",
        },
        follow=True,
    )

    assert response.status_code == 200
    body = response.content.decode()
    assert "Izvēlētais mēnesis ir pirms pirmā pieejamā rēķina mēneša." not in body

    agreement.refresh_from_db()
    assert agreement.billing_plan_id == plan.pk
    assert agreement.first_billing_month == "2026-03"

    audit = AuditEvent.objects.get(
        action=str(AuditEvent.Action.BILLING_PLAN_ASSIGNED),
        target_id=agreement.pk,
    )
    assert audit.metadata["new_first_billing_month"] == "2026-03"
    assert audit.metadata["scheduled_installment_count"] == 8


def test_review_action_still_refuses_a_month_outside_the_season_year(
    pinned_clock, staff_client, submitted_application, reviewer, plan
):
    """Season-year validation is untouched by allowing past months: 2027 is
    not the 2026/2027 plan's start year and the Latvian next-year message
    still renders."""
    app = approve_application(submitted_application, reviewer)
    agreement = get_current_agreement(app.approved_member)

    response = staff_client.post(
        _review_action_url(app.pk),
        {
            "action": "set_billing_setup",
            "billing_plan": plan.pk,
            "first_billing_month": "2027-09",
        },
        follow=True,
    )

    assert response.status_code == 200
    assert "Nākamajam gadam izvēlieties aktīvu norēķinu plānu." in response.content.decode()

    agreement.refresh_from_db()
    assert agreement.first_billing_month == ""
