"""D6 local TEST financial register: pure semantics and the staff HTTP surface."""

from __future__ import annotations

import csv
import io
import re
from datetime import date, datetime
from decimal import Decimal
from typing import cast

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse

from apps.billing import native_financial_register as register
from apps.billing.models import NativeInvoiceCorrection
from apps.core.models import AuditEvent

VIEW = "view_native_financial_register"
EXPORT = "export_native_financial_register"


def url(name: str) -> str:
    return cast(str, reverse("admin_hub:" + name))


def moment(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def bounds(start="2026-05-01", end="2026-05-31", as_of="2026-05-31T23:59:59Z"):
    return register.Bounds(
        start=date.fromisoformat(start),
        end=date.fromisoformat(end),
        as_of=moment(as_of),
    )


def receipt(pk, amount, value_date, recorded_at):
    return register.ReceiptRow(
        pk=pk,
        amount=Decimal(amount),
        currency="EUR",
        value_date=date.fromisoformat(value_date),
        recorded_at=moment(recorded_at),
    )


def invoice(pk, amount, recorded_at):
    return register.InvoiceRow(
        pk=pk,
        amount=Decimal(amount),
        currency="EUR",
        recorded_at=moment(recorded_at),
    )


def correction(pk, kind, amount, document_id, recorded_at):
    return register.CorrectionRow(
        pk=pk,
        kind=kind,
        amount=Decimal(amount),
        document_id=document_id,
        recorded_at=moment(recorded_at),
    )


def allocation(pk, amount, receipt_id, document_id, recorded_at):
    return register.AllocationRow(
        pk=pk,
        amount=Decimal(amount),
        receipt_id=receipt_id,
        document_id=document_id,
        recorded_at=moment(recorded_at),
    )


def reversal(pk, amount, allocation_id, receipt_id, document_id, recorded_at):
    return register.ReversalRow(
        pk=pk,
        allocation_id=allocation_id,
        amount=Decimal(amount),
        receipt_id=receipt_id,
        document_id=document_id,
        recorded_at=moment(recorded_at),
    )


def snapshot(**rows):
    return register.compute_snapshot(
        bounds(),
        receipts=rows.get("receipts", []),
        invoices=rows.get("invoices", []),
        corrections=rows.get("corrections", []),
        allocations=rows.get("allocations", []),
        reversals=rows.get("reversals", []),
        quarantine=rows.get("quarantine", []),
    )


# ---------------------------------------------------------------------------
# Bounds
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        {"start": "bad"},
        {"start": "2026-5-1"},
        {"end": "2026-13-01"},
        {"as_of": "bad"},
        {"as_of": "2026-05-31T23:59:59"},
        {"start": "2026-06-01", "end": "2026-05-01"},
    ],
)
def test_invalid_bounds_are_rejected(raw):
    with pytest.raises(register.RegisterRejected) as excinfo:
        register.parse_bounds(**raw)
    assert excinfo.value.status == 400


def test_valid_bounds_keep_exact_instant():
    parsed = register.parse_bounds("2026-05-01", "2026-05-31", "2026-05-31T23:59:59Z")
    assert parsed.start == date(2026, 5, 1)
    assert parsed.end == date(2026, 5, 31)
    assert parsed.as_of == moment("2026-05-31T23:59:59Z")
    assert parsed.closing_date == date(2026, 5, 31)


# ---------------------------------------------------------------------------
# Projection semantics
# ---------------------------------------------------------------------------


def test_receipt_uses_value_date_but_is_known_only_from_recording():
    late = receipt(1, "120.00", "2026-05-08", "2026-05-09T21:00:00Z")
    early_bounds = register.Bounds(
        date(2026, 5, 1), date(2026, 5, 31), moment("2026-05-09T20:59:59.999999Z")
    )
    known_bounds = register.Bounds(
        date(2026, 5, 1), date(2026, 5, 31), moment("2026-05-09T21:00:00Z")
    )
    early = register.compute_snapshot(
        early_bounds,
        receipts=[late],
        invoices=[],
        corrections=[],
        allocations=[],
        reversals=[],
        quarantine=[],
    )
    known = register.compute_snapshot(
        known_bounds,
        receipts=[late],
        invoices=[],
        corrections=[],
        allocations=[],
        reversals=[],
        quarantine=[],
    )
    assert early.totals["receipts"] == Decimal("0")
    assert known.totals["receipts"] == Decimal("120.00")

    # The movement belongs to its value date, not its later recording date.
    same_day = register.compute_snapshot(
        register.Bounds(date(2026, 5, 8), date(2026, 5, 8), moment("2026-05-10T00:00:00Z")),
        receipts=[late],
        invoices=[],
        corrections=[],
        allocations=[],
        reversals=[],
        quarantine=[],
    )
    assert [row.type for row in same_day.movements] == ["receipt"]
    next_day = register.compute_snapshot(
        register.Bounds(date(2026, 5, 9), date(2026, 5, 9), moment("2026-05-10T00:00:00Z")),
        receipts=[late],
        invoices=[],
        corrections=[],
        allocations=[],
        reversals=[],
        quarantine=[],
    )
    assert next_day.movements == ()


def test_events_use_riga_local_dates():
    # 21:00Z is midnight on May 10 in Riga (UTC+3).
    alloc = allocation(1, "10.00", 1, 1, "2026-05-09T21:00:00Z")
    previous = register.compute_snapshot(
        register.Bounds(date(2026, 5, 9), date(2026, 5, 9), moment("2026-05-11T00:00:00Z")),
        receipts=[], invoices=[], corrections=[], allocations=[alloc],
        reversals=[], quarantine=[],
    )
    current = register.compute_snapshot(
        register.Bounds(date(2026, 5, 10), date(2026, 5, 10), moment("2026-05-11T00:00:00Z")),
        receipts=[], invoices=[], corrections=[], allocations=[alloc],
        reversals=[], quarantine=[],
    )
    assert previous.movements == ()
    assert [row.type for row in current.movements] == ["allocation"]


