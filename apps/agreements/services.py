"""Service functions for the agreements domain."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import cast

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import send_mail
from django.core.files.uploadedfile import UploadedFile
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from apps.agreements.models import Agreement, AgreementLifecycleEvent
from apps.core.audit import record_audit_event
from apps.core.models import AuditEvent
from apps.integrations import agreement_platform
from apps.members.models import Member


def get_current_agreement(member: Member) -> Agreement | None:
    """Return the member's current (non-archived) agreement, or None."""
    return cast(
        "Agreement | None",
        member.agreements.select_related("member__guardian__parent_account")
        .filter(is_current=True)
        .first(),
    )


_MAX_NUMBER_ATTEMPTS = 5

_ALLOWED_DOCUMENT_BACKENDS = frozenset(
    {Agreement.DocumentBackend.DOCUSEAL, Agreement.DocumentBackend.LOCAL}
)


def _selected_document_backend() -> str:
    """Return the configured backend for newly created rows, or fail closed.

    Called only on creation paths. An unsupported value must never fall back to
    a default and must never touch an existing row, so it raises
    ``ImproperlyConfigured`` before any write.
    """
    mode = getattr(settings, "AGREEMENT_DOCUMENT_MODE", None)
    if mode not in _ALLOWED_DOCUMENT_BACKENDS:
        raise ImproperlyConfigured("invalid AGREEMENT_DOCUMENT_MODE")
    return cast(str, mode)


def _is_local_agreement(agreement: Agreement) -> bool:
    backend: str = agreement.document_backend
    return backend == str(Agreement.DocumentBackend.LOCAL)


def _require_ready_local_pdf(agreement: Agreement) -> None:
    """Fail closed unless the local agreement has verified ready bytes.

    Missing row, pending/failed render, missing file, size/hash mismatch and
    non-PDF bytes all raise ``ValueError`` before any lifecycle mutation. The
    reader never renders or falls back to a provider.
    """
    from apps.agreements.document_generation import read_agreement_document_bytes

    read_agreement_document_bytes(agreement)


def _require_frozen_path_matches(agreement: Agreement) -> None:
    """Reject a local transition when the frozen render path has diverged."""
    from apps.agreements.models import GeneratedAgreementDocument

    frozen_path = (
        GeneratedAgreementDocument.objects.filter(agreement_id=agreement.pk)
        .values_list("signing_path", flat=True)
        .first()
    )
    if frozen_path is not None and frozen_path != agreement.signing_path:
        raise ValueError("signing path mismatch")


def _docuseal_creation_enabled() -> bool:
    enabled: object = getattr(
        settings, "AGREEMENT_DOCUSEAL_CREATE_ENABLED", True
    )
    return enabled is not False


def _legacy_new_session_blocked(agreement: Agreement) -> bool:
    """True when the cutoff must stop a legacy row from opening a session.

    Only DocuSeal rows that have not already issued a submission are blocked,
    so issued sessions keep syncing and completing.
    """
    return (
        agreement.document_backend == Agreement.DocumentBackend.DOCUSEAL
        and not _docuseal_creation_enabled()
        and not agreement.external_id
    )


def _signing_path_is_frozen(agreement: Agreement) -> bool:
    """A frozen local render input locks the signing path.

    The row exists from the explicit ``Sagatavot PDF`` request onward, so any
    pending/ready/failed document freezes the path until void/replacement.
    Callers that intend to write must hold the agreement row lock so this
    check cannot race the generation freeze.
    """
    from apps.agreements.models import GeneratedAgreementDocument

    document_exists: bool = GeneratedAgreementDocument.objects.filter(
        agreement_id=agreement.pk
    ).exists()
    return document_exists


def is_signing_path_frozen(agreement: Agreement) -> bool:
    """Public, read-only check for admin form validation."""
    return _signing_path_is_frozen(agreement)


def _lock_agreement(agreement: Agreement, *, no_key: bool = False) -> Agreement:
    """Lock only the agreement row (never joined rows) for a path write."""
    return cast(
        Agreement,
        Agreement.objects.select_for_update(of=("self",), no_key=no_key).get(pk=agreement.pk),
    )


def _agreement_number_prefix() -> str:
    prefix = str(getattr(settings, "AGREEMENT_NUMBER_PREFIX", "FKC") or "FKC").strip()
    return prefix or "FKC"


def _local_year_bounds(year: int) -> tuple[datetime, datetime]:
    tz = timezone.get_current_timezone()
    start = timezone.make_aware(datetime(year, 1, 1), tz)
    end = timezone.make_aware(datetime(year + 1, 1, 1), tz)
    return start, end


def _next_agreement_sequence_for_year(year: int) -> int:
    """Return the next free sequence number for ``year`` (1-based).

    Scans all non-null ``agreement_number`` values whose ``generated_at``
    falls in the local-year window and returns ``max(sequence) + 1``. Numbers
    that do not end in a parseable integer are ignored (backfilled / legacy
    rows are never allowed to poison the next-sequence calculation)."""
    start, end = _local_year_bounds(year)
    numbers = Agreement.objects.filter(
        generated_at__gte=start,
        generated_at__lt=end,
        agreement_number__isnull=False,
    ).values_list("agreement_number", flat=True)
    max_sequence = 0
    for number in numbers:
        try:
            sequence = int(str(number).rsplit("-", 1)[1])
        except (IndexError, ValueError):
            continue
        max_sequence = max(max_sequence, sequence)
    return max_sequence + 1


