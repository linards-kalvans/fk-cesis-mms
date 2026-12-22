"""Offline synthetic invoice acceptance for contract revision 3.

Public interface under test: ``apps.billing.example_invoice``.

* ``render_approved_example()`` renders the one approved example without any
  caller data.
* ``render_example_invoice(approved_snapshot())`` renders the same example from
  the module's own frozen snapshot.

Both return PDF bytes. The suite never supplies caller-invented seller, party or
amount values, never touches a database, and blocks every external boundary
(socket, HTTP, mail, background jobs, providers) for the whole render.

Revision 3 supersedes revision 2's date, period and VAT presentation and locks
the user-supplied v3 visual reference (club logo, header/meta/line-item/totals/
payment structure). The locked reference PDF and its archives are not stored in
this repository and are never read here.
"""

import builtins
import io
import os
import re
import socket
import struct
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pymupdf
import pytest

MONTHS = {
    "janvār": 1,
    "februār": 2,
    "mart": 3,
    "aprīl": 4,
    "maij": 5,
    "jūnij": 6,
    "jūlij": 7,
    "august": 8,
    "septembr": 9,
    "oktobr": 10,
    "novembr": 11,
    "decembr": 12,
}

_MONTH = "(?:" + "|".join(MONTHS) + ")"
_MONTH_GROUP = "(" + "|".join(MONTHS) + ")"
DATE_LONG = re.compile(
    r"\b(\d{1,2})\.\s*" + _MONTH_GROUP + r"\w*\s+(20\d\d)\b",
    re.IGNORECASE,
)
DATE_LEADING = re.compile(
    r"\b(20\d\d)\.\s*gada\s+(\d{1,2})\.\s*" + _MONTH_GROUP + r"\w*",
    re.IGNORECASE,
)
DATE_ISO = re.compile(r"\b(20\d\d)-(\d{2})-(\d{2})\b")
DATE_DOTTED = re.compile(r"\b(\d{1,2})\.(\d{2})\.(20\d\d)\b")
MONTH_YEAR_LEADING = re.compile(
    r"\b(20\d\d)\.\s*gada\s+" + _MONTH_GROUP + r"\w*", re.IGNORECASE
)
MONTH_YEAR_TRAILING = re.compile(
    r"\b" + _MONTH_GROUP + r"\w*\s+(20\d\d)\b", re.IGNORECASE
)
PERIODS = re.compile(r"Periods\s*:", re.IGNORECASE)
VAT_LINE = re.compile(r"PVN likme\s*:", re.IGNORECASE)

AMOUNT = re.compile(
    r"(?:€|EUR)\s*50[.,]00|50[.,]00\s*(?:€|EUR)", re.IGNORECASE
)
PLACEHOLDER_NUMBER = re.compile(
    r"paraug|sample|placeholder|nav|x{2,}|0{3,}", re.IGNORECASE
)

# Only these identity shapes may appear: the approved club e-mail and the
# approved child personal ID. Everything else is rejected as leaked identity.
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PERSONAL_ID = re.compile(r"\b\d{6}-\d{5}\b")

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _compact(value: str) -> str:
    return re.sub(r"\s+", "", value)


def _inspect(pdf: bytes) -> tuple[tuple[str, ...], tuple[tuple[int, int], ...]]:
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        pages = [" ".join(page.get_text().split()) for page in document]
        images: list[tuple[int, int]] = []
        for page in document:
            for image in page.get_images(full=True):
                info = document.extract_image(image[0])
                images.append((int(info["width"]), int(info["height"])))
    assert pages, "rendered PDF has no pages"
    return tuple(pages), tuple(images)


def _png_dimensions(path: Path) -> tuple[int, int]:
    """Read the IHDR size of the approved asset; no image library needed."""
    header = path.read_bytes()[:24]
    assert header[:8] == PNG_SIGNATURE, path
    width, height = struct.unpack(">II", header[16:24])
    return width, height


def _long_dates(text: str) -> set[tuple[int, int, int]]:
    dates = set()
    for day, stem, year in DATE_LONG.findall(text):
        dates.add((int(year), MONTHS[stem.lower()], int(day)))
    for year, day, stem in DATE_LEADING.findall(text):
        dates.add((int(year), MONTHS[stem.lower()], int(day)))
    return dates


def _dotted_dates(text: str) -> set[tuple[int, int, int]]:
    return {(int(year), int(month), int(day))
            for day, month, year in DATE_DOTTED.findall(text)}


def _all_dates(text: str) -> set[tuple[int, int, int]]:
    dates = _long_dates(text)
    for year, month, day in DATE_ISO.findall(text):
        dates.add((int(year), int(month), int(day)))
    dates.update(_dotted_dates(text))
    return dates