def test_linked_reversal_keeps_history_and_releases_funds():
    rows = {
        "receipts": [receipt(1, "120.00", "2026-05-08", "2026-05-09T09:00:00Z")],
        "invoices": [invoice(1, "100.00", "2026-05-09T09:00:00Z")],
        "allocations": [allocation(1, "100.00", 1, 1, "2026-05-09T10:00:00Z")],
        "reversals": [reversal(1, "100.00", 1, 1, 1, "2026-05-20T12:00:00Z")],
    }
    before = register.compute_snapshot(
        register.Bounds(date(2026, 5, 1), date(2026, 5, 31), moment("2026-05-15T23:59:59Z")),
        receipts=rows["receipts"], invoices=rows["invoices"], corrections=[],
        allocations=rows["allocations"], reversals=rows["reversals"], quarantine=[],
    )
    after = register.compute_snapshot(
        register.Bounds(date(2026, 5, 1), date(2026, 5, 31), moment("2026-05-21T23:59:59Z")),
        receipts=rows["receipts"], invoices=rows["invoices"], corrections=[],
        allocations=rows["allocations"], reversals=rows["reversals"], quarantine=[],
    )
    assert (before.totals["allocations"], before.totals["unallocated"]) == (
        Decimal("100.00"),
        Decimal("20.00"),
    )
    assert (after.totals["allocations"], after.totals["unallocated"]) == (
        Decimal("0.00"),
        Decimal("120.00"),
    )
    # Outstanding returns when the allocation is reversed; history is retained.
    assert before.totals["outstanding"] == Decimal("0.00")
    assert after.totals["outstanding"] == Decimal("100.00")

    period = register.compute_snapshot(
        register.Bounds(date(2026, 5, 16), date(2026, 5, 21), moment("2026-05-21T23:59:59Z")),
        receipts=rows["receipts"], invoices=rows["invoices"], corrections=[],
        allocations=rows["allocations"], reversals=rows["reversals"], quarantine=[],
    )
    assert [(row.type, row.evidence_id, row.linked_id) for row in period.movements] == [
        ("allocation_reversal", "1", "1")
    ]
    assert period.movements[0].amount == Decimal("-100.00")


def test_credit_and_void_change_outstanding_without_rewriting_documents():
    invoices = [invoice(1, "100.00", "2026-05-09T09:00:00Z")]
    credit = correction(1, NativeInvoiceCorrection.Kind.CREDIT, "70.00", 1, "2026-05-20T09:00:00Z")
    void = correction(2, NativeInvoiceCorrection.Kind.VOID, "100.00", 1, "2026-05-20T09:00:00Z")

    before = register.compute_snapshot(
        register.Bounds(date(2026, 5, 1), date(2026, 5, 31), moment("2026-05-15T23:59:59Z")),
        receipts=[], invoices=invoices, corrections=[credit, void],
        allocations=[], reversals=[], quarantine=[],
    )
    credited = register.compute_snapshot(
        register.Bounds(date(2026, 5, 1), date(2026, 5, 31), moment("2026-05-21T23:59:59Z")),
        receipts=[], invoices=invoices, corrections=[credit],
        allocations=[], reversals=[], quarantine=[],
    )
    voided = register.compute_snapshot(
        register.Bounds(date(2026, 5, 1), date(2026, 5, 31), moment("2026-05-21T23:59:59Z")),
        receipts=[], invoices=invoices, corrections=[void],
        allocations=[], reversals=[], quarantine=[],
    )
    assert before.totals["outstanding"] == Decimal("100.00")
    assert credited.totals["outstanding"] == Decimal("30.00")
    assert voided.totals["outstanding"] == Decimal("0.00")
    # The issued invoice movement itself is unchanged by the correction.
    assert [row.amount for row in credited.movements if row.type == "invoice"] == [
        Decimal("100.00")
    ]
    assert [row.amount for row in credited.movements if row.type == "credit"] == [
        Decimal("-70.00")
    ]


def test_cancel_corrections_are_not_ledger_movements():
    cancel = correction(1, NativeInvoiceCorrection.Kind.CANCEL, "10.00", None, "2026-05-20T09:00:00Z")
    result = snapshot(corrections=[cancel])
    assert result.movements == ()
    assert result.totals["outstanding"] == Decimal("0")


def test_opening_and_closing_balances_include_prior_evidence():
    result = register.compute_snapshot(
        register.Bounds(date(2026, 5, 15), date(2026, 5, 31), moment("2026-05-31T23:59:59Z")),
        receipts=[receipt(1, "120.00", "2026-05-08", "2026-05-09T12:00:00Z")],
        invoices=[],
        corrections=[],
        allocations=[
            allocation(1, "40.00", 1, 1, "2026-05-09T12:00:00Z"),
            allocation(2, "60.00", 1, 1, "2026-05-20T12:00:00Z"),
        ],
        reversals=[],
        quarantine=[],
    )
    assert result.balances["receipts"] == (Decimal("120.00"), Decimal("120.00"))
    assert result.balances["allocations"] == (Decimal("40.00"), Decimal("100.00"))
    assert result.balances["unallocated"] == (Decimal("80.00"), Decimal("20.00"))
    assert sum(row.amount for row in result.movements if row.type == "allocation") == Decimal("60.00")


