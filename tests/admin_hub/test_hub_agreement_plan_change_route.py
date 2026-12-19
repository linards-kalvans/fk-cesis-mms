"""Step 5 must reach the endpoint that actually owns the plan.

Once an agreement is signed the plan stops being an *intent* on the agreement
and becomes the ``BillingRecord``'s own data: ``set_billing_setup`` deliberately
refuses that state. The only route that can still change the plan and the first
billing month is ``admin:billing_billingrecord_reassign``.

Since 2026-09-10 (``feat(admin-hub): make billing page invoices only``) step 6
renders invoices only — it has no plan control at all. The step-5 card kept
pointing at it ("Mainīt 6. solī"), so the route that ``views._billing_change_route``
computes was never reachable from the Hub and staff had a dead end: no way to
move a signed agreement's first billing month, including to a month that has
already started.

These tests pin the corrected navigation and every locked state it must not
dangle a link for.
"""

from __future__ import annotations

import re

import pytest
from django.urls import reverse
from django.utils import timezone

pytestmark = [pytest.mark.django_db, pytest.mark.admin_view]

HUB_RETURN = "http://testserver"


def _sign_with_record(application, *, month="2026-09", **record_overrides):
    """A signed agreement plus its draft BillingRecord — the state staff hit
    when they need to correct an existing agreement's plan or first month."""
    from apps.billing.models import BillingRecord

    member = application.approved_member
    agreement = member.agreements.get(is_current=True)
    agreement.state = agreement.State.SIGNED
    agreement.sent_at = timezone.now()
    agreement.signed_at = timezone.now()
    agreement.save(update_fields=["state", "sent_at", "signed_at"])
    plan = agreement.billing_plan
    defaults = dict(
        member=member,
        agreement=agreement,
        plan=plan,
        season=plan.season,
        base_amount=plan.annual_amount,
        final_amount=plan.annual_amount,
        first_billing_month=month,
        scheduled_installment_count=plan.installment_count,
        status=BillingRecord.Status.DRAFT,
    )
    defaults.update(record_overrides)
    return agreement, BillingRecord.objects.create(**defaults)


def _body(client, application, user):
    client.force_login(user)
    url = reverse("admin_hub:agreement", args=[application.pk])
    response = client.get(url)
    assert response.status_code == 200
    return response.content.decode()


def _reassign_url(record) -> str:
    return str(
        reverse("admin:billing_billingrecord_reassign", args=[record.pk])
    )


def _hub_url(application) -> str:
    return str(reverse("admin_hub:agreement", args=[application.pk]))


def _invoice(record, **overrides):
    from datetime import date
    from decimal import Decimal

    from apps.billing.models import BillingInvoice

    defaults = dict(
        billing_record=record,
        sequence=1,
        due_date=date(2026, 9, 20),
        amount=Decimal("50.00"),
    )
    defaults.update(overrides)
    return BillingInvoice.objects.create(**defaults)


def test_step_5_links_to_the_reassignment_route_for_a_draft_record(
    client, acting_reviewer, approved_application
):
    """The read-only plan card must point at the endpoint that owns the plan
    now — the draft record's reassignment form — and return the reviewer to
    step 5 afterwards."""
    _agreement, record = _sign_with_record(approved_application)

    body = _body(client, approved_application, acting_reviewer)

    reassign = _reassign_url(record)
    assert re.search(
        rf'<a[^>]*href="{re.escape(reassign)}\?[^"]*"[^>]*>[^<]*Pārpiešķirt',
        body,
    ), "step 5 must link to the record's own reassignment form"
    # ...and it comes back here. The reassign form has no action attribute, so
    # a `next` in the URL survives the POST query string.
    from django.utils.http import urlencode

    expected_next = urlencode(
        {"next": f"{HUB_RETURN}{_hub_url(approved_application)}"}
    )
    assert expected_next in body
    # The retired pointer promised a control step 6 no longer has.
    assert "Mainīt 6. solī" not in body
    # Still read-only: no second set_billing_setup form on a signed agreement.
    assert 'value="set_billing_setup"' not in body


