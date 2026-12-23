"""The Hub must show real installment dates, never a schedule catch-up invalidated.

Past-due catch-up moves stored due dates. A plan-derived grid would keep
advertising the pre-catch-up dates, so the agreement card switches to the
persisted rows once they exist, labels them as real, and shows the month each
installment pays for (the snapshotted covered month) instead of letting one
catch-up date speak for several installments.
"""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

pytestmark = pytest.mark.django_db


@pytest.fixture
def application_with_agreement(approved_application):
    return approved_application


def _signed_record_with_rows(application, plan, *, rolled: bool):
    from apps.billing.models import BillingInvoice, BillingRecord

    member = application.approved_member
    agreement = member.agreements.get(is_current=True)
    agreement.billing_plan = plan
    agreement.first_billing_month = "2026-09"
    agreement.state = agreement.State.SIGNED
    agreement.signed_at = timezone.now()
    agreement.save(
        update_fields=["billing_plan", "first_billing_month", "state", "signed_at"]
    )
    record = BillingRecord.objects.create(
        member=member,
        plan=plan,
        season=plan.season,
        base_amount=plan.annual_amount,
        final_amount=plan.annual_amount,
        first_billing_month="2026-09",
        scheduled_installment_count=2,
        status=BillingRecord.Status.CONFIRMED,
    )
    sept = BillingInvoice.objects.create(
        billing_record=record,
        sequence=1,
        due_date=datetime.date(2027, 1, 20) if rolled else datetime.date(2026, 9, 20),
        amount=Decimal("150.00"),
        covered_month=datetime.date(2026, 9, 1),
        external_invoice_id="inv-1",
        external_status="created",
    )
    feb = BillingInvoice.objects.create(
        billing_record=record,
        sequence=2,
        due_date=datetime.date(2027, 2, 20),
        amount=Decimal("150.00"),
        covered_month=datetime.date(2027, 2, 1),
        external_invoice_id="inv-2",
        external_status="created",
    )
    return record, sept, feb


def test_agreement_card_shows_real_dates_and_covered_month_after_catch_up(
    client, reviewer, application_with_agreement, default_plan
):
    _signed_record_with_rows(application_with_agreement, default_plan, rolled=True)

    client.force_login(reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    # Real state, labelled as such — never the plan-derived restatement.
    assert "Rēķinu termiņi" in body
    assert "Aprēķinātais grafiks" not in body
    # The rolled September installment is due in January but still says September.
    assert "20.01.2027" in body
    assert "September 2026" in body
    # The untouched February installment keeps its own month.
    assert "February 2027" in body
    assert "20.02.2027" in body
    # Staff are told why a due date can sit in a later month than the row's month.
    assert "Kavētiem maksājumiem termiņš var būt pārcelts" in body
    # The stale pre-catch-up date never appears as a termiņš.
    assert "20.09.2026" not in body


def test_agreement_card_without_rows_still_renders_the_calculated_schedule(
    client, reviewer, application_with_agreement, default_plan
):
    """No rows yet: the grid is a calculation, and must say so."""
    from apps.billing.models import BillingRecord

    member = application_with_agreement.approved_member
    agreement = member.agreements.get(is_current=True)
    agreement.billing_plan = default_plan
    agreement.first_billing_month = "2026-09"
    agreement.state = agreement.State.SIGNED
    agreement.signed_at = timezone.now()
    agreement.save(
        update_fields=["billing_plan", "first_billing_month", "state", "signed_at"]
    )
    BillingRecord.objects.create(
        member=member,
        plan=default_plan,
        season=default_plan.season,
        base_amount=default_plan.annual_amount,
        final_amount=default_plan.annual_amount,
        first_billing_month="2026-09",
        scheduled_installment_count=2,
        status=BillingRecord.Status.DRAFT,
    )

    client.force_login(reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    assert "Aprēķinātais grafiks" in body
    assert "Rēķinu termiņi" not in body


def test_billing_page_marks_a_rolled_invoice_with_the_month_it_covers(
    client, reviewer, application_with_agreement, default_plan
):
    _signed_record_with_rows(application_with_agreement, default_plan, rolled=True)

    client.force_login(reviewer)
    body = client.get(
        reverse("admin_hub:billing", args=[application_with_agreement.pk])
    ).content.decode()

    # The step-6 table lists actual invoices; the rolled one carries its period.
    assert "20.01.2027" in body
    assert "par September 2026" in body
    # An unrolled row gets no period hint (its due date already says the month).
    assert body.count("par February 2027") == 0


def test_billing_preview_discloses_that_past_dates_can_move(
    client, reviewer, application_with_agreement, default_plan
):
    """The step-6 preview is a calculation: it must say that a date already in
    the past will be moved at push time, so staff never read it as final."""
    from apps.billing.models import BillingRecord

    member = application_with_agreement.approved_member
    agreement = member.agreements.get(is_current=True)
    agreement.billing_plan = default_plan
    agreement.first_billing_month = "2026-09"
    agreement.state = agreement.State.SIGNED
    agreement.signed_at = timezone.now()
    agreement.save(
        update_fields=["billing_plan", "first_billing_month", "state", "signed_at"]
    )
    BillingRecord.objects.create(
        member=member,
        plan=default_plan,
        season=default_plan.season,
        base_amount=default_plan.annual_amount,
        final_amount=default_plan.annual_amount,
        first_billing_month="2026-09",
        scheduled_installment_count=2,
        status=BillingRecord.Status.DRAFT,
    )

    client.force_login(reviewer)
    body = client.get(
        reverse("admin_hub:billing", args=[application_with_agreement.pk])
    ).content.decode()

    assert "Rēķinu priekšskatījums" in body
    assert "izrakstīšanas brīdī tas tiks pārcelts uz nākamo maksājuma dienu" in body
    assert "faktiskie termiņi var atšķirties" in body


def test_model_property_flags_only_rolled_rows(application_with_agreement, default_plan):
    _record, sept, feb = _signed_record_with_rows(
        application_with_agreement, default_plan, rolled=True
    )

    assert sept.is_due_date_rolled is True
    assert feb.is_due_date_rolled is False


def test_cancelled_installments_are_excluded_and_said_so(
    client, reviewer, application_with_agreement, default_plan
):
    """A locally cancelled installment is not a payment schedule: the card must
    not present it as a termiņš, and must not silently drop it either."""
    from django.utils import timezone

    _record, sept, _feb = _signed_record_with_rows(
        application_with_agreement, default_plan, rolled=True
    )
    sept.cancelled_at = timezone.now()
    sept.cancellation_reason = "test"
    sept.save(update_fields=["cancelled_at", "cancellation_reason", "updated_at"])

    client.force_login(reviewer)
    body = client.get(
        reverse("admin_hub:agreement", args=[application_with_agreement.pk])
    ).content.decode()

    assert "Rēķinu termiņi" in body
    assert "Atceltie rēķini šajā sarakstā nav iekļauti." in body
    assert "20.01.2027" not in body
    assert "20.02.2027" in body
