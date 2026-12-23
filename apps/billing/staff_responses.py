"""Private staff errors for native billing screens and plain-text clients."""

from django.http import HttpRequest, HttpResponse
from django.shortcuts import render

from apps.billing.controls import staff_message

_LABELS = {
    "reference_invalid": "Pārbaudiet darījuma atsauci. Neiekļaujiet konta numuru vai personas kodu.",
    "receipt_identity_conflict": "Šāda atsauce jau ir reģistrēta ar citiem maksājuma datiem.",
    "amount_invalid": "Norādiet pozitīvu summu ar ne vairāk kā divām zīmēm aiz komata.",
    "value_date_invalid": "Pārbaudiet maksājuma datumu.",
    "source_invalid": "Izvēlieties pieejamu maksājuma avotu.",
    "account_mismatch": "Izraksta konts neatbilst izvēlētajam kontam.",
    "statement_required": "Izvēlieties bankas izraksta failu.",
    "statement_mismatch": "Izvēlieties to pašu failu, kuru izmantojāt priekšskatījumā.",
    "review_required": "Pārbaudiet un apstipriniet atzīmētos maksājumus.",
    "invalid_start": "Pārbaudiet perioda sākuma datumu.",
    "invalid_end": "Pārbaudiet perioda beigu datumu.",
    "invalid_range": "Pārbaudiet perioda sākuma un beigu datumu.",
    "preview_token": "Priekšskatījums nav derīgs. Sagatavojiet jaunu priekšskatījumu.",
    "month": "Pārbaudiet rēķina mēnesi.",
    "series_changed": "Rēķinu sērija ir mainīta. Sagatavojiet jaunu priekšskatījumu.",
    "unverified_payment_evidence": "Pārbaudiet maksājumus un apstipriniet, ka rēķins nav apmaksāts.",
    "not_test_series": "Rēķins nepieder pašreizējā norēķinu režīmā atļautajai sērijai.",
    "conflicting_provider_state": "Rēķina un maksājumu dati nav savstarpēji saskaņoti. Pārbaudiet norēķinu vēsturi.",
    "allocation_conflict": "Rēķinam ir piesaistīts maksājums. Korekcija nav pieejama.",
    "delivery_pending": "Rēķina piegāde vēl nav pabeigta. Pirms korekcijas pārbaudiet piegādes statusu.",
    "delivery_attempt_blocks_void": "Rēķinam ir reģistrēts piegādes mēģinājums. Anulēšana nav pieejama.",
    "existing_correction_blocks_void": "Rēķinam jau ir reģistrēta korekcija. Anulēšana nav pieejama.",
    "insufficient_outstanding": "Korekcijas summa pārsniedz rēķina neapmaksāto atlikumu.",
    "void_amount_mismatch": "Anulēšanai ievadiet pilnu rēķina summu.",
    "member_not_discontinued": "Vispirms reģistrējiet biedra dalības pārtraukšanu.",
    "effective_date_not_reached": "Dalības pārtraukšanas datums vēl nav pienācis.",
    "month_not_after_termination": "Atlasiet mēnešus pēc dalības pārtraukšanas mēneša.",
    "evidence_integrity": "Neizdevās pārbaudīt rēķina oriģinālu.",
    "invoice_credited": "Rēķinam ir reģistrēta korekcija. Piegāde nav pieejama.",
}


def hub_page(request: HttpRequest) -> bool:
    return bool(
        request.resolver_match
        and request.resolver_match.namespace == "admin_hub"
        and "text/html" in request.headers.get("Accept", "")
    )


def staff_error(request: HttpRequest, reason: str, status: int, section: str = "invoices") -> HttpResponse:
    """Accept only a server-defined reason code or a safe staff message."""
    message = staff_message(reason)
    if status in {400, 409, 413, 422, 503} and hub_page(request):
        if reason in {"stale", "preview_expired", "stale_preview", "invalid_snapshot"}:
            message = "Dati ir mainījušies vai ir beidzies apstiprināšanas laiks. Atjaunojiet skatu."
        elif reason in {"request_too_large", "file_too_large"}:
            message = "Izraksta fails ir pārāk liels."
        elif " " not in message:
            message = _LABELS.get(reason, "Pārbaudiet ievadītos datus un mēģiniet vēlreiz.")
        response = render(
            request, "admin_hub/billing_error.html",
            {"hub_section": section, "warning": message}, status=status,
        )
    else:
        response = HttpResponse(message, status=status, content_type="text/plain; charset=utf-8")
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    return response