def _assign_agreement_number(agreement: Agreement) -> Agreement:
    """Allocate and persist a unique ``agreement_number`` for ``agreement``.

    The save runs inside a nested ``transaction.atomic()`` so a uniqueness
    collision (parallel worker stole the number) only rolls back the nested
    save, not the caller's transaction. Up to ``_MAX_NUMBER_ATTEMPTS``
    retries on ``IntegrityError``; if every attempt collides, surface a final
    ``IntegrityError`` (the underlying constraint, not a wrapped exception)."""
    if agreement.agreement_number:
        return agreement
    year = timezone.localtime(agreement.generated_at).year
    prefix = _agreement_number_prefix()
    for _attempt in range(_MAX_NUMBER_ATTEMPTS):
        sequence = _next_agreement_sequence_for_year(year)
        agreement.agreement_number = f"{prefix}-{year}-{sequence:03d}"
        try:
            with transaction.atomic():
                agreement.save(update_fields=["agreement_number"])
        except IntegrityError:
            agreement.agreement_number = None
            continue
        return agreement
    raise IntegrityError("could not allocate unique agreement number")


def create_agreement_for_member(
    member: Member,
    signing_path: str,
) -> Agreement:
    """Return the current agreement when it exists and is not void; otherwise
    archive any void current and create a fresh row. Idempotent on the
    happy path.

    P9: a fresh agreement preselects the default active ``MembershipPlan`` and
    the corresponding first billing month (cutoff-day derived). Staff can
    override either field via the admin ``set_billing_setup`` action before
    signing. ``mark_agreement_signed`` raises if ``billing_plan`` is missing.

    P15: the default plan + month is preselected only when the cutoff-derived
    month, after plan skip-month normalization, lands in the plan's season
    start year. If it normalizes into a different year, both fields stay
    empty so staff must explicitly pick a next-year plan.

    The fresh-create path runs inside ``transaction.atomic()`` and snapshots
    ``timezone.now()`` exactly once, so the year used for the agreement
    number allocation matches the row's ``generated_at`` (a single
    ``now()`` round-trip; monkeypatched in tests via
    ``apps.agreements.services.timezone.now``)."""
    current = get_current_agreement(member)
    if current is not None and current.state != Agreement.State.VOID:
        return current

    # Resolved only on the creation path: the configuration selects future
    # rows and must never be consulted (or fail) on an idempotent return.
    document_backend = _selected_document_backend()

    # Lazy import to avoid an apps.billing → apps.agreements → apps.billing
    # cycle at import time.
    from apps.billing.services import (
        _plan_season_start_year,
        derive_first_billing_month,
        get_default_billing_plan,
        normalize_first_billing_month,
    )
    from apps.billing.external_members import pending_external_billing

    default_plan = get_default_billing_plan()
    first_billing_month = ""
    if default_plan is not None:
        raw_month = derive_first_billing_month(default_plan)
        try:
            normalized = normalize_first_billing_month(default_plan, raw_month)
            season_year = _plan_season_start_year(default_plan)
            if int(normalized.split("-")[0]) == season_year:
                first_billing_month = normalized
            else:
                default_plan = None  # leave empty: staff must pick next-year plan
        except ValueError:
            default_plan = None  # leave empty: nothing billable in the cut-off year

    # Current-agreement replacement is serialized on the affected Member row
    # (and any existing current Agreement first) so concurrent inserts cannot
    # both bypass the single-current check. Lifecycle hierarchy: Agreement
    # (ascending pk) before Member. A discovered changed current row releases
    # and retries from the beginning rather than locking out of order.
    for _attempt in range(5):
        current = get_current_agreement(member)
        if current is not None and current.state != Agreement.State.VOID:
            return current
        need_retry = False
        with transaction.atomic():
            locked_current = None
            if current is not None:
                locked_current = Agreement.objects.select_for_update(
                    of=("self",)
                ).get(pk=current.pk)
            locked_member = Member.objects.select_for_update(of=("self",)).get(
                pk=member.pk
            )
            fresh_current = get_current_agreement(locked_member)
            fresh_id = fresh_current.pk if fresh_current is not None else None
            locked_id = locked_current.pk if locked_current is not None else None
            if fresh_id != locked_id:
                need_retry = True
            else:
                if (
                    fresh_current is not None
                    and fresh_current.state != Agreement.State.VOID
                ):
                    return fresh_current
                if fresh_current is not None:
                    fresh_current.is_current = False
                    fresh_current.save(update_fields=["is_current"])
                external = pending_external_billing(locked_member.pk)
                agreement = Agreement.objects.create(
                    member=locked_member,
                    signing_path=signing_path,
                    generated_at=timezone.now(),
                    billing_plan=external.plan if external is not None else default_plan,
                    first_billing_month=(
                        external.first_billing_month if external is not None else first_billing_month
                    ),
                    document_backend=document_backend,
                )
                _assign_agreement_number(agreement)
                return cast(Agreement, agreement)
        if need_retry:
            continue
    raise ValueError("current agreement changed concurrently")


