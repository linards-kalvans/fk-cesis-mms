"""Offline synthetic invoice example — accountant review only.

Contract revision 3. This is deliberately not a billing feature. The renderer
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
:func:`render_example_invoice`: it reads the two bundled DejaVu font files and
the approved club logo, lets WeasyPrint create its own temporary font
directory, and returns PDF bytes. It never writes a document itself.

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

import calendar
from datetime import date
from pathlib import Path
from types import MappingProxyType
from typing import Any, Mapping

import pymupdf
from django.template import Context, Engine
from weasyprint import HTML
from weasyprint.text.fonts import FontConfiguration
from weasyprint.urls import FatalURLFetchingError, URLFetcherResponse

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

# Locked presentation literals: the coverage period is an ISO month, the line
# code marks the row as a sample, and the VAT rate/amount are dash/zero
# placeholders whose treatment the accountant has not confirmed.
ITEM_CODE = "PARAUGS-2027-01"
VAT_RATE = "\u2014"  # EM DASH
VAT_AMOUNT = "0.00"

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
        "coverage": "2027-01",
        "item_code": ITEM_CODE,
        "vat_rate": VAT_RATE,
        "vat_amount": VAT_AMOUNT,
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
_LOGO_ASSET = "static/img/fk-cesis-logo.png"

# The fixed Europe/Riga clock as a TrueType ``head`` timestamp: Unix seconds
# for 2026-12-20 12:00 (EET) plus the 1904-to-1970 offset of 2 082 844 800
# seconds. WeasyPrint compiles its subset fonts with fontTools, whose default
# ``recalcTimestamp`` writes the wall clock into ``head.modified``, so pinning
# that field is what makes the returned bytes reproducible for the fixed clock.
#
# This deliberately relies on the installed renderer coupling rather than a
# direct pin: fontTools and pydyf are transitive WeasyPrint dependencies, and
# the writer exposes each embedded font program as a pydyf stream tagged
# ``/Length1``. If a renderer update changes that shape, the finisher below
# fails closed and the determinism tests fail loudly; adding separate pins here
# would duplicate versions that WeasyPrint already owns.
_FIXED_CLOCK_UNIX = 1_797_760_800
_MAC_EPOCH_OFFSET = 2_082_844_800  # 1904-01-01 to 1970-01-01, in seconds
_PINNED_FONT_TIMESTAMP = _FIXED_CLOCK_UNIX + _MAC_EPOCH_OFFSET

# WeasyPrint names an embedded image resource after the MD5 of its URL. Serving
# the logo from this fixed virtual URL keeps that name independent of the
# checkout path; the fetcher below returns only the bytes read from the approved
# in-repo asset.
_LOGO_URL = "mms-asset://example/fk-cesis-logo.png"

_FONT_SIGNATURES = (b"\x00\x01\x00\x00", b"OTTO", b"true", b"typ1")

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


def format_numeric_date(iso_date: str) -> str:
    """Render an ISO date as the locked dotted numeric form.

    ``2026-12-20`` becomes ``20.12.2026``. Only the frozen ISO constants are
    ever passed here; malformed input raises ``ValueError``.
    """
    parsed = date.fromisoformat(iso_date)
    return f"{parsed.day:02d}.{parsed.month:02d}.{parsed.year:04d}"


def format_periods(coverage: str) -> str:
    """Render the locked ``Periods`` value for an ISO month.

    ``2027-01`` becomes ``2027-01 (01.01.2027–31.01.2027)`` with a U+2013 EN
    DASH in the range. Only the frozen coverage constant is ever passed here.
    """
    year_text, month_text = coverage.split("-")
    year, month = int(year_text), int(month_text)
    start = date(year, month, 1)
    end = date(year, month, calendar.monthrange(year, month)[1])
    return f"{coverage} ({start:%d.%m.%Y}\u2013{end:%d.%m.%Y})"


def format_amount(amount: str, currency: str) -> str:
    """Render ``50.00`` / ``EUR`` as the Latvian ``50,00 €``."""
    if currency != "EUR":
        return f"{amount} {currency}"
    return f"{amount.replace('.', ',')} €"


def _display_fields(fields: Mapping[str, str]) -> dict[str, str]:
    """Add the derived display strings; all inputs are canonical constants."""
    return {
        **fields,
        "issue_date_numeric": format_numeric_date(fields["issue_date"]),
        "due_date_numeric": format_numeric_date(fields["due_date"]),
        "periods": format_periods(fields["coverage"]),
        "total": format_amount(fields["amount"], fields["currency"]),
        "vat_amount_display": format_amount(
            fields["vat_amount"], fields["currency"]
        ),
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


def _validate_font(path: Path) -> None:
    """Require a usable approved font program; a corrupt face is unavailable.

    WeasyPrint falls back to another font when a declared face cannot be used,
    which would silently substitute an unapproved typeface. Every bundled face
    is therefore parsed before rendering, exactly like a missing file.
    """
    from fontTools.ttLib import TTFont

    try:
        font = TTFont(path, recalcTimestamp=False, recalcBBoxes=False)
        # Decompile every table, not only the ones needed for bolding: a table
        # whose directory entry points outside the file is only detected when
        # its bytes are actually read.
        for tag in font.keys():
            if tag != "GlyphOrder":
                font[tag]
    except Exception:
        raise RuntimeError("font_unavailable") from None


def _font_paths() -> tuple[Path, Path]:
    # The bundled DejaVu faces pin the rendered text independently of the host
    # font packages; they are read only and never modified.
    directory = _font_directory()
    paths = tuple(directory / name for name in _FONT_ASSETS)
    if not all(path.is_file() for path in paths):
        raise RuntimeError("font_unavailable")
    for path in paths:
        _validate_font(path)
    return paths[0], paths[1]


def _logo_path() -> Path:
    return _BASE_DIR / _LOGO_ASSET


def _require_logo() -> Path:
    # The approved club asset is the document's only embedded image. A missing
    # file fails closed; there is no network or substitute-asset fallback.
    path = _logo_path()
    if not path.is_file():
        raise RuntimeError("asset_unavailable")
    return path


def _validate_png(data: bytes) -> None:
    """Require a complete, CRC-valid PNG program.

    Pillow's loader can return a partially decoded image for truncated input
    without raising (its tolerance is also exposed as a mutable process-global
    flag), so the container is checked explicitly: every chunk must be complete
    and match its CRC, the IDAT data must form one complete zlib stream, and
    IEND must end the file. Any failure means the approved asset is unusable.
    """
    import zlib

    signature = b"\x89PNG\r\n\x1a\n"
    if not data.startswith(signature):
        raise ValueError("invalid_png")

    offset = len(signature)
    compressed = bytearray()
    saw_idat = False
    while offset < len(data):
        if offset + 8 > len(data):
            raise ValueError("truncated_png")
        length = int.from_bytes(data[offset : offset + 4], "big")
        kind = data[offset + 4 : offset + 8]
        payload_start = offset + 8
        payload_end = payload_start + length
        if payload_end + 4 > len(data):
            raise ValueError("truncated_png")
        payload = data[payload_start:payload_end]
        expected_crc = int.from_bytes(data[payload_end : payload_end + 4], "big")
        if zlib.crc32(kind + payload) & 0xFFFFFFFF != expected_crc:
            raise ValueError("corrupt_png")
        offset = payload_end + 4
        if kind == b"IDAT":
            saw_idat = True
            compressed.extend(payload)
        elif kind == b"IEND":
            if length != 0 or offset != len(data):
                raise ValueError("corrupt_png")
            break
    else:
        raise ValueError("truncated_png")

    if not saw_idat:
        raise ValueError("corrupt_png")
    decompressor = zlib.decompressobj()
    decompressor.decompress(bytes(compressed))
    decompressor.flush()
    if not decompressor.eof or decompressor.unused_data:
        raise ValueError("truncated_png")


def _read_logo() -> bytes:
    """Read and decode the approved logo; an unusable asset is unavailable.

    WeasyPrint catches image-loading errors and draws alt text instead, which
    would return a document without its mandatory image. The asset is validated
    and decoded here first so a corrupt or truncated file fails closed before
    any render.
    """
    from io import BytesIO

    from PIL import Image

    try:
        data = _require_logo().read_bytes()
        _validate_png(data)
        with Image.open(BytesIO(data)) as image:
            if image.format != "PNG" or image.width < 1 or image.height < 1:
                raise ValueError("invalid_logo")
            image.load()
    except Exception:
        raise RuntimeError("asset_unavailable") from None
    return data


class _ExampleAssetFetcher:
    """Serve the approved logo at a fixed URL plus the exact bundled fonts.

    The logo bytes come only from the approved in-repo asset. Every other URL
    is delegated to the exact-allowlist ``AssetFetcher``, so an unknown resource
    still fails closed.
    """

    _fail_on_errors = True

    def __init__(self, assets: AssetFetcher, logo_bytes: bytes):
        self._assets = assets
        self._logo_bytes = logo_bytes

    def __call__(self, url, headers=None):
        if url == _LOGO_URL:
            return URLFetcherResponse(
                url,
                body=self._logo_bytes,
                headers={"Content-Type": "image/png"},
            )
        return self._assets(url)


def _pin_font_timestamps(_document: Any, pdf: Any) -> None:
    """Pin embedded font timestamps so identical input yields identical bytes.

    WeasyPrint hands its PDF writer one ``/Length1`` stream per embedded font
    program. Each program is recompiled with fontTools' timestamp recalculation
    disabled and the fixed clock written into ``head.modified``, so the returned
    bytes no longer depend on the wall clock. The stream shape is coupled to the
    installed renderer (see the constants above); any stream that claims to be
    a font program but cannot be read or recompiled fails closed with
    ``deterministic_render_unavailable`` instead of silently emitting bytes
    whose reproducibility cannot be guaranteed.
    """
    from io import BytesIO

    import pydyf
    from fontTools.ttLib import TTFont

    def unavailable() -> RuntimeError:
        return RuntimeError("deterministic_render_unavailable")

    pinned = 0
    for stream in pdf.objects:
        if not isinstance(stream, pydyf.Stream):
            continue

        tagged = "Length1" in stream.extra
        pieces = stream.stream
        # Image streams carry lazy image objects; a font program is always a
        # byte stream. Skipping the former is not a font-shape shortcut: a
        # program that is not tagged below still fails closed.
        if not tagged and (
            not pieces or not isinstance(pieces[0], (bytes, bytearray))
        ):
            continue

        # A join or type failure is an unexpected writer shape; never skip it.
        try:
            data = b"".join(stream.stream)
        except Exception:
            raise unavailable() from None

        font_program = data[:4] in _FONT_SIGNATURES
        if tagged and not font_program:
            raise unavailable()
        # A font program without the writer's tag would be embedded but never
        # pinned, so every program must be accounted for before returning.
        if font_program and not tagged:
            raise unavailable()
        if not tagged:
            continue

        try:
            font = TTFont(BytesIO(data), recalcTimestamp=False, recalcBBoxes=False)
            font["head"].modified = _PINNED_FONT_TIMESTAMP
            buffer = BytesIO()
            font.save(buffer)
        except Exception:
            raise unavailable() from None

        pinned_font = buffer.getvalue()
        stream.stream = [pinned_font]
        stream.extra["Length1"] = len(pinned_font)
        pinned += 1
    if not pinned:
        raise unavailable()


def render_example_invoice(snapshot: object) -> bytes:
    """Render the approved synthetic example PDF from a frozen snapshot.

    No models, database, mail, logging, network, settings or provider calls.
    The only writes are WeasyPrint's own temporary font files; no document is
    written.
    """
    fields = validate_snapshot(snapshot)
    regular, bold = _font_paths()
    logo_bytes = _read_logo()
    fetcher = _ExampleAssetFetcher(
        AssetFetcher({regular.as_uri(), bold.as_uri()}), logo_bytes
    )
    fonts = FontConfiguration()
    template = _template_engine().get_template("billing/example_invoice.html")
    html = template.render(
        Context(
            {
                "fields": _display_fields(fields),
                "regular_font": regular.as_uri(),
                "bold_font": bold.as_uri(),
                "logo": _LOGO_URL,
            }
        )
    )
    try:
        pdf = HTML(string=html, url_fetcher=fetcher).write_pdf(
            font_config=fonts, finisher=_pin_font_timestamps
        )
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
