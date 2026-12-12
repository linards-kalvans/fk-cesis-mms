"""Developer tests for the offline synthetic invoice example renderer.

Revision 3 of the frozen contract keeps the revision-1 safety posture: the
renderer accepts exactly one approved snapshot, rejects everything else before
any comparison, never renders the guardian sentinel, and writes no document.
The example carries the club's real public requisites and the locked reference
layout; every party, the service and the amounts stay fictional. Dates are
dotted numeric, the period line is the locked ``Periods`` form and the VAT line
is the locked dash/zero presentation accompanied by an unapproved status.

The module intentionally has no CLI and no filesystem-writing surface: it
returns PDF bytes and the caller writes an isolated copy. The tests pin that
removal (no ``main``, no argument parsing, no path or identifier echoed), that
standalone rendering needs no Django settings and opens no ``.env``, and that
the review sample can still be produced through the render API. The frozen
suite in ``tests/acceptance/w2_example`` owns the sandbox, redaction and layout
evidence.
"""

from __future__ import annotations

import hashlib
from io import BytesIO
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from apps.billing import example_invoice
from apps.billing.example_invoice import (
    APPROVED_FIELDS,
    GUARDIAN_PERSONAL_ID_SENTINEL,
    format_amount,
    format_numeric_date,
    format_periods,
    render_approved_example,
    render_example_invoice,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]

EXPECTED_FIELDS = {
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
    "item_code": "PARAUGS-2027-01",
    "vat_rate": "\u2014",
    "vat_amount": "0.00",
    "issue_date": "2026-12-20",
    "due_date": "2027-01-10",
    "amount": "50.00",
    "currency": "EUR",
}

PERIODS_LITERAL = "Periods: 2027-01 (01.01.2027\u201331.01.2027)"
VAT_LITERAL = "PVN likme: \u2014; PVN summa: 0,00 \u20ac"


class _HostileStr(str):
    """A str subtype whose equality must never run on example data."""

    def __eq__(self, other):
        raise AssertionError("hostile value equality was invoked")

    def __ne__(self, other):
        raise AssertionError("hostile value inequality was invoked")

    __hash__ = str.__hash__


class _HostileDict(dict):
    """A dict subtype whose container protocol must never be reached."""

    def __len__(self):
        raise AssertionError("hostile mapping length was invoked")

    def __getitem__(self, key):
        raise AssertionError("hostile mapping lookup was invoked")


def _snapshot(**overrides: object) -> dict[str, dict[str, object]]:
    fields: dict[str, object] = dict(EXPECTED_FIELDS)
    fields["guardian_personal_id"] = GUARDIAN_PERSONAL_ID_SENTINEL
    fields.update(overrides)
    return {"fields": fields}


def _normalized_text(pdf: bytes) -> str:
    import pymupdf

    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        text = " ".join(page.get_text() for page in document)
    return " ".join(text.split())


def _compact(value: str) -> str:
    return re.sub(r"\s+", "", value)