def mark_agreement_sent(
    agreement: Agreement,
    actor,  # AUTH_USER_MODEL — plumbed for P7 audit hook
) -> Agreement:
    """generated → sent. Paper path: Latvian email to guardian. Electronic
    path: optimistic sent, suppress email, enqueue DocuSeal create. When
    electronic but guardian has no email, fall back to paper first."""
    if agreement.state != Agreement.State.GENERATED:
        raise ValueError(f"cannot mark sent from state {agreement.state}")

    is_local = _is_local_agreement(agreement)
    if is_local:
        # Handover always needs the staff-prepared, verified PDF.
        _require_ready_local_pdf(agreement)
        _require_frozen_path_matches(agreement)
        if (
            agreement.signing_path == Agreement.SigningPath.ELECTRONIC
            and not agreement.member.guardian.email
        ):
            # A frozen electronic local path never silently degrades to paper.
            raise ValueError("guardian email required for electronic agreement")
    else:
        # A DocuSeal-backed row cannot hand over while the provider is
        # explicitly disabled: refuse before state, email, audit or queue.
        agreement_platform.ensure_provider_enabled()
        if _legacy_new_session_blocked(agreement):
            raise ValueError("docuseal creation disabled")
        # Electronic requires a guardian email to send the signing request.
        # Legacy behaviour degrades to the paper (staff-managed) path.
        if (
            agreement.signing_path == Agreement.SigningPath.ELECTRONIC
            and not agreement.member.guardian.email
        ):
            set_signing_path(agreement, str(Agreement.SigningPath.PAPER), actor)

    agreement.state = Agreement.State.SENT
    agreement.sent_at = timezone.now()
    agreement.save(update_fields=["state", "sent_at"])
    record_audit_event(
        action=str(AuditEvent.Action.AGREEMENT_SENT),
        actor=actor,
        target=agreement,
        metadata={"signing_path": agreement.signing_path},
    )
    _render_and_send_agreement_email(agreement, template_name="sent")

    if is_local:
        # Local rows never contact DocuSeal, even after a successful handover.
        return agreement

    # Every sent agreement (electronic OR paper) gets a DocuSeal submission so
    # staff can preview/download the generated PDF through the shared proxy.
    # The paper path passes ``send_email=False`` because the club's own
    # Latvian email already informed the guardian — DocuSeal must not send a
    # second signing email for paper agreements.
    from apps.integrations.tasks import enqueue_create_agreement_submission

    send_email = agreement.signing_path == Agreement.SigningPath.ELECTRONIC
    enqueue_create_agreement_submission(agreement.id, send_email=send_email)
    return agreement


def mark_agreement_signed(
    agreement: Agreement,
    actor,
) -> Agreement:
    """{generated, sent} → signed. Sets signed_at, sends Latvian email, emits
    the agreement_signed signal (billing listens).

    P9: refuses to mutate state when ``billing_plan`` is missing — the signed
    transition must realise a billing draft, so the plan choice must be
    explicit before signing.

    P15: validates first — then mutates. Pre-mutation guards, in order:

      * state is ``generated`` or ``sent``;
      * ``billing_plan`` is set (P9 missing-plan guard);
      * ``first_billing_month`` is non-blank (P15 required-month guard);
      * the plan is active (P15 inactive-plan guard);
      * the staff-confirmed month normalizes into the plan's season start
        year (P15 next-year guard — admin surfaces the Latvian
        "Nākamajam gadam izvēlieties aktīvu norēķinu plānu." message).

    No current-date re-derivation — the staff-confirmed month is the source
    of truth. The ``agreement_signed`` signal (billing listens) only fires
    after every guard has passed, so a refused signing creates no
    ``BillingRecord``.

    Concurrency: guards and the state write run inside one transaction on a
    ``select_for_update`` re-read of the agreement row, matching
    ``set_billing_setup``. A concurrent billing-setup write therefore either
    commits before this re-read (and is snapshotted) or waits and is then
    refused. The local billing draft receiver shares the signing transaction.
    Email runs after the locked block.
    """
    from apps.billing.external_members import (
        lock_external_billing_for_signature,
        replace_external_agreement,
    )

    with transaction.atomic():
        external = lock_external_billing_for_signature(agreement.member_id)
        # Billing renewal can hold the guardian lock while checking its
        # agreement foreign key. Permit that key check while signing waits.
        locked = _lock_agreement(agreement, no_key=True)
        if external:
            locked.member = Member.objects.select_for_update(of=("self",), no_key=True).get(
                pk=locked.member_id
            )
        if locked.state not in (Agreement.State.GENERATED, Agreement.State.SENT):
            raise ValueError(f"cannot mark signed from state {locked.state}")
        if _is_local_agreement(locked):
            # Explicit staff confirmation still requires the prepared PDF and a
            # real uploaded signed artifact; upload alone never signs.
            _require_ready_local_pdf(locked)
            _require_frozen_path_matches(locked)
            if not locked.signed_artifact:
                raise ValueError("signed artifact required")
        else:
            # Confirming a legacy signature mutates state and bills; refuse while
            # the provider is explicitly disabled, before any effect.
            agreement_platform.ensure_provider_enabled()
            if _legacy_new_session_blocked(locked):
                raise ValueError("docuseal creation disabled")
        if locked.billing_plan_id is None:
            raise ValueError("billing plan required")
        if not locked.first_billing_month:
            raise ValueError("first billing month required")
        plan = locked.billing_plan
        if not external and not plan.is_active:
            raise ValueError("billing plan inactive")
        from apps.billing.services import (
            _plan_season_start_year,
            normalize_first_billing_month,
        )

        if not external:
            try:
                season_year = _plan_season_start_year(plan)
                normalized = normalize_first_billing_month(plan, locked.first_billing_month)
            except ValueError:
                raise ValueError("next year plan required")
            if int(normalized.split("-")[0]) != season_year:
                raise ValueError("next year plan required")
        from apps.billing.controls import require_planning_open
        from apps.members.models import Guardian

        # Order sibling signings before assigning the timestamp that ranks
        # their discount tiers. The local draft reuses this guardian lock.
        if guardian_id := locked.member.guardian_id:
            Guardian.objects.select_for_update().get(pk=guardian_id)
        # Signing creates a billing obligation through the signed signal.
        require_planning_open()
        locked.state = Agreement.State.SIGNED
        locked.signed_at = timezone.now()
        locked.save(update_fields=["state", "signed_at"])
        if external:
            replace_external_agreement(locked, external)
        record_audit_event(
            action=str(AuditEvent.Action.AGREEMENT_SIGNED),
            actor=actor,
            target=locked,
            actor_label="" if actor else "system: docuseal_webhook",
        )
        from apps.agreements.signals import agreement_signed

        # A late recovery hold can refuse the billing draft. Roll back the
        # signing state and its audit together with that refusal.
        agreement_signed.send(sender=Agreement, agreement=locked)

    agreement.state = locked.state
    agreement.signed_at = locked.signed_at
    _render_and_send_agreement_email(locked, template_name="signed")
    return locked