def test_quarantine_is_outside_every_ledger_measure(settings):
    settings.NATIVE_INVOICE_TEST_REGISTER_QUARANTINE = [
        {"id": "fixture:q1", "amount": "10.00", "currency": "EUR", "recorded_at": "2026-05-09T10:00:00Z"},
        {"id": "fixture:q2", "amount": "5.00", "currency": "EUR", "recorded_at": "2026-05-09T10:00:00Z"},
        {"id": "fixture:bad", "amount": "nope", "currency": "EUR", "recorded_at": "2026-05-09T10:00:00Z"},
        {"id": "fixture:naive", "amount": "1.00", "currency": "EUR", "recorded_at": "2026-05-09T10:00:00"},
        "not-a-dict",
    ]
    result = register.compute_snapshot(
        bounds(),
        receipts=[receipt(1, "120.00", "2026-05-08", "2026-05-09T12:00:00Z")],
        invoices=[],
        corrections=[],
        allocations=[],
        reversals=[],
        quarantine=register.quarantine_rows(),
    )
    assert result.totals["quarantine"] == Decimal("15.00")
    assert result.totals["quarantine_count"] == 2
    assert result.totals["receipts"] == Decimal("120.00")
    assert result.totals["unallocated"] == Decimal("120.00")
    assert result.totals["outstanding"] == Decimal("0.00")
    assert {row.type for row in result.quarantine} == {"quarantine"}


def test_quarantine_rows_ignore_malformed_settings_entries(settings):
    settings.NATIVE_INVOICE_TEST_REGISTER_QUARANTINE = {"not": "a list"}
    assert register.quarantine_rows() == []
    stamp = "2026-05-09T10:00:00Z"
    settings.NATIVE_INVOICE_TEST_REGISTER_QUARANTINE = [
        {"id": "", "amount": "1.00", "currency": "EUR", "recorded_at": stamp},
        {"id": "fixture:negative", "amount": "-1.00", "currency": "EUR", "recorded_at": stamp},
        {"id": "fixture:nan", "amount": "NaN", "currency": "EUR", "recorded_at": stamp},
        {"id": "fixture:inf", "amount": "Infinity", "currency": "EUR", "recorded_at": stamp},
        {"id": "fixture:huge", "amount": "1e30", "currency": "EUR", "recorded_at": stamp},
        {"id": "fixture:none", "amount": None, "currency": "EUR", "recorded_at": stamp},
        {"id": "fixture:object", "amount": {"a": 1}, "currency": "EUR", "recorded_at": stamp},
        {"id": "fixture:bad-day", "amount": "1.00", "currency": "EUR", "recorded_at": "2026-02-30T00:00:00Z"},
        {"id": "fixture:offset", "amount": "1.00", "currency": "EUR", "recorded_at": "9999-12-31T23:59:59-14:00"},
        {"id": "fixture:numeric-stamp", "amount": "1.00", "currency": "EUR", "recorded_at": 1234},
        {"id": "fixture:valid", "amount": "2.50", "currency": "EUR", "recorded_at": stamp},
    ]
    rows = register.quarantine_rows()
    assert [row.id for row in rows] == ["fixture:valid"]
    assert rows[0].amount == Decimal("2.50")


def test_csv_has_fixed_columns_and_signed_amounts():
    result = register.compute_snapshot(
        register.Bounds(date(2026, 5, 1), date(2026, 5, 31), moment("2026-05-31T23:59:59Z")),
        receipts=[receipt(7, "120.00", "2026-05-08", "2026-05-09T12:00:00Z")],
        invoices=[invoice(3, "100.00", "2026-05-09T12:00:00Z")],
        corrections=[
            correction(9, NativeInvoiceCorrection.Kind.CREDIT, "70.00", 3, "2026-05-20T12:00:00Z"),
        ],
        allocations=[allocation(4, "30.00", 7, 3, "2026-05-20T12:00:00Z")],
        reversals=[],
        quarantine=[
            register.QuarantineRow(
                id="fixture:q1",
                amount=Decimal("10.00"),
                currency="EUR",
                recorded_at=moment("2026-05-09T10:00:00Z"),
            )
        ],
    )
    rows = list(csv.DictReader(io.StringIO(register.csv_bytes(result).decode("utf-8"))))
    assert list(rows[0]) == list(register.MOVEMENT_COLUMNS)
    by_type = {}
    for row in rows:
        by_type.setdefault(row["type"], []).append(row)
    assert Decimal(by_type["receipt"][0]["amount"]) == Decimal("120.00")
    assert Decimal(by_type["invoice"][0]["amount"]) == Decimal("100.00")
    assert Decimal(by_type["credit"][0]["amount"]) == Decimal("-70.00")
    assert Decimal(by_type["allocation"][0]["amount"]) == Decimal("30.00")
    assert Decimal(by_type["quarantine"][0]["amount"]) == Decimal("10.00")
    assert by_type["credit"][0]["linked_id"] == "3"
    assert by_type["allocation"][0]["linked_id"] == "7"
    for measure in register.MEASURES:
        assert len(by_type["opening_balance"]) == len(register.MEASURES)
        assert len(by_type["closing_balance"]) == len(register.MEASURES)
    assert {row["evidence_id"] for row in by_type["closing_balance"]} == set(register.MEASURES)


# ---------------------------------------------------------------------------
# Staff HTTP surface
# ---------------------------------------------------------------------------


