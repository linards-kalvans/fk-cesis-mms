"""Preview and atomically admit members with staff-attested existing agreements."""

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, connection, transaction
from django.db.models import Value
from django.db.models.functions import Lower, Replace, Trim
from django.utils import timezone
from django.utils.crypto import salted_hmac

from apps.accounts.models import ParentAccount
from apps.billing.controls import require_planning_open
from apps.billing.external_members import (
    create_external_billing,
    external_family_size,
    preview_external_billing,
)
from apps.billing.models import MembershipPlan
from apps.members.import_csv import ImportRow
from apps.members.models import ExternalMembership, Guardian, Member, TrainingGroup

STALE = "Dati ir mainījušies. Pārbaudiet priekšskatījumu vēlreiz."


@dataclass(frozen=True)
class PreviewLine:
    row: ImportRow
    error: str
    existing_guardian: bool
    monthly: Decimal
    discount: Decimal
    group: TrainingGroup | None
    rank: int
    owner_id: int | None


@dataclass(frozen=True)
class Preview:
    lines: list[PreviewLine]
    total: Decimal
    valid: bool
    fingerprint: str


def lock_identity(personal_id: str) -> None:
    """Serialize approval and import even before a child row exists."""
    if personal_id and connection.vendor == "postgresql":
        digits = personal_id.strip().replace("-", "")
        key = int.from_bytes(
            sha256(("member:" + digits).encode()).digest()[:8], signed=True
        )
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [key])


def _name(value):
    return " ".join(value.casefold().split())


def preview_import(rows, *, plan, first_month, group, _lock=False):
    if not settings.LOCAL_BILLING_ENABLED:
        raise PermissionDenied
    require_planning_open()
    codes = Counter(row.member_personal_id.replace("-", "") for row in rows)
    emails = {row.guardian_email for row in rows}
    accounts = (
        ParentAccount.objects.annotate(mail=Lower("email"))
        .filter(mail__in=emails)
        .order_by("pk")
    )
    guardians = Guardian.objects.filter(parent_account__in=accounts).order_by("pk")
    groups = TrainingGroup.objects.filter(is_active=True).order_by("pk")
    plans = MembershipPlan.objects.filter(pk=plan.pk, is_active=True)
    if _lock:
        for email in sorted(emails):
            lock_identity("email:" + email)
        for code in sorted(codes):
            lock_identity(code)
        accounts = accounts.select_for_update()
        guardians = guardians.select_for_update()
        groups = groups.select_for_update()
        plans = plans.select_for_update(no_key=True)
    by_email = {}
    ambiguous = set()
    for account in accounts:
        if account.mail in by_email:
            ambiguous.add(account.mail)
        by_email[account.mail] = account
    by_account = {g.parent_account_id: g for g in guardians}
    by_group = {g.name.casefold(): g for g in groups}
    plan = plans.first()
    if not plan or (group and group.pk not in {g.pk for g in by_group.values()}):
        raise ValueError(STALE)
    if group:
        group = next(g for g in by_group.values() if g.pk == group.pk)
    existing = set(
        Member.objects.annotate(
            code=Replace(Trim("personal_id"), Value("-"), Value(""))
        )
        .filter(code__in=codes)
        .values_list("code", flat=True)
    )
    lines = []
    ranks = {}
    contacts = {}
    state = [
        plan.pk,
        plan.updated_at,
        plan.name,
        plan.season,
        plan.payment_due_day,
        plan.skip_months,
        plan.installment_count,
        plan.annual_amount,
        first_month,
    ]
    for row in rows:
        code = row.member_personal_id.replace("-", "")
        email = row.guardian_email
        owner = by_email.get(email)
        guardian = by_account.get(owner.pk) if owner else None
        selected = (
            by_group.get(row.training_group.casefold()) if row.training_group else group
        )
        contact = (_name(row.guardian_name), row.guardian_phone)
        error = ""
        if code in existing or codes[code] > 1:
            error = "Personas kods atkārtojas vai dalībnieks jau pastāv."
        elif row.training_group and not selected:
            error = "Nezināma vai neaktīva treniņu grupa."
        elif len(row.guardian_phone) > 20:
            error = "Tālruņa numurs ir par garu."
        elif email in ambiguous or (
            owner and (not owner.is_active or owner.email != email)
        ):
            error = "Pārbaudiet vecāka kontu."
        elif (
            contacts.setdefault(email, contact) != contact
            or (
                guardian
                and guardian.display_name
                and _name(guardian.display_name) != contact[0]
            )
            or (
                owner
                and owner.phone
                and row.guardian_phone
                and owner.phone != row.guardian_phone
            )
        ):
            error = "Vienai e-pasta adresei atšķiras vecāka dati."
        try:
            if email not in ranks:
                ranks[email] = (
                    external_family_size(guardian, plan, first_month) if guardian else 0
                )
            rank = ranks[email]
            monthly, discount = preview_external_billing(plan, first_month, rank)
        except ValueError:
            raise ValueError(
                "Pārbaudiet plānu, sezonu un pirmo rēķina mēnesi."
            ) from None
        ranks[email] += 1
        lines.append(
            PreviewLine(
                row,
                error,
                bool(guardian),
                monthly,
                discount,
                selected,
                rank,
                owner and owner.pk,
            )
        )
        state.append(
            (
                row,
                error,
                owner and owner.pk,
                owner and owner.phone,
                guardian and guardian.pk,
                guardian and guardian.display_name,
                selected and selected.pk,
                selected and selected.name,
                rank,
                monthly,
                discount,
            )
        )
    digest = salted_hmac(
        "members.external_import", repr(state), algorithm="sha256"
    ).hexdigest()
    return Preview(
        lines,
        sum((line.monthly for line in lines if not line.error), Decimal(0)),
        bool(lines) and not any(line.error for line in lines),
        digest,
    )