def void_agreement(
    agreement: Agreement,
    actor,
    reason: str,
) -> Agreement:
    """Any non-void state → void. Keeps is_current=True. Sends a Latvian
    plain-text notification to the guardian (both paths). For any agreement
    with a live DocuSeal submission (both signing paths), enqueues an
    archive job — the existing club paper email handles the guardian
    notification. ``external_id`` is intentionally retained on the row so
    the historical download controls stay visible.

    Idempotent on void → void (early return, no UPDATE, no second email)."""
    if agreement.state == Agreement.State.VOID:
        return agreement
    if agreement.external_id and not _is_local_agreement(agreement):
        # A live DocuSeal submission must be archived. While the provider is
        # explicitly disabled, refuse visibly before voiding instead of
        # silently skipping the remote archive.
        agreement_platform.ensure_provider_enabled()
    agreement.state = Agreement.State.VOID
    agreement.voided_at = timezone.now()
    agreement.void_reason = reason
    agreement.save(update_fields=["state", "voided_at", "void_reason"])
    record_audit_event(
        action=str(AuditEvent.Action.AGREEMENT_VOIDED),
        actor=actor,
        target=agreement,
    )
    _render_and_send_agreement_email(agreement, template_name="void")

    if agreement.external_id and not _is_local_agreement(agreement):
        from apps.integrations.tasks import enqueue_archive_agreement_submission

        enqueue_archive_agreement_submission(agreement.external_id)
    return agreement


def regenerate_agreement(
    member: Member,
    signing_path: str,
    actor,  # noqa: ARG001
) -> Agreement:
    """Archive a void current agreement and create a fresh one. Refuses to
    clobber a non-void current."""
    current = get_current_agreement(member)
    if current is None:
        raise ValueError("no agreement exists to regenerate")
    if current.state != Agreement.State.VOID:
        raise ValueError("active agreement cannot be replaced")
    return create_agreement_for_member(member, signing_path)


def set_signing_path(
    agreement: Agreement,
    signing_path: str,
    actor,  # noqa: ARG001
) -> Agreement:
    """Change signing_path at any state. Bidirectional sync: also writes back
    to the source application's ``preferred_agreement_signing`` so the two
    fields never drift. No email. Idempotent on same value (no writes when
    the agreement is already at the desired path).

    The check-and-write runs under the agreement row lock, in the same order
    as the generation freeze (agreement first, then application), so a freeze
    committing between check and write can never leave the frozen render path
    and the agreement path divergent.
    """
    if agreement.signing_path == signing_path:
        return agreement
    with transaction.atomic():
        locked = _lock_agreement(agreement)
        if locked.signing_path == signing_path:
            agreement.signing_path = locked.signing_path
            return agreement
        if _signing_path_is_frozen(locked):
            raise ValueError("signing path is frozen")
        locked.signing_path = signing_path
        locked.save(update_fields=["signing_path", "updated_at"])
        application = getattr(locked.member, "source_application", None)
        if (
            application is not None
            and application.preferred_agreement_signing != signing_path
        ):
            from apps.registrations.models import RegistrationApplication

            locked_application = (
                RegistrationApplication.objects.select_for_update().get(
                    pk=application.pk
                )
            )
            locked_application.preferred_agreement_signing = signing_path
            locked_application.save(
                update_fields=["preferred_agreement_signing", "updated_at"]
            )
        agreement.signing_path = signing_path
    return agreement