def make_staff(username, *codenames, is_staff=True, is_active=True):
    user = get_user_model().objects.create_user(
        username, is_staff=is_staff, is_active=is_active
    )
    for codename in codenames:
        user.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="billing", codename=codename
            )
        )
    client = Client()
    client.force_login(user)
    return user, client


def access(client, name, **params):
    return client.get(
        url(name),
        {
            "start": "2026-05-01",
            "end": "2026-05-31",
            "as_of": "2026-05-31T23:59:59Z",
            **params,
        },
    )


@pytest.fixture
def enabled(settings):
    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = True
    settings.NATIVE_INVOICE_TEST_REGISTER_QUARANTINE = []
    return settings


@pytest.mark.django_db
def test_feature_gate_defaults_off(settings):
    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = False
    _, client = make_staff("gate-staff", VIEW, EXPORT)
    for name in ("native-register", "native-register-export"):
        assert access(client, name).status_code == 404
    assert not register.register_enabled()


@pytest.mark.django_db
def test_anonymous_and_unauthorized_are_refused(enabled):
    for name in ("native-register", "native-register-export"):
        assert access(Client(), name).status_code == 302
    _, unrelated = make_staff("unrelated")
    _, inactive = make_staff("inactive", VIEW, EXPORT, is_active=False)
    _, nonstaff = make_staff("nonstaff", VIEW, EXPORT, is_staff=False)
    for client in (unrelated, inactive, nonstaff):
        for name in ("native-register", "native-register-export"):
            assert access(client, name).status_code in (302, 403, 404)


@pytest.mark.django_db
def test_capabilities_are_independent(enabled):
    _, viewer = make_staff("viewer", VIEW)
    _, exporter = make_staff("exporter", EXPORT)

    page = access(viewer, "native-register")
    assert page.status_code == 200
    assert "no-store" in page["Cache-Control"]
    assert access(viewer, "native-register-export").status_code == 404
    assert access(exporter, "native-register").status_code == 404


@pytest.mark.django_db
def test_export_is_private_attachment_with_one_audit(enabled):
    user, exporter = make_staff("exporter-audit", EXPORT)
    response = access(exporter, "native-register-export")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/csv")
    assert "no-store" in response["Cache-Control"]
    assert "attachment" in response["Content-Disposition"]
    assert response["X-Content-Type-Options"] == "nosniff"
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8"))))
    assert list(rows[0]) == list(register.MOVEMENT_COLUMNS)
    audit = AuditEvent.objects.filter(action="native_financial_register_exported")
    assert audit.count() == 1
    assert audit.get().actor == user

    assert access(exporter, "native-register-export").status_code == 200
    assert audit.count() == 2


@pytest.mark.django_db
def test_invalid_parameters_fail_closed(enabled):
    _, viewer = make_staff("bad-range-viewer", VIEW)
    _, exporter = make_staff("bad-range-exporter", EXPORT)
    for params in (
        {"start": "2026-06-01", "end": "2026-05-01"},
        {"as_of": "bad"},
        {"start": "bad"},
    ):
        assert access(viewer, "native-register", **params).status_code == 400
        assert access(exporter, "native-register-export", **params).status_code == 400


@pytest.mark.django_db
def test_audit_failure_never_releases_the_export(enabled, monkeypatch):
    _, exporter = make_staff("audit-failure", EXPORT)

    def boom(**kwargs):
        raise RuntimeError("synthetic audit failure")

    monkeypatch.setattr(register, "append_register_export_audit", boom)
    exporter.raise_request_exception = False
    response = access(exporter, "native-register-export")
    assert response.status_code >= 500
    assert not response.get("Content-Type", "").startswith("text/csv")
    assert AuditEvent.objects.filter(action="native_financial_register_exported").count() == 0


@pytest.mark.django_db
def test_after_snapshot_hook_is_called_once(enabled, monkeypatch):
    _, exporter = make_staff("snapshot-hook", EXPORT)
    calls = []
    monkeypatch.setattr(register, "after_register_snapshot", lambda: calls.append(True))
    response = access(exporter, "native-register-export")
    assert response.status_code == 200
    assert calls == [True]


# ---------------------------------------------------------------------------
# Supported-value hardening
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        {"start": "0001-01-01"},
        {"as_of": "2026-02-30T00:00:00Z"},
        {"as_of": "9999-12-31T23:59:59-14:00"},
        {"as_of": "0001-01-01T00:00:00+14:00"},
        {"as_of": "2026-05-31T23:59:59+99:00"},
    ],
)
def test_overflow_and_malformed_bounds_are_rejected_cleanly(raw):
    with pytest.raises(register.RegisterRejected) as excinfo:
        register.parse_bounds(**raw)
    assert excinfo.value.status == 400
    assert excinfo.value.code.startswith("invalid_")


@pytest.mark.parametrize(
    "identifier",
    ["=cmd|x", "+1", "-1", "@x", "a b", "a,b", "a\nb", "a\tb", "q" * 256, " fixture:q1 "],
)
def test_quarantine_identifiers_cannot_carry_formulas_or_free_text(
    settings, identifier
):
    settings.NATIVE_INVOICE_TEST_REGISTER_QUARANTINE = [
        {"id": identifier, "amount": "1.00", "currency": "EUR", "recorded_at": "2026-05-09T10:00:00Z"}
    ]
    assert register.quarantine_rows() == []


def test_quarantine_requires_eur(settings):
    settings.NATIVE_INVOICE_TEST_REGISTER_QUARANTINE = [
        {"id": "fixture:usd", "amount": "3.00", "currency": "USD", "recorded_at": "2026-05-09T10:00:00Z"},
        {"id": "fixture:eur", "amount": "4.00", "currency": "eur", "recorded_at": "2026-05-09T10:00:00Z"},
    ]
    rows = register.quarantine_rows()
    assert [row.id for row in rows] == ["fixture:eur"]
    assert rows[0].currency == "EUR"


