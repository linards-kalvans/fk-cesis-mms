"""Shared fixtures for P11 family admin hub tests.

Reuse upload fixtures from registrations. Pytest resolves draft_application
and submit_payload locally so the Hub retains its own names and date types.

Hub tests inspect member_birth_date in memory. Keep the date object here
and the ISO string in registrations. The shared submitted_application
fixture calls create_or_update_draft directly, bypassing form cleaning.
"""

from __future__ import annotations

import datetime
from decimal import Decimal

import pytest

from tests.registrations.conftest import (  # noqa: F401
    draft_with_documents,
    guardian_identity_file,
    member_identity_file,
    member_portrait_file,
    submitted_application as submitted_application,
)


@pytest.fixture
def kit_sizes(db):
    from apps.members.models import KitSizeOption

    shirt, _ = KitSizeOption.objects.get_or_create(
        kind=KitSizeOption.Kind.SHIRT,
        label="S",
        defaults={"is_active": True},
    )
    shorts, _ = KitSizeOption.objects.get_or_create(
        kind=KitSizeOption.Kind.SHORTS,
        label="S",
        defaults={"is_active": True},
    )
    return shirt.pk, shorts.pk


@pytest.fixture
def submit_payload(kit_sizes, parent_account):
    shirt_pk, _shorts_pk = kit_sizes
    return {
        "guardian_first_name": "Hub Test",
        "guardian_family_name": "Guardian",
        "guardian_personal_id": "010101-12345",
        "guardian_email": parent_account.email,
        "guardian_phone": "+37120000000",
        "guardian_declared_address": "Riga, Brivibas 1",
        "member_full_name": "Hub Test Child",
        "member_personal_id": "010125-67890",
        # A real date, not an ISO string: create_or_update_draft assigns this
        # straight to the model's DateField with no form-cleaning step (that
        # only happens when the real view calls it with form.cleaned_data),
        # so a str here would leave `member_birth_date` a str in-memory too.
        "member_birth_date": datetime.date(2025, 1, 1),
        "member_same_address_as_guardian": True,
        "member_kit_size_shirt": shirt_pk,
        "preferred_agreement_signing": "paper",
    }


@pytest.fixture
def draft_application(parent_account):
    from apps.registrations.services import create_or_update_draft

    return create_or_update_draft(
        data={
            "guardian_email": parent_account.email,
            "member_full_name": "Melnraksta Bērns",
        },
        files={},
        verified_account=parent_account,
    )


# Hub-specific fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def reviewer(db):
    from django.contrib.auth.models import User

    return User.objects.create_user(username="hub_reviewer", is_staff=True)


@pytest.fixture
def acting_reviewer(db):
    """A reviewer who can actually POST the review actions.

    The plain ``reviewer`` above is ``is_staff`` only, which is all the Hub's
    own views require — but every endpoint they drive additionally requires
    ``has_change_permission``, so that account sees the whole pipeline and
    gets 403 on every action. Tests that exercise a real transition need this
    one; tests that only assert rendering do not."""
    from django.contrib.auth.models import User

    return User.objects.create_superuser(
        username="hub_acting_reviewer", email=""
    )


@pytest.fixture
def default_plan(db):
    from apps.billing.models import MembershipPlan

    return MembershipPlan.objects.create(
        name="Hub Default Plan",
        season="2026/2027",
        annual_amount=Decimal("300.00"),
        is_active=True,
        is_default=True,
    )


@pytest.fixture
def active_plan(db):
    from apps.billing.models import MembershipPlan

    return MembershipPlan.objects.create(
        name="Hub Active Plan",
        season="2026/2027",
        annual_amount=Decimal("300.00"),
        is_active=True,
    )


@pytest.fixture
def approved_application(submitted_application, reviewer, default_plan):
    """A submitted application that has been approved (creates Member + Agreement).

    The agreement is given an explicit deterministic billing intent. Automatic
    P9/P15 preselection depends on today's date relative to the plan cutoff and
    skip months; once the cutoff rolls into the next season year the guard
    deliberately leaves both fields empty, so every Hub consumer would see an
    unconfigured agreement.
    """
    from apps.agreements.services import get_current_agreement
    from apps.registrations.services import approve_application
    from tests.support import assign_agreement_billing_intent

    application = approve_application(submitted_application, reviewer)
    agreement = get_current_agreement(application.approved_member)
    assign_agreement_billing_intent(agreement, default_plan)
    return application


@pytest.fixture
def billing_record_factory(db, active_plan):
    """Factory to create BillingRecord with optional overrides."""
    from apps.billing.models import BillingRecord

    def _make(member, **overrides):
        defaults = dict(
            plan=active_plan,
            season=active_plan.season,
            base_amount=active_plan.annual_amount,
            final_amount=active_plan.annual_amount,
            payment_mode=BillingRecord.PaymentMode.UPFRONT,
            status=BillingRecord.Status.CONFIRMED,
        )
        defaults.update(overrides)
        return BillingRecord.objects.create(member=member, **defaults)

    return _make