def set_billing_setup(
    agreement: Agreement,
    billing_plan,
    first_billing_month: str,
    actor,
) -> Agreement:
    """Set ``Agreement.billing_plan`` + ``first_billing_month`` from the admin
    module. Refuses to mutate a signed/superseded/discontinued agreement
    (billing is already realised against the locked record). Idempotent on
    the same values — no audit row when nothing changed. Audits only on real
    mutation.

    P15: validates first — then mutates and audits. Validation steps (in
    order, all raise before any write):

      * non-blank first_billing_month is required (blank → ValueError);
      * the supplied plan is active (inactive → ValueError);
      * raw ``YYYY-MM`` parses (malformed → ValueError);
      * raw month normalizes past plan skip months (e.g. ``2026-07`` →
        ``2026-08`` for a plan that skips July+December);
      * normalized month year matches the plan's season start year
        (rollover to a different calendar year is refused — staff must
        pick a next-year plan).

    A month that has already started (earlier in the plan's season year) is
    a valid staff choice — signing or approval routinely lands after the
    billing window opened. The snapshot is derived from the chosen month,
    never from today's date. The cutoff-derived month remains only as a
    preselection default, not as a floor.

    On success, the persisted ``first_billing_month`` is the normalized
    form, not the raw input. The audit metadata carries the planned
    ``scheduled_installment_count`` (when one is supplied) so downstream
    readers can reconstruct the partial-year snapshot.

    Concurrency: the state check and the write happen inside one
    transaction on a ``select_for_update`` re-read of the agreement row.
    ``mark_agreement_signed`` takes the same agreement lock, so a signing
    either commits first (this call then refuses, because the re-read sees
    ``signed``) or waits for this write and then snapshots the new plan and
    month. Locking only one side would let a month be written onto a
    just-signed agreement, or let signing snapshot a stale intent."""
    from apps.billing.external_members import pending_external_billing
    from apps.billing.services import (
        _plan_season_start_year,
        count_calendar_year_billable_installments,
        normalize_first_billing_month,
        parse_first_billing_month,
    )

    with transaction.atomic():
        locked = _lock_agreement(agreement)

        if locked.state in (
            Agreement.State.SIGNED,
            Agreement.State.SUPERSEDED,
            Agreement.State.DISCONTINUED,
        ):
            raise ValueError("cannot change billing setup after signing")

        new_plan_id = getattr(billing_plan, "pk", billing_plan)
        external = pending_external_billing(locked.member_id)
        if external is not None:
            if (
                new_plan_id != locked.billing_plan_id
                or first_billing_month != locked.first_billing_month
            ):
                raise ValueError("replacement agreement must preserve imported billing terms")
            return locked
        if not first_billing_month:
            raise ValueError("first billing month required")
        if not getattr(billing_plan, "is_active", False):
            raise ValueError("billing plan inactive")

        parse_first_billing_month(first_billing_month)
        normalized_month = normalize_first_billing_month(
            billing_plan, first_billing_month
        )
        season_year = _plan_season_start_year(billing_plan)
        if int(normalized_month.split("-")[0]) != season_year:
            raise ValueError("next year plan required")
        scheduled_count = count_calendar_year_billable_installments(
            billing_plan, normalized_month
        )

        old_plan_id = locked.billing_plan_id
        old_month = locked.first_billing_month
        if old_plan_id == new_plan_id and old_month == normalized_month:
            agreement.billing_plan_id = old_plan_id
            agreement.first_billing_month = old_month
            return locked
        locked.billing_plan_id = new_plan_id
        locked.first_billing_month = normalized_month
        locked.save(
            update_fields=["billing_plan", "first_billing_month", "updated_at"]
        )
        # Keep the caller's instance in step with the persisted row.
        agreement.billing_plan_id = new_plan_id
        agreement.first_billing_month = normalized_month
        audit_metadata = {
            "old_plan_id": old_plan_id,
            "new_plan_id": new_plan_id,
            "old_first_billing_month": old_month,
            "new_first_billing_month": normalized_month,
        }
        if scheduled_count is not None:
            audit_metadata["scheduled_installment_count"] = scheduled_count
        record_audit_event(
            action=str(AuditEvent.Action.BILLING_PLAN_ASSIGNED),
            actor=actor,
            target=locked,
            metadata=audit_metadata,
        )
    return locked


def sync_application_signing_path_to_agreement(application) -> None:
    """Sync a staff-edited application's preferred_agreement_signing into the
    member's current agreement. Updates regardless of agreement state — the
    two fields are always equal post-approval (bidirectional sync invariant).
    An empty preference never clears a concrete agreement signing path.

    Called from RegistrationApplicationAdmin.save_model so staff edits to the
    application's preference propagate to the agreement; the reverse direction
    (picker → application) lives inside ``set_signing_path``.
    """
    member = getattr(application, "approved_member", None)
    if member is None:
        return
    with transaction.atomic():
        agreement = get_current_agreement(member)
        if agreement is None:
            return
        locked = _lock_agreement(agreement)
        desired = application.preferred_agreement_signing
        if not desired:
            return
        if locked.signing_path == desired:
            return
        if _signing_path_is_frozen(locked):
            raise ValueError("signing path is frozen")
        locked.signing_path = desired
        locked.save(update_fields=["signing_path", "updated_at"])
        agreement.signing_path = desired