# ---------------------------------------------------------------------------
# TEST / synthetic / EUR read scope
# ---------------------------------------------------------------------------


@pytest.fixture
def synthetic_evidence(billing_record, settings):
    """In-scope and deliberately out-of-scope evidence side by side.

    Rows are created under a frozen May 2026 clock so their durable
    ``created_at`` belongs to the reported period.
    """
    from unittest.mock import patch
    from zoneinfo import ZoneInfo

    from apps.billing.models import (
        NativeInvoiceCorrection,
        NativeInvoiceDocument,
        NativePaymentAllocation,
        NativePaymentAllocationReversal,
        NativePaymentReceipt,
    )

    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = True
    settings.NATIVE_INVOICE_TEST_REGISTER_QUARANTINE = []
    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {"fixture:d6": "Synthetic D6"}

    with patch(
        "django.utils.timezone.now",
        return_value=datetime(2026, 5, 9, 12, 0, tzinfo=ZoneInfo("Europe/Riga")),
    ):
        def document(
            number,
            *,
            month="2026-05",
            series="TEST-W2",
            amount="100.00",
            currency="EUR",
        ):
            return NativeInvoiceDocument.objects.create(
                billing_record=billing_record,
                series=series,
                number=number,
                covered_month=month,
                issue_date=date(2026, 5, 1),
                due_date=date(2026, 5, 10),
                amount=Decimal(amount),
                currency=currency,
                member_name="Synthetic",
                pdf_bytes=b"%PDF-1.4 synthetic",
                sha256="0" * 64,
            )

        def receipt(
            identifier, *, source="fixture:d6", amount="120.00", currency="EUR"
        ):
            return NativePaymentReceipt.objects.create(
                source=source,
                reference=identifier,
                amount=Decimal(amount),
                currency=currency,
                value_date=date(2026, 5, 8),
            )

        in_scope_document = document(1, month="2026-05")
        foreign_document = document(2, month="2026-06", series="INV-W2", amount="900.00")
        currency_document = document(3, month="2026-07", amount="70.00", currency="USD")
        in_scope_receipt = receipt("fixture:d6-in")
        foreign_source_receipt = receipt(
            "fixture:foreign-source", source="fixture:not-configured", amount="500.00"
        )
        foreign_currency_receipt = receipt(
            "fixture:d6-usd", amount="50.00", currency="USD"
        )

        in_scope_allocation = NativePaymentAllocation.objects.create(
            receipt=in_scope_receipt,
            document=in_scope_document,
            amount=Decimal("100.00"),
        )
        NativePaymentAllocation.objects.create(
            receipt=in_scope_receipt, document=foreign_document, amount=Decimal("5.00")
        )
        NativePaymentAllocation.objects.create(
            receipt=foreign_source_receipt,
            document=in_scope_document,
            amount=Decimal("10.00"),
        )
        NativeInvoiceCorrection.objects.create(
            billing_record=billing_record,
            covered_month="2026-06",
            document=foreign_document,
            amount=Decimal("10.00"),
            kind=NativeInvoiceCorrection.Kind.CREDIT,
        )
        NativeInvoiceCorrection.objects.create(
            billing_record=billing_record,
            covered_month="2026-07",
            document=currency_document,
            amount=Decimal("5.00"),
            kind=NativeInvoiceCorrection.Kind.VOID,
        )
        reversal = NativePaymentAllocationReversal.objects.create(
            allocation=in_scope_allocation, reason="synthetic"
        )
    return {
        "in_scope_document": in_scope_document,
        "foreign_document": foreign_document,
        "currency_document": currency_document,
        "in_scope_receipt": in_scope_receipt,
        "foreign_source_receipt": foreign_source_receipt,
        "foreign_currency_receipt": foreign_currency_receipt,
        "in_scope_allocation": in_scope_allocation,
        "reversal": reversal,
    }


@pytest.mark.django_db
def test_register_excludes_non_test_non_synthetic_and_non_eur_evidence(
    synthetic_evidence, enabled
):
    evidence = synthetic_evidence
    user = get_user_model().objects.create_superuser(
        "scope-superuser", password="synthetic"
    )
    client = Client()
    client.force_login(user)

    page = access(client, "native-register")
    assert page.status_code == 200
    totals = {
        key: Decimal(value)
        for key, value in _total_values(page.content.decode()).items()
    }
    assert totals["receipts"] == Decimal("120.00")
    assert totals["allocations"] == Decimal("0.00")  # the only in-scope one is reversed
    assert totals["unallocated"] == Decimal("120.00")
    assert totals["outstanding"] == Decimal("100.00")

    response = access(client, "native-register-export")
    assert response.status_code == 200
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8"))))
    movement_rows = [
        row for row in rows if row["type"] not in ("opening_balance", "closing_balance")
    ]
    assert {(row["type"], row["evidence_id"]) for row in movement_rows} == {
        ("receipt", str(evidence["in_scope_receipt"].pk)),
        ("invoice", str(evidence["in_scope_document"].pk)),
        ("allocation", str(evidence["in_scope_allocation"].pk)),
        ("allocation_reversal", str(evidence["reversal"].pk)),
    }
    # PostgreSQL sequences are independent across evidence tables.
    excluded = {
        ("invoice", str(evidence["foreign_document"].pk)),
        ("invoice", str(evidence["currency_document"].pk)),
        ("receipt", str(evidence["foreign_source_receipt"].pk)),
        ("receipt", str(evidence["foreign_currency_receipt"].pk)),
    }
    assert not any((row["type"], row["evidence_id"]) in excluded for row in rows)
    # The reversed allocation is reported, so closing allocations must be zero.
    closing = [
        Decimal(row["amount"])
        for row in rows
        if row["type"] == "closing_balance" and row["evidence_id"] == "allocations"
    ]
    assert closing == [Decimal("0.00")]