def _month_years(text: str) -> set[tuple[int, int]]:
    pairs = {(year, month) for year, month, _ in _all_dates(text)}
    for year, stem in MONTH_YEAR_LEADING.findall(text):
        pairs.add((int(year), MONTHS[stem.lower()]))
    for stem, year in MONTH_YEAR_TRAILING.findall(text):
        pairs.add((int(year), MONTHS[stem.lower()]))
    return pairs


def _invoice_number(text: str) -> str:
    match = re.search(r"Rēķina numurs\s*:?\s*(\S+)", text)
    assert match, "the invoice number row is missing"
    return match.group(1)


def _assert_negated(text: str, phrase: str) -> None:
    for match in re.finditer(re.escape(phrase), text, re.IGNORECASE):
        window = text[max(0, match.start() - 400): match.end() + 400]
        assert re.search(
            r"neattiecas|nav piemēroj|nav spēkā|paraug|nav izrakst|"
            r"neizmantot|nav saistoš",
            window,
            re.IGNORECASE,
        ), f"unqualified legal-validity wording: {window!r}"


@contextmanager
def _offline_render(monkeypatch, root):
    from apps.integrations import invoice_platform

    def forbidden(*args, **kwargs):
        pytest.fail("offline renderer attempted an external side effect")

    # pytest-django denies database access unless a test asks for it; this
    # module never asks. Everything else is blocked at its boundary.
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr("requests.sessions.Session.request", forbidden)
    monkeypatch.setattr("django.core.mail.send_mail", forbidden)
    monkeypatch.setattr("django.core.mail.get_connection", forbidden)
    monkeypatch.setattr("django_q.tasks.async_task", forbidden)
    for name in (
        "ensure_product",
        "ensure_client",
        "create_invoice",
        "fetch_invoice_payment",
        "email_invoice",
        "archive_invoice",
        "cancel_invoice",
        "create_credit_note",
        "apply_credit_to_invoice",
    ):
        monkeypatch.setattr(invoice_platform, name, forbidden)

    # Guard Python-level file opens during rendering only; reads stay open.
    real_builtin_open = builtins.open
    real_io_open = io.open
    real_os_open = os.open

    def check_path(path):
        if isinstance(path, int):
            pytest.fail("renderer attempted a write through an open descriptor")
        resolved = Path(os.fsdecode(path)).resolve()
        if not resolved.is_relative_to(root):
            pytest.fail("renderer attempted a file write outside its temp directory")

    def checked_open(original, file, mode="r", *args, **kwargs):
        if any(flag in mode for flag in "wax+"):
            check_path(file)
        return original(file, mode, *args, **kwargs)

    def checked_os_open(path, flags, *args, **kwargs):
        writing = flags & (
            os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
        )
        if writing:
            if kwargs.get("dir_fd") is not None:
                pytest.fail("renderer attempted a directory-relative write")
            check_path(path)
        return real_os_open(path, flags, *args, **kwargs)

    monkeypatch.setenv("TMPDIR", str(root))
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    instant = datetime(2026, 12, 20, 12, 0, tzinfo=ZoneInfo("Europe/Riga"))
    with (
        patch("django.utils.timezone.now", return_value=instant),
        patch(
            "builtins.open",
            side_effect=lambda *a, **kw: checked_open(real_builtin_open, *a, **kw),
        ),
        patch(
            "io.open",
            side_effect=lambda *a, **kw: checked_open(real_io_open, *a, **kw),
        ),
        patch("os.open", side_effect=checked_os_open),
    ):
        yield


@dataclass(frozen=True)
class RenderedInvoice:
    pdf: bytes
    pages: tuple[str, ...]
    images: tuple[tuple[int, int], ...]
    text: str


@pytest.fixture(scope="module")
def rendered():
    from apps.billing.example_invoice import approved_snapshot, render_example_invoice

    # WeasyPrint stages fonts in its temp directory. Remove that directory and
    # restore the guards before sharing the immutable output with any test.
    with tempfile.TemporaryDirectory() as directory:
        with pytest.MonkeyPatch.context() as monkeypatch, _offline_render(
            monkeypatch, Path(directory).resolve()
        ):
            pdf = render_example_invoice(approved_snapshot())

    assert isinstance(pdf, bytes)
    pages, images = _inspect(pdf)
    return RenderedInvoice(pdf, pages, images, " ".join(pages))


@pytest.fixture
def guarded_render(invoice_snapshot, monkeypatch, tmp_path, caplog):
    from apps.billing.example_invoice import render_approved_example, render_example_invoice

    with _offline_render(monkeypatch, tmp_path.resolve()), caplog.at_level("DEBUG"):
        pdf = render_example_invoice(invoice_snapshot)
        pdf_no_arg = render_approved_example()

    assert isinstance(pdf, bytes)
    assert isinstance(pdf_no_arg, bytes)
    return SimpleNamespace(
        pdf=pdf,
        pdf_no_arg=pdf_no_arg,
        log=caplog.text,
        root=tmp_path,
    )