def _actor_label(actor) -> str:
    """Best-effort display label for a staff/system actor."""
    if actor is None:
        return "system"
    return getattr(actor, "email", "") or getattr(actor, "get_username", lambda: "")()


def record_minor_amendment(
    agreement: Agreement,
    actor,
    note: str,
) -> Agreement:
    """Note-only amendment for a signed agreement. No re-signing, no email."""
    if agreement.state != Agreement.State.SIGNED:
        raise ValueError("minor amendment requires a signed agreement")
    AgreementLifecycleEvent.objects.create(
        agreement=agreement,
        event_type=AgreementLifecycleEvent.EventType.MINOR_AMENDMENT,
        note=note,
        actor_label=_actor_label(actor),
    )
    record_audit_event(
        action=str(AuditEvent.Action.AGREEMENT_MINOR_AMENDED),
        actor=actor,
        target=agreement,
        metadata={"note": note},
    )
    return agreement


def start_material_amendment(
    agreement: Agreement,
    actor,
    note: str,
    signing_path: str | None = None,
) -> Agreement:
    """Preserve the signed agreement as superseded and create a fresh current
    generated agreement that follows the normal signing path."""
    if agreement.state != Agreement.State.SIGNED:
        raise ValueError("material amendment requires a signed agreement")

    # Fail closed before mutating either row: an unsupported mode must not
    # supersede the signed agreement or create a replacement.
    document_backend = _selected_document_backend()

    new_path = signing_path or agreement.signing_path
    with transaction.atomic():
        # Lifecycle hierarchy: affected Agreement row first, then Member.
        locked_agreement = Agreement.objects.select_for_update(of=("self",)).get(
            pk=agreement.pk
        )
        if locked_agreement.state != Agreement.State.SIGNED:
            raise ValueError("material amendment requires a signed agreement")
        locked_member = Member.objects.select_for_update(of=("self",)).get(
            pk=locked_agreement.member_id
        )
        now = timezone.now()
        locked_agreement.state = Agreement.State.SUPERSEDED
        locked_agreement.is_current = False
        locked_agreement.save(update_fields=["state", "is_current", "updated_at"])

        AgreementLifecycleEvent.objects.create(
            agreement=locked_agreement,
            event_type=AgreementLifecycleEvent.EventType.MATERIAL_AMENDMENT_STARTED,
            note=note,
            actor_label=_actor_label(actor),
        )
        AgreementLifecycleEvent.objects.create(
            agreement=locked_agreement,
            event_type=AgreementLifecycleEvent.EventType.SUPERSEDED,
            note=note,
            actor_label=_actor_label(actor),
        )

        new_agreement = Agreement.objects.create(
            member=locked_member,
            signing_path=new_path,
            generated_at=now,
            billing_plan=locked_agreement.billing_plan,
            first_billing_month=locked_agreement.first_billing_month,
            document_backend=document_backend,
        )
        _assign_agreement_number(new_agreement)

    agreement.state = locked_agreement.state
    agreement.is_current = locked_agreement.is_current
    agreement.updated_at = locked_agreement.updated_at

    record_audit_event(
        action=str(AuditEvent.Action.AGREEMENT_MATERIAL_AMENDMENT_STARTED),
        actor=actor,
        target=agreement,
        metadata={"note": note, "new_agreement_id": new_agreement.pk},
    )
    record_audit_event(
        action=str(AuditEvent.Action.AGREEMENT_SUPERSEDED),
        actor=actor,
        target=agreement,
        metadata={"note": note, "new_agreement_id": new_agreement.pk},
    )
    return cast(Agreement, new_agreement)


def _credit_summary_for_email(adjustments: list, invoice_actions: list) -> str:
    """Parent-safe billing summary for the discontinuation email."""
    if invoice_actions:
        return f"Atcelti vai atcelšanai ieplānoti {len(invoice_actions)} rēķini."
    if adjustments:
        total = sum((adj.amount for adj in adjustments), Decimal("0.00"))
        return f"Izveidotas {len(adjustments)} rēķinu korekcijas, kopā {total} EUR."
    return "Rēķinu korekcijas nav piemērotas."


