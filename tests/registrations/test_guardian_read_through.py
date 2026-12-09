"""Slice B1 — guardian-read accessors prefer the canonical Guardian / ParentAccount.

After P13 cleanup: guardian_name uses guardian.display_name (not full_name).
No full_name field exists on Guardian.
"""

from __future__ import annotations

import pytest

from apps.accounts.models import ParentAccount
from apps.members.models import Guardian
from apps.registrations.models import RegistrationApplication

pytestmark = pytest.mark.django_db


def test_accessors_prefer_guardian_when_profile_populated():
    account = ParentAccount.objects.create(
        email="acct@example.com", phone="+37120000000"
    )
    guardian = Guardian.objects.create(
        parent_account=account,
        first_name="Guardian",
        family_name="Row",
        personal_id="010101-22222",
        address="Guardian Address 1",
    )
    app = RegistrationApplication.objects.create(
        parent_account=account,
        guardian=guardian,
    )
    assert app.guardian_name == "Guardian Row"
    assert app.guardian_pid == "010101-22222"
    assert app.guardian_contact_phone == "+37120000000"
    assert app.guardian_address == "Guardian Address 1"
    assert app.guardian_contact_email == "acct@example.com"


def test_email_accessor_prefers_parent_account_over_column():
    account = ParentAccount.objects.create(email="verified@example.com")
    app = RegistrationApplication.objects.create(parent_account=account)
    assert app.guardian_contact_email == "verified@example.com"


def test_linked_guardian_is_source_even_when_field_empty():
    """A linked Guardian is the source of truth: an empty Guardian field must NOT
    fall back to a stale column."""
    account = ParentAccount.objects.create(email="empty@example.com")
    guardian = Guardian.objects.create(
        parent_account=account,
        first_name="Has",
        family_name="Name",
        personal_id="",
        address="",
    )
    app = RegistrationApplication.objects.create(
        parent_account=account,
        guardian=guardian,
    )
    assert app.guardian_name == "Has Name"
    assert app.guardian_pid == ""
    assert app.guardian_contact_phone == ""
    assert app.guardian_address == ""


def test_draft_save_populates_the_guardian_profile():
    from apps.registrations.services import create_or_update_draft

    account = ParentAccount.objects.create(email="draft@example.com")
    app = create_or_update_draft(
        data={
            "guardian_email": account.email,
            "guardian_first_name": "Anna",
            "guardian_family_name": "Bērziņa",
            "guardian_personal_id": "010101-12345",
            "guardian_phone": "+37120000001",
            "guardian_declared_address": "Rīga, Brīvības 1",
        },
        files={},
        verified_account=account,
    )
    guardian = Guardian.objects.get(parent_account=account)
    assert guardian.first_name == "Anna"
    assert guardian.family_name == "Bērziņa"
    assert guardian.display_name == "Anna Bērziņa"
    assert guardian.personal_id == "010101-12345"
    assert guardian.address == "Rīga, Brīvības 1"
    assert guardian.parent_account.phone == "+37120000001"
    assert guardian.phone == "+37120000001"


def test_editing_guardian_on_second_app_propagates_to_first():
    """Propagation: two apps share one Guardian; editing guardian data on the
    second is visible through the first app's accessors."""
    from apps.registrations.services import create_or_update_draft

    account = ParentAccount.objects.create(email="prop@example.com")
    app1 = create_or_update_draft(
        data={
            "guardian_email": account.email,
            "guardian_first_name": "Old",
            "guardian_family_name": "Name",
            "guardian_phone": "+37120000000",
            "guardian_declared_address": "Addr 1",
            "guardian_personal_id": "010101-11111",
        },
        files={},
        verified_account=account,
    )
    create_or_update_draft(
        data={
            "guardian_email": account.email,
            "guardian_first_name": "New",
            "guardian_family_name": "Name",
            "guardian_phone": "+37120000000",
            "guardian_declared_address": "Addr 1",
            "guardian_personal_id": "010101-11111",
        },
        files={},
        verified_account=account,
    )
    app1.refresh_from_db()
    assert app1.guardian_name == "New Name"


