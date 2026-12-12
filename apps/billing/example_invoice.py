"""Offline synthetic invoice example — accountant review only.

Contract revision 2. This is deliberately not a billing feature. The renderer
accepts exactly one approved snapshot (the immutable constants below) and never
reads a model, database, credential, mail or provider. The PDF is marked as a
non-issued example, carries no legal invoice number and makes no approved VAT
claim.

The only real-world data the example may contain is the club's public
requisites below (verified in ``templates/agreements/pdf/v1_2026_11.html`` and
in the user-supplied Invoice Ninja sample). Every party, the service and the
amounts are fictional; the guardian personal-ID sentinel is accepted but never
rendered or logged.

The renderer is deliberately independent of Django settings, so importing or
calling it never initialises Django, never opens the application ``.env`` and
never reads a credential. It uses a standalone template engine rooted at this
repository's ``templates/`` directory. Side effects of
:func:`render_example_invoice`: it reads the two bundled DejaVu font files, lets
WeasyPrint create its own temporary font directory, and returns PDF bytes. It
never writes a document itself.

This module intentionally exposes no command-line or filesystem-writing
interface. It returns PDF bytes and the caller decides where an isolated copy
lives, so no path, argument or diagnostic here can echo a personal identifier
and no code path can create a document outside the caller's isolated temporary
directory — not even under a concurrent parent-directory rename. The only
filesystem writes involved are WeasyPrint's own font scratch files under the
process temporary directory. To produce the accountant-review sample, call
``render_approved_example()`` and write the returned bytes yourself in an
isolated directory.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

import pymupdf
from django.template import Context, Engine
from weasyprint import HTML
from weasyprint.text.fonts import FontConfiguration
from weasyprint.urls import FatalURLFetchingError

from apps.agreements.pdf_rendering import AssetFetcher

# The PDF stack is loaded at import time. WeasyPrint's import performs native
# library discovery (cffi -> ctypes.util.find_library -> ldconfig), i.e.
# third-party import work, not rendering. Keeping it here leaves the audited
# render call free of subprocess and library-discovery side effects.
# Trade-off: any importer of this module needs the native libraries.

# Repository root resolved from this file, not from Django settings, so the
# renderer works in a bare interpreter and never triggers settings (or .env)
# loading.
_BASE_DIR = Path(__file__).resolve().parents[2]

# The only accepted example: the club's public requisites plus fixed fictional
# parties, service, period, amount and dates. Read-only, so no caller can widen
# what this module will render.
APPROVED_FIELDS: Mapping[str, str] = MappingProxyType(
    {
        "seller_legal_form": "Biedrība",
        "seller_name": "Futbola Klubs CĒSIS",
        "seller_registration_id": "40008324940",
        "seller_street": "Jāņa Poruka iela 8",
        "seller_city": "Cēsis",
        "seller_municipality": "Cēsu novads",
        "seller_postcode": "LV-4101",
        "seller_email": "fkcesis@gmail.com",
        "seller_phone": "+371 26100933",
        "seller_web": "www.fkcesis.lv",
        "bank_name": "AS Swedbank",
        "bank_swift": "HABALV22",
        "bank_iban": "LV79HABA0551054670511",
        "invoice_number": "PARAUGS-0000",
        "guardian_name": "Līga Parauga",
        "child_name": "Rūdis Paraugs",
        "child_personal_id": "020202-88888",
        "service": "Fiktīvas futbola nodarbības",
        "coverage": "janvāris 2027",
        "issue_date": "2026-12-20",
        "due_date": "2027-01-10",
        "amount": "50.00",
        "currency": "EUR",
    }
)

# Accepted but never rendered or logged: the frozen fixture carries this
# redaction sentinel, and callers may also omit the key entirely.
GUARDIAN_PERSONAL_ID_SENTINEL = "010101-99999"
_ALLOWED_KEYS = frozenset(APPROVED_FIELDS) | {"guardian_personal_id"}

_MAX_PDF_BYTES = 20 * 1024 * 1024
_MAX_PDF_PAGES = 20

_FONT_ASSETS = ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf")

# Locative month names for the long Latvian invoice dates ("2026. gada
# 20. decembrī"), indexed by month number.
_LATVIAN_MONTHS = (
    "janvārī",
    "februārī",
    "martā",
    "aprīlī",
    "maijā",
    "jūnijā",
    "jūlijā",
    "augustā",
    "septembrī",
    "oktobrī",
    "novembrī",
    "decembrī",
)

_TEMPLATE_ENGINE: Engine | None = None


def _reject() -> ValueError:
    return ValueError("invalid_snapshot")


def validate_snapshot(snapshot: object) -> dict[str, str]:
    """Return the approved fields, rejecting everything else without logging.

    Only plain ``dict`` containers and exact ``str`` values are inspected:
    subclasses may override equality, so every type is checked *before* any
    comparison runs. The result is a fresh copy of the immutable constants, so
    the rendered document never contains caller-supplied strings.
    """
    if type(snapshot) is not dict or len(snapshot) != 1:
        raise _reject()
    for key in snapshot:
        if type(key) is not str or key != "fields":
            raise _reject()

    fields = snapshot["fields"]
    if type(fields) is not dict or len(fields) > len(_ALLOWED_KEYS):
        raise _reject()
    for key in fields:
        if type(key) is not str or key not in _ALLOWED_KEYS:
            raise _reject()

    for name, expected in APPROVED_FIELDS.items():
        value = fields.get(name)
        if type(value) is not str or value != expected:
            raise _reject()

    if "guardian_personal_id" in fields:
        guardian_id = fields["guardian_personal_id"]
        if type(guardian_id) is not str or guardian_id != GUARDIAN_PERSONAL_ID_SENTINEL:
            raise _reject()

    return dict(APPROVED_FIELDS)


def approved_snapshot() -> dict[str, dict[str, str]]:
    """The only accepted snapshot: public club requisites and fictional parties."""
    return {"fields": dict(APPROVED_FIELDS)}


def format_latvian_date(iso_date: str) -> str:
    """Render an ISO date as the long Latvian invoice form.

    ``2026-12-20`` becomes ``2026. gada 20. decembrī``. Only the frozen ISO
    constants are ever passed here; malformed input raises ``ValueError``.
    """
    parsed = date.fromisoformat(iso_date)
    return f"{parsed.year}. gada {parsed.day}. {_LATVIAN_MONTHS[parsed.month - 1]}"


def format_amount(amount: str, currency: str) -> str:
    """Render ``50.00`` / ``EUR`` as the Latvian ``50,00 €``."""
    if currency != "EUR":
        return f"{amount} {currency}"
    return f"{amount.replace('.', ',')} €"


def _display_fields(fields: Mapping[str, str]) -> dict[str, str]:
    """Add the derived display strings; all inputs are canonical constants."""
    return {
        **fields,
        "issue_date_long": format_latvian_date(fields["issue_date"]),
        "due_date_long": format_latvian_date(fields["due_date"]),
        "total": format_amount(fields["amount"], fields["currency"]),
    }


def _template_engine() -> Engine:
    """A standalone engine rooted at the repository templates; no settings."""
    global _TEMPLATE_ENGINE
    if _TEMPLATE_ENGINE is None:
        _TEMPLATE_ENGINE = Engine(
            dirs=[str(_BASE_DIR / "templates")],
            libraries={},
            autoescape=True,
        )
    return _TEMPLATE_ENGINE


def _font_directory() -> Path:
    return _BASE_DIR / "apps/agreements/pdf_assets/v1_2026_11_fonts"


def _font_paths() -> tuple[Path, Path]:
    # The bundled DejaVu faces pin the rendered text independently of the host
    # font packages; they are read only and never modified.
    directory = _font_directory()
    paths = tuple(directory / name for name in _FONT_ASSETS)
    if not all(path.is_file() for path in paths):
        raise RuntimeError("font_unavailable")
    return paths[0], paths[1]


def render_example_invoice(snapshot: object) -> bytes:
    """Render the approved synthetic example PDF from a frozen snapshot.

    No models, database, mail, logging, network, settings or provider calls.
    The only writes are WeasyPrint's own temporary font files; no document is
    written.
    """
    fields = validate_snapshot(snapshot)
    regular, bold = _font_paths()
    fetcher = AssetFetcher({regular.as_uri(), bold.as_uri()})
    fonts = FontConfiguration()
    template = _template_engine().get_template("billing/example_invoice.html")
    html = template.render(
        Context(
            {
                "fields": _display_fields(fields),
                "regular_font": regular.as_uri(),
                "bold_font": bold.as_uri(),
            }
        )
    )
    try:
        pdf = HTML(string=html, url_fetcher=fetcher).write_pdf(font_config=fonts)
    except FatalURLFetchingError:
        # WeasyPrint 70's fatal resource error derives from BaseException; keep
        # it inside the renderer boundary instead of leaking it to callers.
        raise RuntimeError("resource_rejected") from None

    if len(pdf) > _MAX_PDF_BYTES:
        raise ValueError("output_limits")
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        if not 1 <= len(document) <= _MAX_PDF_PAGES:
            raise ValueError("output_limits")
    return bytes(pdf)


def render_approved_example() -> bytes:
    """Render the approved example without accepting any caller data."""
    return render_example_invoice(approved_snapshot())


if __name__ == "__main__":
    import sys

    print(
        "This module has no command-line interface; call "
        "render_approved_example() from Python.",
        file=sys.stderr,
    )
    raise SystemExit(2)