def discontinue_agreement(
    agreement: Agreement,
    actor,
    effective_date,
    reason: str,
    selected_invoice_ids: list[int],
) -> Agreement:
    """Discontinue a signed current agreement and the member's participation.

    Billing mutations, agreement/member state, and the lifecycle event are all
    written inside one ``transaction.atomic()`` block. The billing helper raises
    ``PaidInvoiceSelected`` before any write, so a paid selection blocks the
    whole operation without side effects. External archive/cancel jobs are
    scheduled with ``transaction.on_commit`` so they only run after commit.
    The parent email is sent after that inner atomic block returns, not via
    ``on_commit``: it observes committed state but is not part of the atomic
    callback set.
    """
    if agreement.state != Agreement.State.SIGNED:
        raise ValueError("discontinuation requires a signed agreement")

    member = agreement.member
    from apps.billing.services import create_discontinuation_adjustments

    with transaction.atomic():
        # Billing selection raises before any mutation (paid invoice, foreign id,
        # or unclear state). It is part of the same atomic block so any failure
        # here rolls back nothing. It locks selected BillingRecord rows then
        # matching NativeInvoiceDocument rows; lifecycle locks follow below.
        adjustments, invoice_actions = create_discontinuation_adjustments(
            member=member,
            event=None,
            invoice_ids=selected_invoice_ids,
            reason=reason,
        )

        # Lifecycle hierarchy: Agreement row(s), then Member, after the
        # financial parent locks above.
        locked_agreement = Agreement.objects.select_for_update(of=("self",)).get(
            pk=agreement.pk
        )
        if (
            locked_agreement.state != Agreement.State.SIGNED
            or locked_agreement.member_id != member.pk
        ):
            raise ValueError("discontinuation requires a signed agreement")
        locked_member = Member.objects.select_for_update(of=("self",)).get(
            pk=member.pk
        )
        now = timezone.now()
        locked_agreement.state = Agreement.State.DISCONTINUED
        locked_agreement.save(update_fields=["state", "updated_at"])

        locked_member.status = Member.Status.DISCONTINUED
        locked_member.discontinued_effective_date = effective_date
        locked_member.discontinuation_reason = reason
        locked_member.discontinued_at = now
        locked_member.save(
            update_fields=[
                "status",
                "discontinued_effective_date",
                "discontinuation_reason",
                "discontinued_at",
            ]
        )

        event = AgreementLifecycleEvent.objects.create(
            agreement=locked_agreement,
            event_type=AgreementLifecycleEvent.EventType.DISCONTINUED,
            note=reason,
            effective_date=effective_date,
            actor_label=_actor_label(actor),
            metadata={
                "adjustment_ids": [adj.pk for adj in adjustments],
                "invoice_actions": invoice_actions,
            },
        )

        # Link created adjustments to the lifecycle event.
        for adj in adjustments:
            adj.agreement_event = event
            adj.save(update_fields=["agreement_event", "updated_at"])

        # Schedule external archive/cancel jobs to run only after commit.
        for invoice_id, action in invoice_actions:
            if action == "archive":
                transaction.on_commit(
                    lambda inv_id=invoice_id: _enqueue_archive_invoice(inv_id)
                )
            elif action == "cancel":
                transaction.on_commit(
                    lambda inv_id=invoice_id: _enqueue_cancel_invoice(inv_id)
                )

    # Keep the caller's in-memory objects coherent without another write.
    agreement.state = locked_agreement.state
    agreement.updated_at = locked_agreement.updated_at
    member.status = locked_member.status
    member.discontinued_effective_date = locked_member.discontinued_effective_date
    member.discontinuation_reason = locked_member.discontinuation_reason
    member.discontinued_at = locked_member.discontinued_at

    # Email is sent after the atomic block so it only happens once the
    # discontinuation state is actually committed.
    _render_and_send_discontinued_email(
        agreement=locked_agreement,
        reason=reason,
        effective_date=effective_date,
        credit_summary=_credit_summary_for_email(adjustments, invoice_actions),
    )

    record_audit_event(
        action=str(AuditEvent.Action.MEMBER_DISCONTINUED),
        actor=actor,
        target=locked_member,
        metadata={
            "effective_date": str(effective_date),
            "reason": reason,
            "adjustment_count": len(adjustments),
            "invoice_action_count": len(invoice_actions),
        },
    )
    return agreement

def _enqueue_create_credit_note(adjustment_id: int) -> None:
    """Lazy import wrapper to avoid a circular import with tasks."""
    from apps.integrations.tasks import enqueue_create_credit_note

    enqueue_create_credit_note(adjustment_id)


def _enqueue_archive_invoice(invoice_id: int) -> None:
    """Lazy import wrapper to avoid a circular import with tasks."""
    from apps.integrations.tasks import enqueue_archive_invoice

    enqueue_archive_invoice(invoice_id)


def _enqueue_cancel_invoice(invoice_id: int) -> None:
    """Lazy import wrapper to avoid a circular import with tasks."""
    from apps.integrations.tasks import enqueue_cancel_invoice

    enqueue_cancel_invoice(invoice_id)


def _render_and_send_discontinued_email(
    agreement: Agreement,
    reason: str,
    effective_date,
    credit_summary: str,
) -> None:
    """Send the parent-visible discontinuation notification."""
    member = agreement.member
    guardian = member.guardian
    portal_url = f"{settings.SITE_URL}{reverse('registrations:parent-portal')}"
    context = {
        "guardian_display_name": guardian.display_name,
        "member_full_name": member.full_name,
        "effective_date": effective_date,
        "reason": reason,
        "credit_summary": credit_summary,
        "portal_url": portal_url,
    }
    body = render_to_string("emails/agreements/discontinued.txt", context)
    send_mail(
        subject="Jūsu bērna dalība FK Cēsis ir pārtraukta",
        message=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[guardian.email],
        fail_silently=False,
    )