@transaction.atomic
def confirm_import(
    rows,
    *,
    plan,
    first_month,
    group,
    actor,
    fingerprint,
    agreements_confirmed,
    recipients_confirmed,
):
    if not (
        actor.is_active
        and actor.is_staff
        and actor.has_perm("members.import_external_members")
    ):
        raise PermissionDenied
    if not (agreements_confirmed and recipients_confirmed):
        raise ValueError("Apstipriniet līgumus un rēķinu saņēmējus.")
    preview = preview_import(
        rows, plan=plan, first_month=first_month, group=group, _lock=True
    )
    if not preview.valid or preview.fingerprint != fingerprint:
        raise ValueError(STALE)
    confirmed_at = timezone.now()
    admitted = set()
    try:
        for line in preview.lines:
            row = line.row
            first, _, last = row.guardian_name.partition(" ")
            owner, created = ParentAccount.objects.get_or_create(
                email=row.guardian_email, defaults={"phone": row.guardian_phone}
            )
            if (
                row.guardian_email not in admitted
                and (None if created else owner.pk) != line.owner_id
            ):
                raise ValueError(STALE)
            guardian, new_guardian = Guardian.objects.get_or_create(
                parent_account=owner,
                defaults={"first_name": first, "family_name": last},
            )
            if (
                row.guardian_email not in admitted
                and new_guardian == line.existing_guardian
            ):
                raise ValueError(STALE)
            if not new_guardian and not guardian.display_name:
                guardian.first_name, guardian.family_name = first, last
                guardian.save(update_fields=["first_name", "family_name"])
            if not created and not owner.phone and row.guardian_phone:
                owner.phone = row.guardian_phone
                owner.save(update_fields=["phone", "updated_at"])
            admitted.add(row.guardian_email)
            member = Member.objects.create(
                full_name=row.member_name,
                personal_id=row.member_personal_id,
                guardian=guardian,
                training_group=line.group,
            )
            ExternalMembership.objects.create(
                member=member,
                guardian=guardian,
                confirmed_by=actor,
                confirmed_account=owner,
                confirmed_email=row.guardian_email,
                confirmed_at=confirmed_at,
                family_rank=line.rank,
            )
            record = create_external_billing(member, plan, first_month)
            if record.sibling_discount_percent_applied != line.discount:
                raise ValueError(STALE)
    except IntegrityError:
        raise ValueError(STALE) from None
    return len(preview.lines)