def test_admin_change_page_renders_guardian_via_read_through(
    client, django_user_model
):
    from django.urls import reverse

    from apps.registrations.services import create_or_update_draft

    account = ParentAccount.objects.create(email="render@example.com")
    app = create_or_update_draft(
        data={
            "guardian_email": account.email,
            "guardian_first_name": "Render",
            "guardian_family_name": "Name",
            "guardian_personal_id": "010101-12345",
            "guardian_phone": "+37120000000",
            "guardian_declared_address": "Render Addr",
        },
        files={},
        verified_account=account,
    )
    # Simulate a later shared-Guardian edit
    guardian = Guardian.objects.get(parent_account=account)
    guardian.first_name = "Edited"
    guardian.family_name = "Shared"
    guardian.save(update_fields=["first_name", "family_name"])

    staff = django_user_model.objects.create_user(
        username="staff-rt",
        password="pw",
        is_staff=True,
        is_superuser=True,
    )
    client.force_login(staff)
    resp = client.get(
        reverse(
            "admin:registrations_registrationapplication_change",
            args=[app.id],
        )
    )
    assert resp.status_code == 200
    body = resp.content.decode()
    assert "Edited Shared" in body
    assert "Render Name" not in body


def test_prefill_uses_guardian_profile_for_returning_parent():
    from apps.registrations.services import (
        create_or_update_draft,
        get_application_prefill,
    )

    account = ParentAccount.objects.create(email="prefill@example.com")
    create_or_update_draft(
        data={
            "guardian_email": account.email,
            "guardian_first_name": "Prefill",
            "guardian_family_name": "Guardian",
            "guardian_personal_id": "010101-12345",
            "guardian_phone": "+37120000000",
            "guardian_declared_address": "Prefill Addr",
        },
        files={},
        verified_account=account,
    )
    # Edit the shared Guardian directly; prefill must reflect it.
    guardian = Guardian.objects.get(parent_account=account)
    guardian.first_name = "Updated"
    guardian.family_name = "Guardian"
    guardian.save(update_fields=["first_name", "family_name"])

    prefill = get_application_prefill(account)
    assert prefill["guardian_first_name"] == "Updated"
    assert prefill["guardian_family_name"] == "Guardian"
    assert "guardian_full_name" not in prefill


def test_prefill_preserves_complete_profile_without_prior_application():
    """GET /applications/new/ prefills guardian values even when the parent has
    no application yet — the canonical Guardian row is the source of truth."""
    from apps.registrations.services import get_application_prefill

    account = ParentAccount.objects.create(
        email="noapp@example.com", phone="+37120000001"
    )
    Guardian.objects.create(
        parent_account=account,
        first_name="Bez",
        family_name="Pieteikuma",
        personal_id="010101-33333",
        address="Adrese 3",
    )

    prefill = get_application_prefill(account)

    assert prefill["guardian_first_name"] == "Bez"
    assert prefill["guardian_family_name"] == "Pieteikuma"
    assert prefill["guardian_personal_id"] == "010101-33333"
    assert prefill["guardian_declared_address"] == "Adrese 3"
    assert prefill["guardian_phone"] == "+37120000001"
    assert prefill["guardian_email"] == "noapp@example.com"


def test_prefill_preserves_profile_when_latest_application_has_no_guardian():
    """Legacy applications may carry no guardian FK; the account's Guardian must
    still supply prefill values instead of blanking them."""
    from apps.registrations.services import get_application_prefill

    account = ParentAccount.objects.create(
        email="legacy-app@example.com", phone="+37120000002"
    )
    Guardian.objects.create(
        parent_account=account,
        first_name="Mantots",
        family_name="Profils",
        personal_id="010101-44444",
        address="Adrese 4",
    )
    RegistrationApplication.objects.create(
        parent_account=account, guardian=None, claimed_email=account.email
    )

    prefill = get_application_prefill(account)

    assert prefill["guardian_first_name"] == "Mantots"
    assert prefill["guardian_family_name"] == "Profils"
    assert prefill["guardian_personal_id"] == "010101-44444"
    assert prefill["guardian_declared_address"] == "Adrese 4"