def _total_values(html_text: str) -> dict[str, str]:
    pattern = re.compile(r'data-d6-total="([^"]+)" data-value="([^"]*)"')
    return dict(pattern.findall(html_text))


@pytest.mark.django_db
def test_default_page_and_export_link_share_the_same_resolved_as_of(enabled):
    from html import unescape
    from urllib.parse import parse_qs, urlsplit

    get_user_model().objects.create_superuser("default-superuser", password="synthetic")
    client = Client()
    client.force_login(get_user_model().objects.get(username="default-superuser"))

    response = client.get(url("native-register"))
    assert response.status_code == 200
    page = response.content.decode()
    start = re.search(r'name="start" value="([^"]+)"', page)
    end = re.search(r'name="end" value="([^"]+)"', page)
    as_of = re.search(r'name="as_of" value="([^"]+)"', page)
    assert start and end and as_of
    href = re.search(r'href="([^"]*registrs/eksports[^"]*)"', page)
    assert href
    query = parse_qs(urlsplit(unescape(href.group(1))).query)
    assert query["start"] == [start.group(1)]
    assert query["end"] == [end.group(1)]
    assert query["as_of"] == [as_of.group(1)]


# ---------------------------------------------------------------------------
# D6 security regressions: audit redaction, cutoffs, defaults, ordering
# ---------------------------------------------------------------------------


def test_omitted_dates_use_the_as_of_riga_date_not_the_wall_clock():
    from unittest.mock import patch
    from zoneinfo import ZoneInfo

    with patch(
        "django.utils.timezone.now",
        return_value=datetime(2026, 6, 15, 12, 0, tzinfo=ZoneInfo("Europe/Riga")),
    ):
        late_as_of = register.parse_bounds(as_of="2026-05-09T21:00:00Z")
        early_as_of = register.parse_bounds(as_of="2026-05-09T20:59:59Z")
    assert (late_as_of.start, late_as_of.end) == (date(2026, 4, 1), date(2026, 4, 30))
    assert (early_as_of.start, early_as_of.end) == (date(2026, 4, 1), date(2026, 4, 30))


def test_explicit_start_is_checked_against_the_as_of_riga_date():
    with pytest.raises(register.RegisterRejected) as excinfo:
        register.parse_bounds("2026-05-10", "2026-05-31", "2026-05-09T20:59:59Z")
    assert excinfo.value.status == 400
    # The same start is valid once the as-of instant reaches Riga midnight.
    valid = register.parse_bounds("2026-05-10", "2026-05-31", "2026-05-09T21:00:00Z")
    assert valid.start == date(2026, 5, 10)


def test_movements_sort_chronologically_across_mixed_utc_offsets():
    later_clock = receipt(1, "10.00", "2026-05-08", "2026-05-09T10:00:00+03:00")
    earlier_clock = receipt(2, "20.00", "2026-05-08", "2026-05-09T08:00:00+00:00")
    result = snapshot(receipts=[later_clock, earlier_clock])
    # 07:00Z precedes 08:00Z even though the local clock strings sort the other way.
    assert [row.evidence_id for row in result.movements] == ["1", "2"]


@pytest.mark.django_db
def test_malformed_quarantine_never_breaks_page_or_export(settings):
    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = True
    settings.NATIVE_INVOICE_TEST_REGISTER_QUARANTINE = [
        {"id": "fixture:nan", "amount": "NaN", "currency": "EUR", "recorded_at": "2026-05-09T10:00:00Z"},
        {"id": "fixture:bad-day", "amount": "1.00", "currency": "EUR", "recorded_at": "2026-02-30T00:00:00Z"},
        {"id": "fixture:offset", "amount": "1.00", "currency": "EUR", "recorded_at": "9999-12-31T23:59:59-14:00"},
        {"id": "fixture:valid", "amount": "2.50", "currency": "EUR", "recorded_at": "2026-05-09T10:00:00Z"},
    ]
    get_user_model().objects.create_superuser("malformed-quarantine", password="synthetic")
    client = Client()
    client.force_login(get_user_model().objects.get(username="malformed-quarantine"))
    page = access(client, "native-register")
    assert page.status_code == 200
    assert Decimal(_total_values(page.content.decode())["quarantine"]) == Decimal("2.50")
    export = access(client, "native-register-export")
    assert export.status_code == 200


@pytest.mark.django_db
def test_export_refuses_start_after_as_of_without_audit(enabled):
    _, viewer = make_staff("cutoff-viewer", VIEW)
    _, exporter = make_staff("cutoff-exporter", EXPORT)
    params = {"start": "2026-05-10", "end": "2026-05-31", "as_of": "2026-05-09T20:59:59Z"}
    audits = AuditEvent.objects.filter(action="native_financial_register_exported")
    assert access(viewer, "native-register", **params).status_code == 400
    assert access(exporter, "native-register-export", **params).status_code == 400
    assert audits.count() == 0

    valid = {"start": "2026-05-10", "end": "2026-05-31", "as_of": "2026-05-09T21:00:00Z"}
    assert access(viewer, "native-register", **valid).status_code == 200
    assert access(exporter, "native-register-export", **valid).status_code == 200
    assert audits.count() == 1