def test_the_linked_reassignment_route_is_reachable_and_keeps_a_past_month(
    client, acting_reviewer, approved_application
):
    """Following the link must land on a working form, and an existing
    agreement's first month must be movable to a month that already started
    (staff correct a season that is already under way)."""
    agreement, record = _sign_with_record(approved_application)
    plan = agreement.billing_plan
    client.force_login(acting_reviewer)
    url = _reassign_url(record)

    page = client.get(url)
    assert page.status_code == 200
    body = page.content.decode()
    assert 'name="billing_plan"' in body
    assert 'name="first_billing_month"' in body
    assert f'value="{agreement.first_billing_month}"' in body

    response = client.post(
        f"{url}?next={_hub_url(approved_application)}",
        {"billing_plan": plan.pk, "first_billing_month": "2026-03"},
    )

    assert response.status_code == 302
    assert response["Location"].endswith(_hub_url(approved_application))
    record.refresh_from_db()
    assert record.first_billing_month == "2026-03"
    agreement.refresh_from_db()
    assert agreement.first_billing_month == "2026-03"


def test_confirmed_record_hides_the_link_and_refuses_the_change(
    client, acting_reviewer, approved_application, active_plan
):
    from apps.billing.models import BillingRecord

    _agreement, record = _sign_with_record(approved_application)
    record.status = BillingRecord.Status.CONFIRMED
    record.save(update_fields=["status"])

    body = _body(client, approved_application, acting_reviewer)

    assert _reassign_url(record) not in body
    assert "Maksājumu ieraksts ir apstiprināts un bloķēts" in body

    # The endpoint refuses it too, so offering the link would only mislead.
    client.force_login(acting_reviewer)
    client.post(
        _reassign_url(record),
        {"billing_plan": active_plan.pk, "first_billing_month": "2026-03"},
    )
    record.refresh_from_db()
    assert record.plan_id != active_plan.pk


def test_pushed_invoice_hides_the_link_and_names_the_reason(
    client, acting_reviewer, approved_application
):
    _agreement, record = _sign_with_record(approved_application)
    _invoice(record, external_invoice_id="in-123")

    body = _body(client, approved_application, acting_reviewer)

    assert _reassign_url(record) not in body
    assert "Rēķini jau ir izrakstīti Invoice Ninja" in body


def test_sent_invoice_hides_the_link_and_names_the_reason(
    client, acting_reviewer, approved_application
):
    _agreement, record = _sign_with_record(approved_application)
    _invoice(record, sent_at=timezone.now())

    body = _body(client, approved_application, acting_reviewer)

    assert _reassign_url(record) not in body
    assert "Rēķini jau ir nosūtīti vecākam" in body


def test_in_flight_push_hides_the_link_and_names_the_reason(
    client, acting_reviewer, approved_application
):
    """A committed ``pending`` claim is refused by the service, so the Hub must
    not offer the form: the record is draft only because someone moved it back
    while the worker still owns the invoices."""
    _agreement, record = _sign_with_record(approved_application)
    record.external_status = "pending"
    record.save(update_fields=["external_status"])

    body = _body(client, approved_application, acting_reviewer)

    assert _reassign_url(record) not in body
    assert "Rēķinu izrakstīšana jau notiek" in body


def test_staff_without_billing_permission_gets_no_link(
    client, reviewer, approved_application
):
    """``reassign_view`` raises PermissionDenied without ``change_billingrecord``;
    the skin must not render a control for an account it would refuse."""
    _agreement, record = _sign_with_record(approved_application)

    body = _body(client, approved_application, reviewer)

    assert _reassign_url(record) not in body
    assert "nav tiesību mainīt norēķinu ierakstu" in body


def test_staff_with_the_application_permission_but_not_billing_gets_no_link(
    client, approved_application
):
    """The real reviewer account shape: staff who may edit the application (so
    every review action works) but who was never granted the billing model.

    ``BillingRecordAdmin.reassign_view`` is gated on ``change_billingrecord``
    alone, so this account is refused there even though it can approve, sign
    and void. The Hub must read that same permission, not the application's.
    """
    from django.contrib.auth.models import Permission, User

    user = User.objects.create_user(username="app_only_reviewer", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(codename="change_registrationapplication")
    )
    _agreement, record = _sign_with_record(approved_application)

    body = _body(client, approved_application, user)

    assert _reassign_url(record) not in body
    assert "nav tiesību mainīt norēķinu ierakstu" in body
    # ...and the route really is refused for this account.
    client.force_login(user)
    refused = client.get(_reassign_url(record))
    assert refused.status_code == 403