# EXAMPLE-01 -----------------------------------------------------------------


def test_renders_offline_pdf_bytes(guarded_render):
    assert isinstance(guarded_render.pdf, bytes)
    assert guarded_render.pdf.startswith(b"%PDF-")
    pages, _ = _inspect(guarded_render.pdf)
    assert len(pages) >= 1


def test_snapshot_boundary_and_no_argument_entry_point_agree(guarded_render):
    pages, _ = _inspect(guarded_render.pdf)
    pages_no_arg, _ = _inspect(guarded_render.pdf_no_arg)
    assert " ".join(pages_no_arg) == " ".join(pages)
    assert guarded_render.pdf_no_arg == guarded_render.pdf


# EXAMPLE-02 -----------------------------------------------------------------


def test_seller_header_shows_the_real_club_identity(rendered, club):
    text = rendered.text
    compact = _compact(text)
    for marker in (
        club["legal_form"],
        club["name"],
        club["street"],
        club["city"],
        club["municipality"],
        club["postcode"],
    ):
        assert marker in text, marker
    for marker in (
        club["registration_id"],
        club["bank"],
        club["swift"],
        club["iban"],
        club["email"],
        club["phone"],
    ):
        assert _compact(marker) in compact, marker
    # The domain alone is enough; "www." is presentation, not identity.
    assert "fkcesis.lv" in compact


def test_no_fictional_seller_or_bank_remains(rendered):
    for marker in (
        "Izdomāts",
        "Parauga banka",
        "LV00TEST",
        "00000000001",
    ):
        assert marker not in rendered.text, marker


def test_club_requisites_match_the_canonical_agreement_template(club):
    root = Path(__file__).resolve().parents[3]
    html = (root / "templates/agreements/pdf/v1_2026_11.html").read_text(
        encoding="utf-8"
    )
    compact = _compact(html)
    for marker in (
        club["name"],
        club["registration_id"],
        club["street"],
        club["municipality"],
        club["postcode"],
        club["bank"],
        club["swift"],
        club["iban"],
        club["email"],
    ):
        assert _compact(marker) in compact, marker


# EXAMPLE-03 -----------------------------------------------------------------


def test_guardian_and_child_are_fictional_and_parent_id_is_redacted(
    rendered, synthetic
):
    text = rendered.text
    assert synthetic["guardian_name"] in text
    assert synthetic["child_name"] in text
    assert synthetic["child_personal_id"] in text
    assert synthetic["guardian_personal_id"] not in text


def test_only_approved_identities_and_accounts_appear(rendered, club, synthetic):
    text = rendered.text
    emails = set(EMAIL.findall(text))
    assert emails <= {club["email"]}, emails
    personal_ids = set(PERSONAL_ID.findall(text))
    assert personal_ids == {synthetic["child_personal_id"]}, personal_ids
    # The supplied reference is a customer invoice and carries a signatory
    # block; a synthetic example must not reproduce an officer identity.
    assert "valdes priekšsēdētāj" not in text.casefold()


# EXAMPLE-04 -----------------------------------------------------------------


def test_dates_are_numeric_and_due_on_the_tenth(rendered, reference):
    text = rendered.text
    assert reference["issue_date_numeric"] in text
    assert reference["due_date_numeric"] in text
    dotted = _dotted_dates(text)
    assert (2026, 12, 20) in dotted
    assert (2027, 1, 10) in dotted
    # Revision 3 retires the long Latvian date form; keeping both would let a
    # stale value coexist with the locked numeric one.
    assert _long_dates(text) == set(), sorted(_long_dates(text))


def test_periods_line_names_january_2027_and_no_other_2027_month(
    rendered, reference
):
    text = rendered.text
    compact = _compact(text)
    assert _compact(reference["periods"]) in compact, (
        "the exact locked Periods line is missing"
    )
    assert "Pārklājuma" not in text, "the retired coverage label is still present"
    match = PERIODS.search(text)
    assert match, "the Periods line is missing"
    window = text[match.start(): match.start() + 160]
    assert re.search(r"nav izrakst|paraug", window, re.IGNORECASE), (
        "the Periods line is not accompanied by a non-issued status"
    )
    pairs = {pair for pair in _month_years(text) if pair[0] == 2027}
    assert pairs == {(2027, 1)}, pairs


def test_amount_is_fifty_euro(rendered):
    assert AMOUNT.search(rendered.text), "amount is not 50 EUR"


