"""Existing-member approval and parent onboarding regressions."""

from django.urls import reverse
from django.utils import timezone
import pytest

from apps.accounts.models import EmailVerificationCode
from apps.accounts.session import PARENT_ACCOUNT_SESSION_KEY
from apps.agreements.services import get_current_agreement
from apps.members.models import Guardian, Member, TrainingGroup
from apps.registrations.models import RegistrationApplication
from apps.registrations.services import approve_application

pytestmark = pytest.mark.django_db


@pytest.fixture
def imported_child(settings, parent_account, django_user_model):
    from apps.members.models import ExternalMembership

    settings.LOCAL_BILLING_ENABLED = True
    staff = django_user_model.objects.create_superuser("importer", password="test")
    guardian, _ = Guardian.objects.get_or_create(parent_account=parent_account)
    child = Member.objects.create(
        guardian=guardian,
        full_name="Testa Spēlētājs",
        personal_id="101010-01234",
        training_group=TrainingGroup.objects.create(name="U11"),
    )
    ExternalMembership.objects.create(
        member=child,
        guardian=guardian,
        confirmed_by=staff,
        confirmed_email=parent_account.email,
    )
    EmailVerificationCode.objects.create(
        email=parent_account.email,
        used_at=timezone.now(),
        expires_at=timezone.now(),
    )
    return child, staff


def test_imported_member_requires_staff_confirmation_then_reuses_record(
    imported_child, parent_account,
):
    child, staff = imported_child
    application = RegistrationApplication.objects.create(
        parent_account=parent_account,
        guardian=child.guardian,
        status=RegistrationApplication.Status.SUBMITTED,
        member_full_name=child.full_name,
        member_personal_id="10101001234",
    )

    with pytest.raises(ValueError):
        approve_application(application, staff)
    application.refresh_from_db()
    assert application.approved_member_id is None
    assert Member.objects.count() == 1

    approved = approve_application(application, staff, existing_member_id=child.pk)
    assert approved.approved_member_id == child.pk
    assert get_current_agreement(child) is not None
    child.refresh_from_db()
    assert child.training_group_id is not None
    assert child.external_membership.replaced_at is None
    approved_again = approve_application(application, staff, existing_member_id=child.pk)
    assert approved_again.approved_member_id == child.pk
    assert Member.objects.count() == 1


def test_other_guardian_cannot_claim_imported_child(imported_child, other_parent_account):
    child, staff = imported_child
    unrelated = Guardian.objects.create(parent_account=other_parent_account)
    application = RegistrationApplication.objects.create(
        parent_account=other_parent_account,
        guardian=unrelated,
        status=RegistrationApplication.Status.SUBMITTED,
        member_personal_id=child.personal_id,
    )
    with pytest.raises(ValueError):
        approve_application(application, staff, existing_member_id=child.pk)
    assert Member.objects.count() == 1
    assert get_current_agreement(child) is None


def _login_test_client(client, account):
    session = client.session
    session[PARENT_ACCOUNT_SESSION_KEY] = account.pk
    session.save()


def test_portal_can_start_or_resume_imported_child_draft(
    imported_child, client, parent_account, other_parent_account,
):
    child, _ = imported_child
    portal = reverse("registrations:parent-portal")
    action = {"action": "complete_imported_member", "member": child.pk}

    _login_test_client(client, other_parent_account)
    assert child.full_name not in client.get(portal).content.decode()
    assert client.post(portal, action).status_code == 404

    _login_test_client(client, parent_account)
    assert child.full_name in client.get(portal).content.decode()
    first = client.post(portal, action)
    second = client.post(portal, action)
    assert first.status_code == second.status_code == 302
    assert first.url == second.url
    app = RegistrationApplication.objects.get()
    assert app.imported_member_id == child.pk
    assert app.member_full_name == child.full_name
    assert app.member_personal_id == child.personal_id


def test_imported_member_portal_card_requires_email_proof(
    imported_child, client, parent_account,
):
    child, _ = imported_child
    EmailVerificationCode.objects.filter(email=parent_account.email).delete()
    _login_test_client(client, parent_account)
    portal = reverse("registrations:parent-portal")

    assert child.full_name not in client.get(portal).content.decode()
    assert client.post(
        portal, {"action": "complete_imported_member", "member": child.pk}
    ).status_code == 404
    assert RegistrationApplication.objects.count() == 0