@pytest.mark.django_db
def test_omitted_dates_anchor_page_and_audit_to_as_of(enabled):
    from unittest.mock import patch
    from zoneinfo import ZoneInfo

    get_user_model().objects.create_superuser("default-as-of", password="synthetic")
    client = Client()
    client.force_login(get_user_model().objects.get(username="default-as-of"))
    with patch(
        "django.utils.timezone.now",
        return_value=datetime(2026, 6, 15, 12, 0, tzinfo=ZoneInfo("Europe/Riga")),
    ):
        page = client.get(url("native-register"), {"as_of": "2026-05-09T21:00:00Z"})
        assert page.status_code == 200
        assert (page.context["start"], page.context["end"]) == ("2026-04-01", "2026-04-30")
        export = client.get(url("native-register-export"), {"as_of": "2026-05-09T21:00:00Z"})
        assert export.status_code == 200
    event = AuditEvent.objects.filter(action="native_financial_register_exported").latest("pk")
    assert (event.metadata["start"], event.metadata["end"]) == ("2026-04-01", "2026-04-30")


@pytest.mark.django_db
@pytest.mark.parametrize("email_present", [True, False])
def test_export_audit_keeps_actor_fk_but_no_identity_or_request_text(
    enabled, email_present
):
    username = "unit-audit-username-secret"
    email = "unit-audit-email-secret@example.invalid"
    remote_ip = "198.51.100.91"
    forwarded_ip = "203.0.113.72"
    user_agent = "unit-audit-user-agent-secret"
    user, exporter = make_staff(username, EXPORT)
    user.email = email if email_present else ""
    user.save(update_fields=["email"])

    response = exporter.get(
        url("native-register-export"),
        {
            "start": "2026-05-01",
            "end": "2026-05-31",
            "as_of": "2026-05-31T23:59:59Z",
        },
        REMOTE_ADDR=remote_ip,
        HTTP_X_FORWARDED_FOR=forwarded_ip,
        HTTP_USER_AGENT=user_agent,
    )
    assert response.status_code == 200
    event = AuditEvent.objects.get(
        action="native_financial_register_exported", actor_id=user.pk
    )
    assert event.actor_id == user.pk
    assert event.actor_label == ""
    assert event.ip_address is None
    assert event.user_agent == ""
    persisted = repr(AuditEvent.objects.filter(pk=event.pk).values().get())
    for secret in (username, email, remote_ip, forwarded_ip, user_agent):
        assert secret not in persisted


@pytest.mark.django_db
def test_csv_bytes_are_rendered_before_the_audit(enabled, monkeypatch):
    _, exporter = make_staff("order-exporter", EXPORT)
    order: list[str] = []
    original_csv = register.csv_bytes

    def spy_csv(snapshot):
        order.append("csv")
        return original_csv(snapshot)

    def spy_audit(**kwargs):
        order.append("audit")

    monkeypatch.setattr(register, "csv_bytes", spy_csv)
    monkeypatch.setattr(register, "append_register_export_audit", spy_audit)
    response = access(exporter, "native-register-export")
    assert response.status_code == 200
    assert order == ["csv", "audit"]


def test_derived_start_at_date_min_fails_closed_without_overflow():
    # A non-first-day January year-1 as-of defaults its omitted start to the
    # first day of that month, which is ``date.min``; its opening boundary
    # would underflow, so it must be refused as 400 rather than raise.
    with pytest.raises(register.RegisterRejected) as excinfo:
        register.parse_bounds(as_of="0001-01-15T12:00:00Z")
    assert excinfo.value.status == 400
    assert excinfo.value.code == "invalid_start"

    with pytest.raises(register.RegisterRejected) as first_day:
        register.parse_bounds(as_of="0001-01-01T12:00:00Z")
    assert first_day.value.status == 400

    # The next day is representable and its opening boundary is date.min.
    valid = register.parse_bounds("0001-01-02", "0001-01-31", "0001-01-15T12:00:00Z")
    assert valid.start == date(1, 1, 2)
    assert valid.opening_boundary == date.min


@pytest.mark.django_db
def test_derived_date_min_cutoff_is_refused_by_both_endpoints_without_audit(enabled):
    _, viewer = make_staff("year1-viewer", VIEW)
    _, exporter = make_staff("year1-exporter", EXPORT)
    audits = AuditEvent.objects.filter(action="native_financial_register_exported")
    params = {"as_of": "0001-01-15T12:00:00Z"}
    assert access(viewer, "native-register", **params).status_code == 400
    response = access(exporter, "native-register-export", **params)
    assert response.status_code == 400
    assert not response.get("Content-Type", "").startswith("text/csv")
    assert audits.count() == 0


def test_previous_month_default_changes_at_riga_midnight():
    before = register.parse_bounds(as_of="2026-05-31T20:59:59Z")
    after = register.parse_bounds(as_of="2026-05-31T21:00:00Z")
    assert (before.start, before.end) == (date(2026, 4, 1), date(2026, 4, 30))
    assert (after.start, after.end) == (date(2026, 5, 1), date(2026, 5, 31))