# EXAMPLE-05 -----------------------------------------------------------------


def test_reference_header_and_meta_block_are_reproduced(
    rendered, synthetic
):
    text = rendered.text
    assert re.search(r"\bRĒĶINS\b", text)
    for label in (
        "Rēķina numurs",
        "Rēķina datums",
        "Apmaksas termiņš",
        "Kopējais rēķins",
        "Summa apmaksai",
    ):
        assert label in text, label
    # Locked v3 issuer block: labelled rows, not an inline contact line.
    for label in ("Reģ. Nr.", "Konts", "Web", "E-pasts", "Tālrunis"):
        assert label in text, label
    assert synthetic["guardian_name"] in text


def test_reference_line_item_table_and_notes_are_reproduced(
    rendered, synthetic, reference
):
    text = rendered.text
    for label in (
        "Pozīcija",
        "Apraksts",
        "Vienības cena",
        "Daudzums",
        "Pozīcija kopā",
    ):
        assert label in text, label
    assert reference["item_code"] in text, "the placeholder line code is missing"
    assert "Personas kods" in text
    assert synthetic["child_personal_id"] in text


def test_reference_totals_and_bank_transfer_block_are_reproduced(rendered):
    text = rendered.text
    assert "Kopā" in text
    assert re.search(
        r"Apmaksāts līdz\s+rēķina\s+izrakstīšanas\s+datumam", text
    )
    for label in ("Apmaksa ar bankas pārskaitījumu", "Saņēmējs", "Banka", "IBAN"):
        assert label.lower() in text.lower(), label
    assert re.search(r"SWIFT\s*/?\s*BIC", text, re.IGNORECASE)


def test_payment_reference_names_the_placeholder_number(rendered):
    match = re.search(
        r"Maksājuma mērķī.{0,200}", rendered.text, re.IGNORECASE
    )
    assert match, "the payment-reference line is missing"
    number = _invoice_number(rendered.text)
    assert number in match.group(0), "the reference does not name the invoice number"
    assert PLACEHOLDER_NUMBER.search(number), number


def test_club_logo_is_embedded_from_the_approved_asset(rendered):
    root = Path(__file__).resolve().parents[3]
    asset = root / "static/img/fk-cesis-logo.png"
    width, height = _png_dimensions(asset)
    assert len(rendered.images) == 1, rendered.images
    embedded_width, embedded_height = rendered.images[0]
    assert embedded_width > 0 and embedded_height > 0
    assert abs(embedded_width / embedded_height - width / height) < 0.01, (
        "the embedded image is not the approved club logo asset"
    )


# EXAMPLE-06 -----------------------------------------------------------------


def test_number_is_a_non_legal_placeholder(rendered):
    text = rendered.text
    number = _invoice_number(text)
    assert PLACEHOLDER_NUMBER.search(number), number
    assert re.search(
        r"nav juridisks|nav juridiska|nav oficiāls|nav oficiāla|"
        r"neoficiāls|neformāls|placeholder",
        text,
        re.IGNORECASE,
    ), "no statement that the number is not legal"
    assert not re.search(r"\bMMS-\d", text)


def test_vat_line_is_exact_and_explicitly_unapproved(rendered, reference):
    text = rendered.text
    compact = _compact(text)
    assert _compact(reference["vat_line"]) in compact, (
        "the exact locked PVN line is missing"
    )
    match = VAT_LINE.search(text)
    assert match, "the PVN rate line is missing"
    window = text[match.start(): match.start() + 200]
    assert re.search(
        r"neapstiprin|nav apstiprin|nesaskaņ|nav saskaņ", window, re.IGNORECASE
    ), "the PVN line is not accompanied by an unapproved status"
    assert not re.search(r"\bMMS-\d", text)


def test_every_page_marks_the_document_as_a_non_issued_sample(rendered):
    for index, page in enumerate(rendered.pages, start=1):
        folded = page.casefold()
        assert "paraug" in folded or "nav izrakst" in folded, index
    assert re.search(r"nav izrakst", rendered.pages[0], re.IGNORECASE)


def test_imported_legal_validity_wording_is_not_left_unqualified(rendered):
    text = rendered.text
    _assert_negated(text, "Grāmatvedības likums")
    _assert_negated(text, "derīgs bez paraksta")


# EXAMPLE-07 -----------------------------------------------------------------


def test_render_writes_no_document_artifact(guarded_render):
    assert not list(Path(guarded_render.root).rglob("*.pdf"))
    assert not list(Path(guarded_render.root).rglob("*.html"))


def test_personal_identifiers_are_not_logged(guarded_render, synthetic):
    for marker in (
        synthetic["child_personal_id"],
        synthetic["guardian_personal_id"],
    ):
        assert marker not in guarded_render.log, marker