def test_hub_staff_explicitly_links_imported_child(
    imported_child, client, parent_account,
):
    child, staff = imported_child
    client.force_login(staff)
    application = RegistrationApplication.objects.create(
        parent_account=parent_account,
        guardian=child.guardian,
        status=RegistrationApplication.Status.SUBMITTED,
        member_full_name=child.full_name,
        member_personal_id=child.personal_id,
    )
    cockpit = reverse("admin_hub:cockpit", args=[application.pk])
    approve_url = reverse(
        "admin:registrations_registrationapplication_approve", args=[application.pk]
    )
    assert 'name="existing_member"' in client.get(cockpit).content.decode()
    assert 'name="existing_member"' in client.get(approve_url).content.decode()
    assert client.post(approve_url, {"existing_member": child.pk + 1}).status_code == 302
    application.refresh_from_db()
    assert application.approved_member_id is None

    assert client.post(approve_url, {"existing_member": child.pk}).status_code == 302
    application.refresh_from_db()
    assert application.approved_member_id == child.pk
    assert Member.objects.count() == 1


def test_family_hub_routes_imported_approval_to_shared_confirmation(
    imported_child, client, parent_account,
):
    child, staff = imported_child
    application = RegistrationApplication.objects.create(
        parent_account=parent_account,
        guardian=child.guardian,
        status=RegistrationApplication.Status.SUBMITTED,
        member_personal_id=child.personal_id,
    )
    client.force_login(staff)
    hub_url = reverse("admin:members_guardian_family_hub", args=[child.guardian_id])
    approve_url = reverse(
        "admin:registrations_registrationapplication_approve", args=[application.pk]
    )
    action_url = reverse(
        "admin:members_guardian_family_hub_action", args=[child.guardian_id]
    )
    assert approve_url in client.get(hub_url).content.decode()
    assert client.post(action_url, {
        "action": "approve_application",
        "application_id": application.pk,
        "existing_member": child.pk,
    }).status_code == 302
    application.refresh_from_db()
    assert application.approved_member_id is None


def test_portal_binds_reused_public_draft_and_refuses_ambiguous_open_drafts(
    imported_child, client, parent_account,
):
    child, _ = imported_child
    existing = RegistrationApplication.objects.create(
        parent_account=parent_account,
        guardian=child.guardian,
        member_personal_id=child.personal_id,
    )
    other = RegistrationApplication.objects.create(
        parent_account=parent_account,
        guardian=child.guardian,
        member_personal_id=child.personal_id.replace("-", ""),
    )
    _login_test_client(client, parent_account)
    portal = reverse("registrations:parent-portal")
    action = {"action": "complete_imported_member", "member": child.pk}
    assert client.post(portal, action).status_code == 404
    existing.refresh_from_db()
    assert existing.imported_member_id is None

    other.delete()
    response = client.post(portal, action)
    assert response.status_code == 302
    assert response.url == reverse(
        "registrations:application-workspace", args=[existing.pk]
    )
    existing.refresh_from_db()
    assert existing.imported_member_id == child.pk


def test_same_guardian_can_verify_updated_mailbox_and_complete_registration(
    imported_child, parent_account,
):
    from apps.registrations.imported_members import portal_imported_members

    child, staff = imported_child
    parent_account.email = "updated@example.invalid"
    parent_account.save(update_fields=["email"])
    assert not portal_imported_members(parent_account).exists()
    EmailVerificationCode.objects.create(
        email=parent_account.email, used_at=timezone.now(), expires_at=timezone.now(),
    )
    assert portal_imported_members(parent_account).get() == child
    application = RegistrationApplication.objects.create(
        parent_account=parent_account, guardian=child.guardian,
        member_personal_id=child.personal_id, member_full_name=child.full_name,
        status=RegistrationApplication.Status.SUBMITTED,
    )
    approved = approve_application(application, staff, existing_member_id=child.pk)
    assert approved.approved_member_id == child.pk