@pytest.mark.parametrize(
    "state",
    ["VOID", "SUPERSEDED", "DISCONTINUED"],
)
@pytest.mark.parametrize("with_record", [True, False])
def test_terminal_agreement_states_offer_no_plan_change_link(
    client, acting_reviewer, approved_application, state, with_record
):
    """A void / superseded / discontinued agreement has no plan to change.

    This is the regression the review caught: the terminal branch used to fall
    through ``_billing_change_route``'s "not locked yet" case — which returns
    the POST-only ``review-action`` endpoint — and render it as a GET anchor
    labelled "Pārpiešķirt norēķinu ierakstu", under a sentence claiming the
    agreement is signed. Nothing about that is true for a void row.
    """
    from apps.agreements.models import Agreement

    member = approved_application.approved_member
    agreement = member.agreements.get(is_current=True)
    if with_record:
        _agreement, record = _sign_with_record(approved_application)
        agreement = _agreement
    else:
        record = None
    agreement.state = getattr(Agreement.State, state)
    agreement.save(update_fields=["state"])

    body = _body(client, approved_application, acting_reviewer)

    review_action = reverse(
        "admin:registrations_registrationapplication_review-action",
        args=[approved_application.pk],
    )
    # No plan-change anchor at all — neither the reassignment form nor the
    # POST-only review endpoint dressed up as a link.
    assert "Pārpiešķirt norēķinu ierakstu" not in body
    assert not re.search(
        rf'<a[^>]*href="{re.escape(review_action)}', body
    ), "a POST-only endpoint must never be rendered as a GET link"
    if record is not None:
        assert _reassign_url(record) not in body
    # ...and the card must not claim a signature that does not exist.
    assert "tāpēc plāns pieder maksājumu ierakstam" not in body
    expected = {
        "VOID": "Līgums ir atcelts, tāpēc plānu mainīt nevar",
        "SUPERSEDED": "Šis līgums ir aizstāts ar jaunāku līgumu",
        "DISCONTINUED": "Dalība ir pārtraukta, tāpēc plānu mainīt nevar",
    }[state]
    assert expected in body


def test_reassignment_form_cancel_returns_to_the_validated_next(
    client, acting_reviewer, approved_application
):
    """The reassignment form is reached from step 5, so its cancel link must
    come back there — but only for a ``next`` the endpoint already accepts.
    An off-site ``next`` still falls back to the record's change page."""
    _agreement, record = _sign_with_record(approved_application)
    client.force_login(acting_reviewer)
    url = _reassign_url(record)
    hub = f"{HUB_RETURN}{_hub_url(approved_application)}"

    page = client.get(url, {"next": hub})
    assert page.status_code == 200
    cancel = re.search(r'<a[^>]*href="([^"]*)"[^>]*>\s*Atcelt', page.content.decode())
    assert cancel is not None, "the form must keep its cancel control"
    assert cancel.group(1) == hub

    hostile = client.get(url, {"next": "https://evil.example/steal"})
    cancel = re.search(
        r'<a[^>]*href="([^"]*)"[^>]*>\s*Atcelt', hostile.content.decode()
    )
    assert cancel is not None
    assert cancel.group(1) == reverse(
        "admin:billing_billingrecord_change", args=[record.pk]
    )


def test_missing_record_offers_the_full_admin_route_instead(
    client, acting_reviewer, approved_application
):
    """Signed agreement with no record: nothing exists to reassign, so the Hub
    sends staff to the review page that owns the recreate control rather than
    to a reassignment form for a row that is not there."""
    member = approved_application.approved_member
    agreement = member.agreements.get(is_current=True)
    agreement.state = agreement.State.SIGNED
    agreement.signed_at = timezone.now()
    agreement.save(update_fields=["state", "signed_at"])

    body = _body(client, approved_application, acting_reviewer)

    assert "admin/billing/billingrecord/" not in body
    assert reverse(
        "admin:registrations_registrationapplication_change",
        args=[approved_application.pk],
    ) in body


def test_missing_record_recreate_link_requires_application_change_permission(
    client, reviewer, approved_application
):
    """The recreate remedy is a review action: ``recreate_current_billing`` is
    gated on ``change_registrationapplication``.

    A staff account without it (``reviewer`` is staff only) would be sent to
    the review page and refused there, so the Hub must state the permission
    instead of rendering the link. The billing permission is irrelevant here —
    there is no record to reassign in this state at all.
    """
    member = approved_application.approved_member
    agreement = member.agreements.get(is_current=True)
    agreement.state = agreement.State.SIGNED
    agreement.signed_at = timezone.now()
    agreement.save(update_fields=["state", "signed_at"])

    body = _body(client, approved_application, reviewer)

    assert reverse(
        "admin:registrations_registrationapplication_change",
        args=[approved_application.pk],
    ) not in body
    assert "nav tiesību atjaunot norēķinu ierakstu" in body
    # The remedy's own "confirm below" wording must not survive without the
    # route that provides the control it points at.
    assert "apstipriniet zemāk" not in body
