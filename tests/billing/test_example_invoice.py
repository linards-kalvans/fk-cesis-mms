"""Developer tests for the offline synthetic invoice example renderer.

Revision 2 of the frozen contract keeps the revision-1 safety posture: the
renderer accepts exactly one approved snapshot, rejects everything else before
any comparison, never renders the guardian sentinel, and writes no document.
The example carries the club's real public requisites and an Invoice Ninja-like
layout; every party, the service and the amounts stay fictional.

The module intentionally has no CLI and no filesystem-writing surface: it
returns PDF bytes and the caller writes an isolated copy. The tests pin that
removal (no ``main``, no argument parsing, no path or identifier echoed), that
standalone rendering needs no Django settings and opens no ``.env``, and that
the review sample can still be produced through the render API. The frozen
suite in ``tests/acceptance/w2_example`` owns the sandbox, redaction and layout
evidence.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from typing import cast

import pytest

from apps.billing import example_invoice
from apps.billing.example_invoice import (
    APPROVED_FIELDS,
    GUARDIAN_PERSONAL_ID_SENTINEL,
    format_amount,
    format_latvian_date,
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
    "coverage": "janvāris 2027",
    "issue_date": "2026-12-20",
    "due_date": "2027-01-10",
    "amount": "50.00",
    "currency": "EUR",
}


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


def test_renders_fixed_long_dates_coverage_and_amount(example_text):
    assert "2026. gada 20. decembrī" in example_text
    assert "2027. gada 10. janvārī" in example_text
    assert "janvāris 2027" in example_text
    assert "50,00 €" in example_text
    assert "2027-01" not in example_text


def test_renders_the_ninja_structure(example_text):
    for label in (
        "RĒĶINS",
        "Rēķina numurs",
        "Rēķina datums",
        "Apmaksas termiņš",
        "Kopējais rēķins",
        "Kopā",
        "Pozīcija",
        "Apraksts",
        "Vienības cena",
        "Daudzums",
        "Pozīcija kopā",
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
        ("2026-12-20", "2026. gada 20. decembrī"),
        ("2027-01-10", "2027. gada 10. janvārī"),
        ("2027-03-01", "2027. gada 1. martā"),
    ],
)
def test_formats_long_latvian_dates(iso_date, expected):
    assert format_latvian_date(iso_date) == expected


def test_rejects_a_malformed_long_date():
    with pytest.raises(ValueError):
        format_latvian_date("2026-13-01")


def test_formats_the_amount_in_latvian_style():
    assert format_amount("50.00", "EUR") == "50,00 €"
    assert format_amount("50.00", "USD") == "50.00 USD"


def test_expands_missing_fonts_to_an_explicit_error(monkeypatch, tmp_path):
    monkeypatch.setattr(example_invoice, "_font_directory", lambda: tmp_path)

    with pytest.raises(RuntimeError, match="font_unavailable"):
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
