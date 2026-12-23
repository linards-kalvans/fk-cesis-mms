"""Existing-member matching for staff and verified parent onboarding."""

from typing import TypeVar

from django.conf import settings
from django.db import transaction
from django.db.models import Model, Q, QuerySet, Value
from django.db.models.functions import Replace, Trim

from apps.accounts.models import ParentAccount
from apps.documents.models import Document
from apps.members.models import Member
from apps.registrations.models import RegistrationApplication

OPEN_STATUSES = (
    RegistrationApplication.Status.DRAFT,
    RegistrationApplication.Status.FIX_REQUESTED,
    RegistrationApplication.Status.SUBMITTED,
)
ModelT = TypeVar("ModelT", bound=Model)


class ImportedMemberMatchError(ValueError):
    """A match needs staff resolution before an application can be approved."""


def normalized_id(value: str) -> str:
    return value.strip().replace("-", "")


def _with_normalized_id(queryset: QuerySet[ModelT], field: str) -> QuerySet[ModelT]:
    return queryset.alias(match_personal_id=Replace(Trim(field), Value("-"), Value("")))


def _verified_current_address(account: ParentAccount) -> bool:
    # Admin discovery runs in the static builder without native PDF libraries.
    from apps.billing.native_delivery import recipient_verified

    return recipient_verified(account, account.email)


def imported_member_candidate(application: RegistrationApplication) -> Member | None:
    """Return one eligible staff match, or raise without exposing another family."""
    pid = normalized_id(application.member_personal_id)
    matches: list[Member] = (
        list(
            _with_normalized_id(
                Member.objects.select_related("external_membership", "guardian__parent_account"),
                "personal_id",
            ).filter(match_personal_id=pid)
        )
        if pid
        else []
    )
    candidates = [m for m in matches if hasattr(m, "external_membership")]
    if not candidates:
        if application.imported_member_id:
            raise ImportedMemberMatchError("bound member personal code does not match")
        return None
    if len(matches) != 1:
        raise ImportedMemberMatchError("ambiguous personal code")
    member = candidates[0]
    external = member.external_membership
    account = member.guardian.parent_account
    if (
        not settings.LOCAL_BILLING_ENABLED
        or external.replaced_at is not None
        or member.status != Member.Status.ACTIVE
        or external.guardian_id != member.guardian_id
        or external.confirmed_account_id != account.pk
        or application.parent_account_id != account.pk
        or (application.guardian_id and application.guardian_id != member.guardian_id)
        or not account.is_active
        or not _verified_current_address(account)
        or (application.imported_member_id and application.imported_member_id != member.pk)
        or RegistrationApplication.objects.filter(approved_member=member).exists()
        or RegistrationApplication.objects.filter(
            imported_member=member, status__in=OPEN_STATUSES
        ).exclude(pk=application.pk).exists()
    ):
        raise ImportedMemberMatchError("existing member relationship requires review")
    return member


def portal_imported_members(account: ParentAccount) -> QuerySet[Member]:
    members = Member.objects.filter(
        guardian__parent_account=account,
        external_membership__guardian__parent_account=account,
        external_membership__confirmed_account=account,
        external_membership__replaced_at__isnull=True,
        status=Member.Status.ACTIVE,
        source_application__isnull=True,
    )
    if not (
        settings.LOCAL_BILLING_ENABLED
        and account.is_active
        and _verified_current_address(account)
    ):
        return members.none()
    return members


@transaction.atomic
def start_imported_member_application(
    account: ParentAccount,
    member_id: int,
    reusable_guardian_document: Document | None = None,
) -> RegistrationApplication:
    from apps.members.external_import import lock_identity
    from apps.registrations.services import create_or_update_draft, get_application_prefill

    member = portal_imported_members(account).get(pk=member_id)
    personal_id = normalized_id(member.personal_id)
    lock_identity(personal_id)
    member = portal_imported_members(account).get(pk=member_id)
    if normalized_id(member.personal_id) != personal_id:
        raise ImportedMemberMatchError("member personal code changed while starting")
    applications: list[RegistrationApplication] = list(
        _with_normalized_id(
            account.applications.select_for_update().filter(status__in=OPEN_STATUSES),
            "member_personal_id",
        )
        .filter(Q(match_personal_id=personal_id) | Q(imported_member=member))
        .order_by("pk")[:2]
    )
    if len(applications) > 1:
        raise ImportedMemberMatchError("multiple open applications for the imported member")
    if applications:
        existing = applications[0]
        if existing.imported_member_id not in (None, member.pk):
            raise ImportedMemberMatchError("application already linked to another member")
        if existing.imported_member_id is None:
            existing.imported_member = member
            existing.save(update_fields=["imported_member"])
        return existing

    prefill = get_application_prefill(account)
    prefill.update(
        member_full_name=member.full_name,
        member_personal_id=member.personal_id,
        member_birth_date=member.birth_date,
    )
    application = create_or_update_draft(
        data=prefill,
        files={},
        verified_account=account,
        reusable_guardian_document=reusable_guardian_document,
        update_guardian=False,
    )
    application.imported_member = member
    application.save(update_fields=["imported_member"])
    return application