def test_prefill_ignores_newer_unlinked_draft_for_guardian_values():
    """A newer unlinked draft (no guardian FK) must not blank the guardian
    prefill for an account that already has a populated Guardian."""
    from apps.registrations.services import get_application_prefill

    account = ParentAccount.objects.create(
        email="unlinked@example.com", phone="+37120000003"
    )
    guardian = Guardian.objects.create(
        parent_account=account,
        first_name="Sais",
        family_name="Profils",
        personal_id="010101-55555",
        address="Adrese 5",
    )
    RegistrationApplication.objects.create(
        parent_account=account, guardian=guardian, claimed_email=account.email
    )
    # Newer draft, not yet linked to the verified account (pre-verification row).
    RegistrationApplication.objects.create(
        parent_account=None, guardian=None, claimed_email=account.email
    )

    prefill = get_application_prefill(account)

    assert prefill["guardian_first_name"] == "Sais"
    assert prefill["guardian_family_name"] == "Profils"
    assert prefill["guardian_personal_id"] == "010101-55555"
    assert prefill["guardian_declared_address"] == "Adrese 5"


def test_make_guardian_helper_links_a_populated_guardian(make_guardian):
    account = ParentAccount.objects.create(email="helper@example.com")
    guardian = make_guardian(
        account,
        full_name="Helper Name",
        personal_id="010101-12345",
        phone="+37120000000",
        address="Helper Addr",
    )
    assert guardian.parent_account_id == account.id
    assert guardian.display_name == "Helper Name"
    assert guardian.email == "helper@example.com"
    app = RegistrationApplication.objects.create(
        parent_account=account, guardian=guardian
    )
    assert app.guardian_name == "Helper Name"


def test_draft_save_writes_guardian_not_columns(make_guardian):
    """create_or_update_draft populates the Guardian from form data."""
    from apps.registrations.services import create_or_update_draft

    account = ParentAccount.objects.create(email="nocol@example.com")
    app = create_or_update_draft(
        data={
            "guardian_email": account.email,
            "guardian_first_name": "Form",
            "guardian_family_name": "Name",
            "guardian_personal_id": "010101-12345",
            "guardian_phone": "+37120000000",
            "guardian_declared_address": "Form Addr",
        },
        files={},
        verified_account=account,
    )
    guardian = app.guardian
    assert guardian.first_name == "Form"
    assert guardian.family_name == "Name"
    assert guardian.display_name == "Form Name"
    assert guardian.personal_id == "010101-12345"
    assert guardian.address == "Form Addr"
    assert guardian.parent_account.phone == "+37120000000"
    assert guardian.phone == "+37120000000"


def test_str_uses_account_email_not_column():
    account = ParentAccount.objects.create(email="str@example.com")
    app = RegistrationApplication.objects.create(
        parent_account=account, member_full_name="Kid"
    )
    assert str(app) == "str@example.com — Kid"


def test_accessors_return_empty_when_unlinked():
    app = RegistrationApplication.objects.create(
        claimed_email="anon@example.com"
    )
    assert app.guardian_name == ""
    assert app.guardian_contact_email == ""


def test_update_existing_draft_repopulates_guardian_profile():
    """create_or_update_draft on an existing draft updates the linked Guardian
    from the new form data."""
    from apps.registrations.services import create_or_update_draft

    account = ParentAccount.objects.create(email="update@example.com")
    app = create_or_update_draft(
        data={
            "guardian_email": account.email,
            "guardian_first_name": "First",
            "guardian_family_name": "Name",
            "guardian_personal_id": "010101-12345",
            "guardian_phone": "+37120000000",
            "guardian_declared_address": "A",
        },
        files={},
        verified_account=account,
    )
    create_or_update_draft(
        data={
            "guardian_email": account.email,
            "guardian_first_name": "Second",
            "guardian_family_name": "Name",
            "guardian_personal_id": "010101-12345",
            "guardian_phone": "+37120000000",
            "guardian_declared_address": "A",
        },
        files={},
        application=app,
        verified_account=account,
    )
    app.refresh_from_db()
    assert app.guardian_name == "Second Name"