def _clean_env(tmp_path: Path) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key != "DJANGO_SETTINGS_MODULE"
    }
    env["TMPDIR"] = str(tmp_path)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _png_with_half_raster(source: bytes) -> bytes:
    """Rebuild a PNG whose IDAT carries only half the raster scanlines.

    Chunk CRCs, zlib EOF and IEND all stay valid; only the pixel data is
    incomplete, which is exactly what a tolerant decoder can accept.
    """
    signature = b"\x89PNG\r\n\x1a\n"
    assert source.startswith(signature)
    chunks = []
    offset = len(signature)
    while offset < len(source):
        length = struct.unpack_from(">I", source, offset)[0]
        kind = source[offset + 4 : offset + 8]
        payload = source[offset + 8 : offset + 8 + length]
        chunks.append((kind, payload))
        offset += 12 + length

    raster = zlib.decompress(b"".join(data for tag, data in chunks if tag == b"IDAT"))
    compressed = zlib.compress(raster[: len(raster) // 2])
    rebuilt = bytearray(signature)
    for kind, payload in chunks:
        if kind in (b"IDAT", b"IEND"):
            continue
        rebuilt += struct.pack(">I", len(payload)) + kind + payload
        rebuilt += struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
    rebuilt += struct.pack(">I", len(compressed)) + b"IDAT" + compressed
    rebuilt += struct.pack(">I", zlib.crc32(b"IDAT" + compressed) & 0xFFFFFFFF)
    rebuilt += struct.pack(">I", 0) + b"IEND"
    rebuilt += struct.pack(">I", zlib.crc32(b"IEND") & 0xFFFFFFFF)
    return bytes(rebuilt)


def _approved_font(name: str) -> bytes:
    return (example_invoice._font_directory() / name).read_bytes()


@pytest.fixture(scope="module")
def example_pdf() -> bytes:
    return render_example_invoice(_snapshot())


@pytest.fixture(scope="module")
def example_text(example_pdf) -> str:
    return _normalized_text(example_pdf)


def test_approved_fields_are_the_frozen_example():
    assert dict(APPROVED_FIELDS) == EXPECTED_FIELDS
    assert GUARDIAN_PERSONAL_ID_SENTINEL == "010101-99999"


def test_approved_fields_are_read_only():
    with pytest.raises(TypeError):
        cast(dict[str, str], APPROVED_FIELDS)["amount"] = "999.00"

    assert APPROVED_FIELDS["amount"] == "50.00"


def test_validation_returns_canonical_copies_not_caller_strings():
    snapshot = _snapshot()
    validated = example_invoice.validate_snapshot(snapshot)

    assert validated == EXPECTED_FIELDS
    assert validated is not APPROVED_FIELDS
    snapshot["fields"]["child_name"] = "Izmainīts"
    assert validated["child_name"] == "Rūdis Paraugs"


def test_mutating_a_returned_snapshot_cannot_change_the_example():
    snapshot = example_invoice.approved_snapshot()
    snapshot["fields"]["amount"] = "999.00"

    with pytest.raises(ValueError, match="invalid_snapshot"):
        render_example_invoice(snapshot)

    text = _normalized_text(render_approved_example())
    assert "50,00 €" in text
    assert "999.00" not in text


def test_returns_pdf_bytes(example_pdf):
    assert isinstance(example_pdf, bytes)
    assert example_pdf.startswith(b"%PDF-")


def test_renders_byte_identical_pdfs_regardless_of_wall_clock(monkeypatch):
    """Contract rev 3 line 52: rendering is deterministic for the fixed clock.

    fontTools writes the wall clock into the embedded font ``head`` table by
    default; the renderer pins it to the fixed clock. Two renders under
    different simulated times must therefore return the same bytes.
    """
    import time

    pdfs = []
    for stamp in (1_700_000_000, 1_800_000_000):
        monkeypatch.setattr(time, "time", lambda stamp=stamp: stamp)
        pdfs.append(render_approved_example())

    assert pdfs[0] == pdfs[1]


def test_pinned_font_timestamp_is_the_fixed_clock_in_absolute_terms():
    """Independent of the module: 1904-01-01 to 1970-01-01 is 2 082 844 800 s."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    fixed_clock = datetime(2026, 12, 20, 12, 0, tzinfo=ZoneInfo("Europe/Riga"))
    assert int(fixed_clock.timestamp()) == 1_797_760_800
    assert example_invoice._MAC_EPOCH_OFFSET == 2_082_844_800
    assert example_invoice._PINNED_FONT_TIMESTAMP == 3_880_605_600


def test_embedded_fonts_carry_the_fixed_clock_timestamp():
    """Pins the mechanism, not only the outcome: a silent no-op would drift."""
    import io

    import pymupdf
    from fontTools.ttLib import TTFont

    pdf = render_approved_example()
    stamps = set()
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        for xref in range(1, document.xref_length()):
            if not document.xref_is_stream(xref):
                continue
            if document.xref_get_key(xref, "Length1")[0] != "int":
                continue
            parsed = TTFont(
                io.BytesIO(document.xref_stream(xref)), recalcTimestamp=False
            )
            stamps.add(parsed["head"].modified)

    assert stamps == {example_invoice._PINNED_FONT_TIMESTAMP} == {3_880_605_600}


def test_font_pinning_fails_closed_without_embedded_fonts():
    class _Pdf:
        objects = []

    with pytest.raises(RuntimeError, match="deterministic_render_unavailable"):
        example_invoice._pin_font_timestamps(None, _Pdf())


def test_font_pinning_fails_closed_for_an_unrecognised_length1_stream():
    """A skippable bad stream would leave a silently non-reproducible PDF."""
    import pydyf

    font_program = _approved_font("DejaVuSans.ttf")
    recognised = pydyf.Stream(
        [font_program],
        pydyf.Dictionary({"Length1": len(font_program)}),
        compress=False,
    )
    unrecognised = pydyf.Stream(
        [b"not a font program"],
        pydyf.Dictionary({"Length1": 18}),
        compress=False,
    )

    with pytest.raises(RuntimeError, match="deterministic_render_unavailable"):
        example_invoice._pin_font_timestamps(
            None, SimpleNamespace(objects=[unrecognised, recognised])
        )


def test_font_pinning_fails_closed_for_a_font_program_without_length1():
    """A writer that drops the tag must not leave one program unpinned."""
    import pydyf

    program = _approved_font("DejaVuSans.ttf")
    tagged = pydyf.Stream(
        [program], pydyf.Dictionary({"Length1": len(program)}), compress=False
    )
    untagged = pydyf.Stream([program], pydyf.Dictionary({}), compress=False)

    with pytest.raises(RuntimeError, match="deterministic_render_unavailable"):
        example_invoice._pin_font_timestamps(
            None, SimpleNamespace(objects=[tagged, untagged])
        )


def test_font_pinning_maps_join_type_errors_to_a_deterministic_error():
    import pydyf

    stream = pydyf.Stream(
        ["text pieces cannot be joined into a font"],
        pydyf.Dictionary({"Length1": 39}),
        compress=False,
    )

    with pytest.raises(RuntimeError, match="deterministic_render_unavailable"):
        example_invoice._pin_font_timestamps(None, SimpleNamespace(objects=[stream]))


def test_font_pinning_maps_font_parse_errors_to_a_deterministic_error():
    import pydyf

    stream = pydyf.Stream(
        [b"\x00\x01\x00\x00garbage"],
        pydyf.Dictionary({"Length1": 11}),
        compress=False,
    )

    with pytest.raises(RuntimeError, match="deterministic_render_unavailable"):
        example_invoice._pin_font_timestamps(None, SimpleNamespace(objects=[stream]))


def test_render_is_identical_across_checkout_paths_and_hash_seeds(tmp_path):
    """WeasyPrint names image resources after the URL; the path must not leak."""
    roots = []
    for name in ("checkout-a", "checkout-b-with-a-longer-name"):
        target = tmp_path / name
        for sub in ("apps", "templates", "static"):
            shutil.copytree(
                PROJECT_ROOT / sub,
                target / sub,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        roots.append(target)

    renders = []
    for root, seed in zip(roots, ("1", "2")):
        tempdir = tmp_path / f"tmp-{seed}"
        tempdir.mkdir()
        output = tmp_path / f"render-{seed}.pdf"
        env = _clean_env(tempdir)
        env["PYTHONHASHSEED"] = seed
        env["PYTHONPATH"] = str(root)
        script = (
            "from apps.billing.example_invoice import render_approved_example\n"
            f"open({str(output)!r}, 'wb').write(render_approved_example())\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(root),
            capture_output=True,
            text=True,
            env=env,
            timeout=180,
        )
        assert result.returncode == 0, result.stderr
        # The renderer returns bytes; it must not drop a document in TMPDIR.
        assert not list(tempdir.rglob("*.pdf"))
        assert not list(tempdir.rglob("*.html"))
        renders.append(output.read_bytes())

    assert renders[0] == renders[1]


def test_renders_the_public_club_requisites(example_text):
    compact = _compact(example_text)
    for marker in (
        "Biedrība",
        "Futbola Klubs CĒSIS",
        "Jāņa Poruka iela 8",
        "Cēsis",
        "Cēsu novads",
        "LV-4101",
    ):
        assert marker in example_text, marker
    for marker in (
        "40008324940",
        "AS Swedbank",
        "HABALV22",
        "LV79HABA0551054670511",
        "fkcesis@gmail.com",
        "+371 26100933",
        "www.fkcesis.lv",
    ):
        assert _compact(marker) in compact, marker


def test_renders_fictional_parties_and_service(example_text):
    for marker in (
        "Līga Parauga",
        "Rūdis Paraugs",
        "020202-88888",
        "Fiktīvas futbola nodarbības",
    ):
        assert marker in example_text, marker


def test_parent_personal_id_is_never_rendered(example_text):
    assert GUARDIAN_PERSONAL_ID_SENTINEL not in example_text


def test_renders_numeric_dates_locked_periods_and_amount(example_text):
    compact = _compact(example_text)
    assert "20.12.2026" in compact
    assert "10.01.2027" in compact
    assert _compact(PERIODS_LITERAL) in compact
    assert "50,00 €" in example_text
    # Revision 3 retires the long Latvian form and the coverage glossary.
    assert "gada" not in example_text
    assert "Pārklājuma" not in example_text


def test_renders_the_reference_structure(example_text):
    for label in (
        "RĒĶINS",
        "Rēķina numurs",
        "Rēķina datums",
        "Apmaksas termiņš",
        "Kopējais rēķins",
        "Summa apmaksai",
        "Reģ. Nr.",
        "Konts",
        "Web",
        "E-pasts",
        "Tālrunis",
        "Pozīcija",
        "Apraksts",
        "Vienības cena",
        "Daudzums",
        "Pozīcija kopā",
        "PARAUGS-2027-01",
        "Personas kods",
        "Periods",
        "Kopā",
        "Apmaksāts līdz rēķina izrakstīšanas datumam",
        "Apmaksa ar bankas pārskaitījumu",
        "Saņēmējs",
        "Banka",
        "IBAN",
        "SWIFT/BIC",
    ):
        assert label in example_text, label


def test_payment_reference_names_the_placeholder_number(example_text):
    match = re.search(r"Maksājuma mērķī.{0,200}", example_text)
    assert match
    number = re.search(r"Rēķina numurs\s*:?\s*(\S+)", example_text)
    assert number
    assert number.group(1) == "PARAUGS-0000"
    assert number.group(1) in match.group(0)


def test_marks_example_as_non_issued_without_legal_number_or_approved_vat(
    example_text,
):
    folded = example_text.casefold()
    assert "paraugs" in folded
    assert "nav izrakst" in folded
    assert "nav juridisks numurs" in folded
    assert re.search(r"PVN[^.]{0,160}nav apstiprin", example_text)


def test_locked_vat_line_is_present_and_explicitly_unapproved(example_text):
    assert _compact(VAT_LITERAL) in _compact(example_text)
    match = re.search(r"PVN likme\s*:", example_text)
    assert match
    window = example_text[match.start() : match.start() + 200]
    assert re.search(r"nav apstiprin", window, re.IGNORECASE)


def test_periods_line_carries_non_issued_and_unapproved_status(example_text):
    """Contract rev 3 lines 92-93: neither locked line may stand isolated."""
    match = re.search(r"Periods\s*:", example_text)
    assert match
    window = example_text[match.start() : match.start() + 200]
    assert re.search(r"nav izrakst", window, re.IGNORECASE), window
    assert re.search(r"nav apstiprin", window, re.IGNORECASE), window


def test_vat_line_carries_non_issued_and_unapproved_status(example_text):
    match = re.search(r"PVN likme\s*:", example_text)
    assert match
    window = example_text[match.start() : match.start() + 220]
    assert re.search(r"nav izrakst", window, re.IGNORECASE), window
    assert re.search(r"nav apstiprin", window, re.IGNORECASE), window


def test_no_unapproved_legal_or_officer_claim_appears(example_text):
    assert "valdes priekšsēdētāj" not in example_text.casefold()
    assert "derīgs bez paraksta" not in example_text.casefold()
    for match in re.finditer("Grāmatvedības likums", example_text):
        window = example_text[match.start() : match.end() + 120]
        assert "nav piemēroj" in window.casefold()


def test_only_the_club_email_is_rendered(example_text):
    emails = set(
        re.findall(
            r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", example_text
        )
    )
    assert emails == {"fkcesis@gmail.com"}


def test_guardian_sentinel_key_may_be_omitted():
    pdf = render_example_invoice({"fields": dict(EXPECTED_FIELDS)})
    text = _normalized_text(pdf)

    assert "020202-88888" in text
    assert GUARDIAN_PERSONAL_ID_SENTINEL not in text


@pytest.mark.parametrize(
    ("field", "realistic_value"),
    [
        ("seller_legal_form", "SIA"),
        ("seller_name", "Biedrība Cits Klubs"),
        ("seller_registration_id", "41234567890"),
        ("seller_street", "Brīvības iela 1"),
        ("seller_city", "Rīga"),
        ("seller_municipality", "Rīgas novads"),
        ("seller_postcode", "LV-1050"),
        ("seller_email", "anna@example.test"),
        ("seller_phone", "+371 20000000"),
        ("seller_web", "www.example.test"),
        ("bank_name", "AS Citadele"),
        ("bank_swift", "RIKOLV2X"),
        ("bank_iban", "LV12UNLA0000000000000"),
        ("invoice_number", "MMS-1000"),
        ("guardian_name", "Anna Bērziņa"),
        ("child_name", "Jānis Bērziņš"),
        ("child_personal_id", "151210-22222"),
        ("service", "Futbola treniņi"),
        ("coverage", "2027-02"),
        ("item_code", "MMS-2027-01"),
        ("vat_rate", "21"),
        ("vat_amount", "8.14"),
        ("issue_date", "2026-12-21"),
        ("due_date", "2027-01-11"),
        ("amount", "75.00"),
        ("currency", "USD"),
    ],
)
def test_rejects_any_non_fixture_value_without_logging(
    field, realistic_value, caplog
):
    caplog.set_level("DEBUG")

    with pytest.raises(ValueError) as excinfo:
        render_example_invoice(_snapshot(**{field: realistic_value}))

    assert str(excinfo.value) == "invalid_snapshot"
    assert realistic_value not in caplog.text


def test_rejects_a_real_guardian_personal_id(caplog):
    caplog.set_level("DEBUG")
    real_id = "111111-11111"

    with pytest.raises(ValueError) as excinfo:
        render_example_invoice(_snapshot(guardian_personal_id=real_id))

    assert str(excinfo.value) == "invalid_snapshot"
    assert real_id not in caplog.text


def test_rejects_an_explicit_none_guardian_id():
    with pytest.raises(ValueError, match="invalid_snapshot"):
        render_example_invoice(_snapshot(guardian_personal_id=None))


@pytest.mark.parametrize("field_value", [None, 50, ["50.00"], ""])
def test_rejects_non_string_or_empty_value(field_value):
    with pytest.raises(ValueError, match="invalid_snapshot"):
        render_example_invoice(_snapshot(amount=field_value))


def test_rejects_a_hostile_str_subtype_before_any_comparison():
    with pytest.raises(ValueError, match="invalid_snapshot"):
        render_example_invoice(_snapshot(child_name=_HostileStr("Rūdis Paraugs")))


def test_rejects_a_hostile_key_subtype_before_any_comparison():
    snapshot = _snapshot()
    # A key with no hash collision, so building the fixture cannot itself
    # compare the hostile key against an existing one.
    snapshot["fields"][_HostileStr("unexpected_key")] = "any value"

    with pytest.raises(ValueError, match="invalid_snapshot"):
        render_example_invoice(snapshot)


def test_rejects_a_hostile_top_level_key_before_any_comparison():
    with pytest.raises(ValueError, match="invalid_snapshot"):
        render_example_invoice({_HostileStr("fields"): dict(EXPECTED_FIELDS)})


def test_rejects_a_hostile_mapping_subtype_without_touching_it():
    with pytest.raises(ValueError, match="invalid_snapshot"):
        render_example_invoice(_HostileDict({"fields": dict(EXPECTED_FIELDS)}))


def test_rejects_a_hostile_fields_mapping_without_touching_it():
    with pytest.raises(ValueError, match="invalid_snapshot"):
        render_example_invoice({"fields": _HostileDict(dict(EXPECTED_FIELDS))})


def test_rejects_a_hostile_guardian_sentinel_subtype_before_comparison():
    with pytest.raises(ValueError, match="invalid_snapshot"):
        render_example_invoice(
            _snapshot(guardian_personal_id=_HostileStr(GUARDIAN_PERSONAL_ID_SENTINEL))
        )


def test_rejects_a_hostile_guardian_id_before_comparison():
    with pytest.raises(ValueError, match="invalid_snapshot"):
        render_example_invoice(
            _snapshot(guardian_personal_id=_HostileStr("111111-11111"))
        )


def test_rejects_extra_field_instead_of_rendering_it():
    snapshot = _snapshot()
    snapshot["fields"]["guardian_email"] = "anna@example.test"

    with pytest.raises(ValueError, match="invalid_snapshot"):
        render_example_invoice(snapshot)


def test_rejects_extra_top_level_key():
    snapshot: dict[str, object] = {"fields": dict(EXPECTED_FIELDS)}
    snapshot["issuer"] = "Real SIA"

    with pytest.raises(ValueError, match="invalid_snapshot"):
        render_example_invoice(snapshot)


@pytest.mark.parametrize("snapshot", [None, {}, {"fields": None}, {"fields": []}, []])
def test_rejects_malformed_snapshot(snapshot):
    with pytest.raises(ValueError, match="invalid_snapshot"):
        render_example_invoice(snapshot)


@pytest.mark.parametrize(
    ("iso_date", "expected"),
    [
        ("2026-12-20", "20.12.2026"),
        ("2027-01-10", "10.01.2027"),
        ("2027-03-01", "01.03.2027"),
    ],
)
def test_formats_numeric_latvian_dates(iso_date, expected):
    assert format_numeric_date(iso_date) == expected


def test_rejects_a_malformed_numeric_date():
    with pytest.raises(ValueError):
        format_numeric_date("2026-13-01")


def test_formats_the_locked_periods_value():
    assert "Periods: " + format_periods("2027-01") == PERIODS_LITERAL
    assert format_periods("2027-02") == "2027-02 (01.02.2027\u201328.02.2027)"


def test_formats_the_amount_in_latvian_style():
    assert format_amount("50.00", "EUR") == "50,00 €"
    assert format_amount("50.00", "USD") == "50.00 USD"


def test_expands_missing_fonts_to_an_explicit_error(monkeypatch, tmp_path):
    monkeypatch.setattr(example_invoice, "_font_directory", lambda: tmp_path)

    with pytest.raises(RuntimeError, match="font_unavailable"):
        render_approved_example()


def test_structurally_damaged_bold_font_fails_closed(monkeypatch, tmp_path):
    """A table directory pointing outside the file must not fall back to regular."""
    (tmp_path / "DejaVuSans.ttf").write_bytes(_approved_font("DejaVuSans.ttf"))
    damaged = bytearray(_approved_font("DejaVuSans-Bold.ttf"))
    table_count = struct.unpack_from(">H", damaged, 4)[0]
    for index in range(table_count):
        record = 12 + index * 16
        if damaged[record : record + 4] == b"hhea":
            struct.pack_into(">II", damaged, record + 8, len(damaged) + 4096, 36)
            break
    else:
        pytest.fail("the bundled bold font has no hhea table")
    (tmp_path / "DejaVuSans-Bold.ttf").write_bytes(damaged)
    monkeypatch.setattr(example_invoice, "_font_directory", lambda: tmp_path)

    with pytest.raises(RuntimeError, match="font_unavailable"):
        render_approved_example()


def test_invalid_bundled_font_fails_closed(monkeypatch, tmp_path):
    """A corrupt approved face must not let WeasyPrint substitute another font."""
    (tmp_path / "DejaVuSans.ttf").write_bytes(_approved_font("DejaVuSans.ttf"))
    (tmp_path / "DejaVuSans-Bold.ttf").write_bytes(b"not-a-font")
    monkeypatch.setattr(example_invoice, "_font_directory", lambda: tmp_path)

    with pytest.raises(RuntimeError, match="font_unavailable"):
        render_approved_example()


def test_font_digest_pins_match_the_exact_approved_assets():
    assert dict(example_invoice._FONT_SHA256) == {
        "DejaVuSans.ttf": (
            "ae7b7855e115a5966d8b1b3f80f254ccc117ec86f9965e202ee2940453837280"
        ),
        "DejaVuSans-Bold.ttf": (
            "5c1247acef7f2b8522a31742c76d6adcb5569bacc0be7ceaa4dc39dd252ce895"
        ),
    }
    for name, digest in example_invoice._FONT_SHA256.items():
        assert hashlib.sha256(_approved_font(name)).hexdigest() == digest
    regular, bold = example_invoice._font_bytes()
    assert regular == _approved_font("DejaVuSans.ttf")
    assert bold == _approved_font("DejaVuSans-Bold.ttf")


def test_substituted_valid_bold_font_fails_closed(monkeypatch, tmp_path):
    """A structurally valid but unapproved face must not take the bold slot."""
    (tmp_path / "DejaVuSans.ttf").write_bytes(_approved_font("DejaVuSans.ttf"))
    (tmp_path / "DejaVuSans-Bold.ttf").write_bytes(
        _approved_font("DejaVuSansMono-Bold.ttf")
    )
    monkeypatch.setattr(example_invoice, "_font_directory", lambda: tmp_path)

    with pytest.raises(RuntimeError, match="font_unavailable"):
        render_approved_example()


def test_modified_but_valid_bold_font_fails_closed(monkeypatch, tmp_path):
    """A recompiled, still-valid bold face differs from the pinned bytes."""
    from fontTools.ttLib import TTFont

    modified = TTFont(
        BytesIO(_approved_font("DejaVuSans-Bold.ttf")), recalcTimestamp=False
    )
    modified["head"].modified += 1
    buffer = BytesIO()
    modified.save(buffer)
    (tmp_path / "DejaVuSans.ttf").write_bytes(_approved_font("DejaVuSans.ttf"))
    (tmp_path / "DejaVuSans-Bold.ttf").write_bytes(buffer.getvalue())
    monkeypatch.setattr(example_invoice, "_font_directory", lambda: tmp_path)

    with pytest.raises(RuntimeError, match="font_unavailable"):
        render_approved_example()


def test_render_uses_the_validated_font_bytes_after_the_source_is_removed(
    monkeypatch, tmp_path
):
    """No second path read between the digest check and the render."""
    (tmp_path / "DejaVuSans.ttf").write_bytes(_approved_font("DejaVuSans.ttf"))
    (tmp_path / "DejaVuSans-Bold.ttf").write_bytes(
        _approved_font("DejaVuSans-Bold.ttf")
    )
    monkeypatch.setattr(example_invoice, "_font_directory", lambda: tmp_path)
    real_read = example_invoice._read_font

    def read_then_remove(directory, name):
        data = real_read(directory, name)
        (directory / name).unlink()
        return data

    monkeypatch.setattr(example_invoice, "_read_font", read_then_remove)

    pdf = render_approved_example()

    assert pdf.startswith(b"%PDF-")
    assert not list(tmp_path.iterdir())


def test_example_asset_fetcher_rejects_unknown_urls():
    from weasyprint.urls import FatalURLFetchingError

    fetcher = example_invoice._ExampleAssetFetcher({})

    with pytest.raises(FatalURLFetchingError):
        fetcher("file:///etc/passwd")


def test_logo_digest_pin_matches_the_exact_approved_asset():
    approved = example_invoice._logo_path().read_bytes()

    assert example_invoice._LOGO_SHA256 == (
        "aeb1a361a28615d7dc0df0eb83377c881e8a62f8b75efc3745eef4ae0abe8244"
    )
    assert hashlib.sha256(approved).hexdigest() == example_invoice._LOGO_SHA256
    assert example_invoice._read_logo() == approved


def test_valid_container_with_a_short_raster_fails_closed(monkeypatch, tmp_path):
    """CRCs, zlib EOF and IEND can all be valid while the raster is incomplete."""
    approved = example_invoice._logo_path().read_bytes()
    damaged = tmp_path / "fk-cesis-logo.png"
    damaged.write_bytes(_png_with_half_raster(approved))
    monkeypatch.setattr(example_invoice, "_logo_path", lambda: damaged)

    with pytest.raises(RuntimeError, match="asset_unavailable"):
        render_approved_example()


def test_a_different_valid_png_fails_closed(monkeypatch, tmp_path):
    """Only the exact approved crest is accepted, not merely a valid image."""
    substitute = tmp_path / "fk-cesis-logo.png"
    substitute.write_bytes((PROJECT_ROOT / "static/img/favicon.png").read_bytes())
    monkeypatch.setattr(example_invoice, "_logo_path", lambda: substitute)

    with pytest.raises(RuntimeError, match="asset_unavailable"):
        render_approved_example()


def test_oversized_logo_fails_closed(monkeypatch, tmp_path):
    oversized = tmp_path / "fk-cesis-logo.png"
    oversized.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 4096)
    monkeypatch.setattr(example_invoice, "_logo_path", lambda: oversized)
    monkeypatch.setattr(example_invoice, "_MAX_LOGO_BYTES", 1024)

    with pytest.raises(RuntimeError, match="asset_unavailable"):
        render_approved_example()


def test_truncated_logo_fails_closed(monkeypatch, tmp_path):
    """A PNG cut inside IDAT must not render a partial crest."""
    approved = example_invoice._logo_path().read_bytes()
    truncated = tmp_path / "fk-cesis-logo.png"
    truncated.write_bytes(approved[: len(approved) // 2])
    monkeypatch.setattr(example_invoice, "_logo_path", lambda: truncated)

    with pytest.raises(RuntimeError, match="asset_unavailable"):
        render_approved_example()


def test_logo_with_a_corrupt_idat_crc_fails_closed(monkeypatch, tmp_path):
    """A chunk CRC mismatch is corruption even when Pillow can decode it."""
    damaged = bytearray(example_invoice._logo_path().read_bytes())
    offset = 8
    while offset + 12 <= len(damaged):
        length = struct.unpack_from(">I", damaged, offset)[0]
        if damaged[offset + 4 : offset + 8] == b"IDAT":
            damaged[offset + 8 + length] ^= 1
            break
        offset += 12 + length
    else:
        pytest.fail("the approved logo has no IDAT chunk")
    corrupt = tmp_path / "fk-cesis-logo.png"
    corrupt.write_bytes(damaged)
    monkeypatch.setattr(example_invoice, "_logo_path", lambda: corrupt)

    with pytest.raises(RuntimeError, match="asset_unavailable"):
        render_approved_example()


def test_corrupt_logo_fails_closed(monkeypatch, tmp_path):
    """Alt text instead of the mandatory image must never become a PDF."""
    corrupt = tmp_path / "fk-cesis-logo.png"
    corrupt.write_bytes(b"not-a-png")
    monkeypatch.setattr(example_invoice, "_logo_path", lambda: corrupt)

    with pytest.raises(RuntimeError, match="asset_unavailable"):
        render_approved_example()


def test_expands_a_missing_logo_to_an_explicit_error(monkeypatch, tmp_path):
    monkeypatch.setattr(
        example_invoice, "_logo_path", lambda: tmp_path / "fk-cesis-logo.png"
    )

    with pytest.raises(RuntimeError, match="asset_unavailable"):
        render_approved_example()


def test_render_approved_example_needs_no_caller_input():
    pdf = render_approved_example()
    text = _normalized_text(pdf)

    assert pdf.startswith(b"%PDF-")
    assert "50,00 €" in text
    assert GUARDIAN_PERSONAL_ID_SENTINEL not in text


def test_module_exposes_no_filesystem_writing_entry_point():
    """Regression W2-REEVAL-01/02: the optional CLI surface must stay removed."""
    for name in (
        "main",
        "_create_confined_file",
        "_open_directory_nofollow",
        "_UnsafeOutputPath",
    ):
        assert not hasattr(example_invoice, name), name

    source = Path(example_invoice.__file__).read_text(encoding="utf-8")
    assert "argparse" not in source
    assert "--output" not in source


def test_sample_can_be_generated_from_the_render_api(tmp_path):
    """The review sample is caller-written; no CLI or new API is required."""
    target = tmp_path / "sample.pdf"

    target.write_bytes(render_approved_example())

    assert target.read_bytes().startswith(b"%PDF-")
    assert sorted(path.name for path in tmp_path.iterdir()) == ["sample.pdf"]


def test_rendering_writes_no_document_artifact(monkeypatch, tmp_path):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setenv("TMPDIR", str(tmp_path))

    pdf = render_example_invoice(_snapshot())

    assert pdf.startswith(b"%PDF-")
    assert not list(tmp_path.rglob("*.pdf"))
    assert not list(tmp_path.rglob("*.html"))


def test_module_entry_point_never_echoes_arguments_or_writes(tmp_path):
    """Regression W2-REEVAL-02: no argv inspection, so identifiers cannot echo."""
    target = tmp_path / f"{GUARDIAN_PERSONAL_ID_SENTINEL}.pdf"

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "apps.billing.example_invoice",
            "--output",
            str(target),
            GUARDIAN_PERSONAL_ID_SENTINEL,
        ],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        env=_clean_env(tmp_path),
        timeout=180,
    )

    assert result.returncode == 2
    assert result.stdout == ""
    assert GUARDIAN_PERSONAL_ID_SENTINEL not in result.stdout
    assert GUARDIAN_PERSONAL_ID_SENTINEL not in result.stderr
    assert "no command-line interface" in result.stderr
    assert not target.exists()


def test_api_works_without_settings_and_never_opens_dotenv(tmp_path):
    """Regression W2-EVAL-02: standalone rendering never touches ``.env``.

    A subprocess with no ``DJANGO_SETTINGS_MODULE`` installs an audit hook that
    rejects any ``open`` of a ``.env`` file, then renders and writes the sample
    through the public API. Any future return to Django settings would import
    the settings module, call ``load_dotenv`` and fail this test.
    """
    script = textwrap.dedent(
        """
        import os
        import sys

        def audit(event, args):
            if event == "open":
                path = args[0]
                try:
                    name = os.path.basename(os.fsdecode(path))
                except TypeError:
                    return
                if name == ".env":
                    raise RuntimeError("dotenv-open")

        sys.addaudithook(audit)

        import django.conf

        from apps.billing.example_invoice import render_approved_example

        assert django.conf.settings.configured is False

        pdf = render_approved_example()
        assert pdf.startswith(b"%PDF-")

        target = os.path.join(os.environ["TMPDIR"], "audited-example.pdf")
        with open(target, "wb") as handle:
            handle.write(pdf)
        """
    )

    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(PROJECT_ROOT),
        capture_output=True,
        text=True,
        env=_clean_env(tmp_path),
        timeout=180,
    )

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "audited-example.pdf").read_bytes().startswith(b"%PDF-")