@pytest.mark.django_db
def test_register_period_shortcuts_use_the_riga_cutoff_and_preserve_csv(enabled):
    from urllib.parse import parse_qs, urlsplit

    _, client = make_staff("period-reader", VIEW, EXPORT)
    cutoff = "2024-12-31T22:15:00.123456+00:00"
    response = client.get(url("native-register"), {"as_of": cutoff})
    choices = response.context["periods"]
    months = response.context["recent_months"]
    assert len(months) == 12
    assert months[0]["label"] == "Decembris 2024"
    assert months[-1]["label"] == "Janvāris 2024"
    expected = {
        "Šomēnes": ("2025-01-01", "2025-01-01"),
        "Iepriekšējais mēnesis": ("2024-12-01", "2024-12-31"),
        "Šogad": ("2025-01-01", "2025-01-01"),
        "Pagājušajā gadā": ("2024-01-01", "2024-12-31"),
        "Februāris 2024": ("2024-02-01", "2024-02-29"),
    }
    for choice in [*choices, months[-2]]:
        label = choice["label"]
        assert label in response.content.decode()
        start, end = expected.pop(label)
        report = client.get(url("native-register") + choice["url"])
        assert report.status_code == 200
        assert report.context["start"] == start and report.context["end"] == end
        query = parse_qs(urlsplit(report.context["export_url"]).query)
        assert len(query.pop("snapshot")[0]) == 64
        assert query == {"start": [start], "end": [end], "as_of": [cutoff]}
    assert not expected


@pytest.mark.django_db
def test_register_periods_do_not_underflow_or_grant_export(enabled):
    _, client = make_staff("period-viewer", VIEW)
    response = client.get(url("native-register"), {
        "start": "0001-01-02", "end": "0001-01-05", "as_of": "0001-01-05T12:00:00+02:00"
    })
    assert response.status_code == 200
    assert not response.context["export_url"]
    assert not response.context["recent_months"]

@pytest.mark.django_db(transaction=True)
def test_page_export_rejects_writer_with_earlier_timestamp_committed_after_page(enabled):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    from django.db import close_old_connections, connection, transaction
    from unittest.mock import patch

    from apps.billing.models import NativePaymentReceipt

    if connection.vendor != "postgresql":
        pytest.skip("requires independent PostgreSQL connections")
    source = "fixture:d6-late-commit"
    enabled.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {source: "Synthetic D6"}
    _, client = make_staff("d6-late-commit", VIEW, EXPORT)
    inserted = Event()
    release = Event()

    def writer():
        close_old_connections()
        try:
            with transaction.atomic():
                with patch("django.utils.timezone.now", return_value=moment("2026-05-09T12:00:00Z")):
                    NativePaymentReceipt.objects.create(
                        source=source, reference="fixture:late-commit",
                        amount=Decimal("10"), currency="EUR",
                        value_date=date(2026, 5, 8),
                    )
                inserted.set()
                if not release.wait(10):
                    raise TimeoutError("page did not release the writer")
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(writer)
        try:
            assert inserted.wait(10)
            page = access(client, "native-register")
            assert page.context["totals"]["receipts"] == "0.00"
            export_url = page.context["export_url"]
        finally:
            release.set()
        future.result(timeout=10)

    before = AuditEvent.objects.filter(action="native_financial_register_exported").count()
    stale = client.get(export_url)
    assert stale.status_code == 409
    assert AuditEvent.objects.filter(action="native_financial_register_exported").count() == before
    refreshed = access(client, "native-register")
    updated = client.get(refreshed.context["export_url"])
    assert updated.status_code == 200
    assert refreshed.context["totals"]["receipts"] == "10.00"
    csv_rows = csv.DictReader(io.StringIO(updated.content.decode()))
    assert [row["amount"] for row in csv_rows if row["type"] == "receipt"] == ["10.00"]


@pytest.mark.django_db
def test_removed_statement_source_cannot_silently_hide_receipts(enabled):
    from unittest.mock import patch

    from apps.billing.models import NativePaymentReceipt, NativeStatementImport

    _, client = make_staff("d6-removed", VIEW, EXPORT)
    source = "fixture:original"
    with patch("django.utils.timezone.now", return_value=moment("2026-05-09T12:00:00Z")):
        NativeStatementImport.objects.create(source=source, operation_id="original", receipts_created=1)
        NativePaymentReceipt.objects.create(
            source=source, reference="fixture:removed", amount=Decimal("10"),
            currency="EUR", value_date=date(2026, 5, 8),
        )
    enabled.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {"fixture:replacement": "Synthetic"}
    for route in ("native-register", "native-register-export"):
        response = access(client, route)
        assert response.status_code == 409
        assert source.encode() not in response.content
    assert not AuditEvent.objects.filter(action="native_financial_register_exported").exists()
    enabled.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {source: "New display name"}
    assert access(client, "native-register").context["totals"]["receipts"] == "10.00"


@pytest.mark.django_db
def test_removed_manual_source_blocks_incomplete_report(enabled):
    from unittest.mock import patch

    from apps.billing.native_reconciliation import record_receipt

    actor, client = make_staff("d6-manual", VIEW, EXPORT, "record_native_payment_receipt")
    source = "fixture:manual"
    enabled.NATIVE_INVOICE_SERIES = "TEST-W2"
    enabled.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = True
    enabled.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    enabled.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {source: "Original"}
    with patch("django.utils.timezone.now", return_value=moment("2026-05-09T12:00:00Z")):
        record_receipt(
            actor=actor, source=source, reference="fixture:removed", amount="10.00",
            currency="EUR", value_date="2026-05-08",
        )
    enabled.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {"fixture:replacement": "Synthetic"}
    assert access(client, "native-register-export").status_code == 409
    # General audit history expires independently of the durable ledger.
    from apps.core.tasks import prune_audit_events

    with patch("django.utils.timezone.now", return_value=moment("2030-05-09T12:00:00Z")):
        assert prune_audit_events() > 0
    assert access(client, "native-register").status_code == 409
    enabled.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {source: "Renamed"}
    assert access(client, "native-register").context["totals"]["receipts"] == "10.00"
