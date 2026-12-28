"""Financial controls shared by web, commands and workers."""

from pathlib import Path

from django.conf import settings

SAFETY_LABELS = {
    "invoice_sequence_conflict": "Rēķinu numerācija neatbilst vēsturei. Sazinieties ar sistēmas operatoru.",
    "local_termination_required": (
        "Pārtrauciet dalību bez rēķinu atlases. Pēc tam izmantojiet darbību "
        "“Pārtraukšanas korekcija” norēķinu sadaļā."
    ),
    "allocation_scope_conflict": (
        "Maksājuma avots neatbilst rēķina sērijai. Pārbaudiet finanšu datus."
    ),
    "bank_overlap": (
        "Šajā datumā bankas izrakstā jau ir tāda pati summa. Pārbaudiet maksājumu "
        "un apstipriniet tikai tad, ja tas ir cits ieņēmums."
    ),
    "financial_paused": "Finanšu darbības ir apturētas. Sazinieties ar sistēmas operatoru.",
    "recovery_required": (
        "Pēc atjaunošanas jāpārbauda finanšu dati. Sazinieties ar sistēmas operatoru."
    ),
    "operations_not_ready": (
        "Finanšu darbības vēl nav atļautas. Sazinieties ar sistēmas operatoru."
    ),
    "issuance_paused": "Rēķinu izrakstīšana ir apturēta. Sazinieties ar sistēmas operatoru.",
    "test_mail_directory_unsafe": (
        "Testa e-pasta mape nav pieejama vai privāta. Sazinieties ar sistēmas operatoru."
    ),
    "delivery_paused": "Rēķinu piegāde ir apturēta. Sazinieties ar sistēmas operatoru.",
    "receipt_value_date_pending": (
        "Maksājumu varēs sadalīt, sākot ar bankas norādīto valutēšanas datumu."
    ),
    "fidavista_source_conflict": (
        "Izrakstu nevar importēt, jo avota konfigurācija nesakrīt ar importa vēsturi "
        "vai kontam ir vairāki avoti. Sazinieties ar sistēmas operatoru."
    ),
}


def staff_message(code: str) -> str:
    return SAFETY_LABELS.get(code, code)


def allocation_scope_conflict() -> bool:
    """Never show a partial ledger when an allocation crosses profiles."""
    if not settings.LOCAL_BILLING_ENABLED:
        return False
    from django.db.models import Q

    from apps.billing.models import NativePaymentAllocation
    from apps.billing.native_reconciliation import configured_sources

    from apps.billing.native_issuance import local_series_scope

    local_invoice = Q(document__series__in=local_series_scope())
    local_receipt = Q(receipt__source__in=configured_sources().keys())
    return bool(NativePaymentAllocation.objects.filter(local_invoice ^ local_receipt).exists())


def safety_blocked_reason(*, check_database: bool = True) -> str:
    """Pause or recovery always takes precedence over enablement settings."""
    if getattr(settings, "W2_FINANCIAL_PAUSED", False) is not False:
        return "financial_paused"
    if getattr(settings, "W2_RECOVERY_REQUIRED", False) is not False:
        return "recovery_required"
    if check_database:
        from apps.billing.models import RecoveryHold

        if RecoveryHold.objects.exists():
            return "recovery_required"
        if allocation_scope_conflict():
            return "allocation_scope_conflict"
    return ""


class BillingPlanningBlocked(ValueError):
    """The emergency pause or a recovery hold blocks a planning mutation."""


def require_planning_open() -> None:
    if reason := safety_blocked_reason():
        raise BillingPlanningBlocked(staff_message(reason))


def blocked_reason(operation: str = "operations") -> str:
    """Return a stable refusal code for a native mutation, or an empty string."""
    safety = safety_blocked_reason()
    if safety:
        return safety
    # Retain the existing explicitly TEST-only gates in compatibility mode.
    if getattr(settings, "W2_NATIVE_ONLY", False) is False:
        return ""
    if (
        getattr(settings, "W2_NATIVE_ONLY", False) is not True
        or getattr(settings, "W2_OPERATIONS_READY", False) is not True
    ):
        return "operations_not_ready"
    if operation == "issuance" and getattr(settings, "W2_ISSUANCE_ENABLED", False) is not True:
        return "issuance_paused"
    if operation == "delivery" and getattr(settings, "W2_DELIVERY_ENABLED", False) is not True:
        return "delivery_paused"
    return ""


def public_roots() -> tuple[Path, ...]:
    roots = [settings.MEDIA_ROOT, settings.STATIC_ROOT]
    roots.extend(
        entry[1] if isinstance(entry, (tuple, list)) else entry
        for entry in settings.STATICFILES_DIRS
    )
    return tuple(Path(root).resolve() for root in roots if root)


def under_public_root(path: Path) -> bool:
    resolved = path.resolve()
    return any(resolved.is_relative_to(root) for root in public_roots())