def _should_send_email(agreement: Agreement, template_name: str) -> bool:
    """Electronic legacy suppresses `sent`/`signed` (DocuSeal notifies the
    signer). Local rows always send the club-owned notice. `void` always
    sends; paper sends on all transitions."""
    if (
        not _is_local_agreement(agreement)
        and agreement.signing_path == Agreement.SigningPath.ELECTRONIC
        and template_name in {"sent", "signed"}
    ):
        return False
    return True


def _render_and_send_agreement_email(
    agreement: Agreement,
    template_name: str,
) -> None:
    """Render an agreement plain-text email and send to the guardian."""
    if not _should_send_email(agreement, template_name):
        return
    member = agreement.member
    guardian = member.guardian
    portal_url = f"{settings.SITE_URL}{reverse('registrations:parent-portal')}"
    context = {
        "guardian_display_name": guardian.display_name,
        "member_full_name": member.full_name,
        "signing_path": agreement.signing_path,
        "document_backend": agreement.document_backend,
        "void_reason": agreement.void_reason,
        "portal_url": portal_url,
    }
    body = render_to_string(f"emails/agreements/{template_name}.txt", context)
    subject = {
        "sent": "Jūsu līgums ir nosūtīts parakstīšanai",
        "signed": "Jūsu līgums ir parakstīts",
        "void": "Jūsu līgums ir atcelts",
    }[template_name]
    send_mail(
        subject=subject,
        message=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        recipient_list=[guardian.email],
        fail_silently=False,
    )


# ---------------------------------------------------------------------------
# P16-A signed-artifact upload / replace
# ---------------------------------------------------------------------------

_MSG_ARTIFACT_UNSUPPORTED = (
    "Neatbalstītais faila formāts. Pieņemti tikai PDF vai .edoc faili."
)
_MSG_ARTIFACT_OVERSIZED = "Faila izmērs pārsniedz atļauto robežu."
_MSG_ARTIFACT_MIME = "PDF failam jābūt ar 'application/pdf' tipu."

_ARTIFACT_UPDATE_FIELDS = (
    "signed_artifact",
    "signed_artifact_original_filename",
    "signed_artifact_content_type",
    "signed_artifact_file_size",
    "signed_artifact_uploaded_at",
    "signed_artifact_updated_at",
    "updated_at",
)


def upload_signed_artifact(
    agreement: Agreement,
    file_upload: UploadedFile,
    actor,
) -> Agreement:
    """Store or replace Agreement's one private signed artifact.

    Replacement order:
    1. Validate candidate file (suffix, size, PDF MIME where reliable).
    2. Save new file + update the six Agreement artifact fields (atomic).
    3. Record exactly one ``SIGNED_ARTIFACT_UPLOADED`` audit event with only
       ``{"agreement_id", "operation"}`` in metadata.
    4. Delete the old private storage object only via ``on_commit`` — it
       never runs if the DB save fails.

    Raises ``ValueError`` with a Latvian message on validation failure (old
    artifact preserved). If the persistence step fails after the new storage
    write, the old DB fields + storage object survive and the newly written
    storage object is best-effort removed. Never touches agreement state,
    billing, DocuSeal reservations, integrations, jobs, or tasks.
    """
    filename = Path(file_upload.name or "").name or ""
    suffix = Path(filename).suffix.lower()
    if suffix not in {".pdf", ".edoc"}:
        raise ValueError(_MSG_ARTIFACT_UNSUPPORTED)
    size = int(getattr(file_upload, "size", 0) or 0)
    content_type = str(getattr(file_upload, "content_type", "") or "").strip()
    if suffix == ".pdf":
        if content_type and not content_type.startswith("application/pdf"):
            raise ValueError(_MSG_ARTIFACT_MIME)
        stored_content_type = content_type
    else:
        # .edoc has no assigned MIME type; the browser's value is never
        # trusted and never stored.
        stored_content_type = ""

    old_name = agreement.signed_artifact.name
    operation = "replaced" if old_name else "uploaded"
    if size > settings.SIGNED_ARTIFACT_MAX_BYTES:
        raise ValueError(_MSG_ARTIFACT_OVERSIZED)
    now = timezone.now()

    with transaction.atomic():
        agreement.signed_artifact.save(filename, file_upload, save=False)
        agreement.signed_artifact_original_filename = filename
        agreement.signed_artifact_content_type = stored_content_type
        agreement.signed_artifact_file_size = size
        agreement.signed_artifact_uploaded_at = (
            agreement.signed_artifact_uploaded_at or now
        )
        agreement.signed_artifact_updated_at = now
        try:
            agreement.save(update_fields=_ARTIFACT_UPDATE_FIELDS)
            record_audit_event(
                action=str(AuditEvent.Action.SIGNED_ARTIFACT_UPLOADED),
                actor=actor,
                target=agreement,
                metadata={"agreement_id": agreement.pk, "operation": operation},
            )
        except Exception:
            # Best-effort remove the freshly written storage object; the old
            # DB fields (and old storage object) are untouched by the
            # rolled-back atomic block.
            new_name = agreement.signed_artifact.name
            try:
                if new_name:
                    agreement.signed_artifact.storage.delete(new_name)
            except Exception:
                pass
            raise
        if old_name:
            transaction.on_commit(
                lambda: agreement.signed_artifact.storage.delete(old_name)
            )
    return agreement
