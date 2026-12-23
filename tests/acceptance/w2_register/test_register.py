"""Provisional D6 public contract; deliberately red until DEC-6 and implementation."""

import csv
import io
import subprocess
from decimal import Decimal
from html.parser import HTMLParser

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection
from django.test import Client
from django.urls import NoReverseMatch, reverse

from apps.core.models import AuditEvent
from tests.acceptance.w2_native.test_native_issuance import browser_path, frozen
from tests.acceptance.w2_reconciliation.conftest import (
    PERSONAL_ID, REFERENCE, allocate, ledger, record, reversal_payload, signed,
)
from tests.acceptance.w2_reconciliation.test_ledger import actor, d4_data
from tests.acceptance.w2_corrections.test_corrections import (
    correction_url, preview, verified_zero,
)

pytest_plugins = ("tests.acceptance.w2_hub.test_hub_native", "tests.acceptance.w2_reconciliation.conftest")
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def register_settings(settings):
    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = True
    settings.NATIVE_INVOICE_TEST_REGISTER_QUARANTINE = []


def url(name):
    try:
        return reverse("admin_hub:" + name)
    except NoReverseMatch:
        pytest.fail("Missing proposed D6 route admin_hub:" + name, pytrace=False)


def access(client, name, **params):
    return client.get(url(name), {"start": "2026-05-01", "end": "2026-05-31", "as_of": "2026-05-31T23:59:59Z", **params})


def rows(response):
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/csv")
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))


def totals(response):
    class Parser(HTMLParser):
        def __init__(self):
            super().__init__()
            self.values = {}
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if "data-d6-total" in attrs:
                self.values[attrs["data-d6-total"]] = Decimal(attrs["data-value"])
    parser = Parser()
    parser.feed(response.content.decode())
    return parser.values


def financial_state():
    from apps.billing.models import NativeInvoiceCorrection, NativeInvoiceDocument
    return tuple(list(m.objects.order_by("pk").values()) for m in (*ledger(), NativeInvoiceCorrection, NativeInvoiceDocument))


def grant(name, *permissions, staff=True, active=True):
    user = get_user_model().objects.create_user(name, is_staff=staff, is_active=active)
    for permission in permissions:
        user.user_permissions.add(Permission.objects.get(content_type__app_label="billing", codename=permission))
    client = Client()
    client.force_login(user)
    return user, client


def test_environment():
    assert connection.vendor == "postgresql" and connection.pg_version // 10000 == 18


def test_baseline_reconciles_export_and_read_only(d5_one_document):
    _, client, _, (doc,) = d5_one_document
    receipt = record(client)
    allocation = allocate(client, receipt, (doc, "100.00")).get()
    before = financial_state()
    page = access(client, "native-register")
    export = access(client, "native-register-export")
    assert page.status_code == 200
    values = totals(page)
    assert {k: values[k] for k in ("receipts", "allocations", "unallocated", "quarantine")} == {
        "receipts": Decimal("120"), "allocations": Decimal("100"),
        "unallocated": Decimal("20"), "quarantine": Decimal("0"),
    }
    movements = rows(export)
    assert {"type", "evidence_id", "linked_id", "effective_date", "recorded_at", "currency", "amount"} <= set(movements[0])
    assert any(r["type"] == "receipt" and r["evidence_id"] == str(receipt.pk) and Decimal(r["amount"]) == receipt.amount for r in movements)
    assert any(r["type"] == "allocation" and r["evidence_id"] == str(allocation.pk) and r["linked_id"] == str(receipt.pk) and Decimal(r["amount"]) == allocation.amount for r in movements)
    assert financial_state() == before


def test_historical_reversal_and_period(d5_one_document):
    _, client, _, (doc,) = d5_one_document
    with frozen("2026-05-09T12:00:00"):
        receipt = record(client)
        allocation = allocate(client, receipt, (doc, "100")).get()
    with frozen("2026-05-20T12:00:00"):
        _, data = signed(client, reversal_payload(receipt, allocation), receipt)
        assert client.post(reverse("admin_hub:native-reconciliation"), data).status_code in (200, 302, 303)
    before = totals(access(client, "native-register", as_of="2026-05-15T23:59:59Z"))
    after = totals(access(client, "native-register", as_of="2026-05-21T23:59:59Z"))
    assert (before["allocations"], before["unallocated"]) == (100, 20)
    assert (after["allocations"], after["unallocated"]) == (0, 120)
    movements = rows(access(client, "native-register-export", start="2026-05-16", end="2026-05-21", as_of="2026-05-21T23:59:59Z"))
    reversal = ledger()[2].objects.get(allocation=allocation)
    assert any(r["type"] == "allocation_reversal" and r["evidence_id"] == str(reversal.pk) and r["linked_id"] == str(allocation.pk) and Decimal(r["amount"]) == -100 for r in movements)
    assert not any(r["type"] == "allocation" and r["evidence_id"] == str(allocation.pk) for r in movements)


def test_credit_affects_outstanding_as_of_without_rewriting_invoice(d5_one_document):
    _, client, _, (doc,) = d5_one_document
    original = bytes(doc.pdf_bytes), doc.sha256
    with frozen("2026-05-20T12:00:00"):
        verified_zero(doc, actor())
        _, confirmation = preview(d4_data(d5_one_document, doc), "70")
        assert client.post(correction_url(d4_data(d5_one_document, doc)), confirmation).status_code in (200, 302, 303)
    before = totals(access(client, "native-register", as_of="2026-05-15T23:59:59Z"))
    after = totals(access(client, "native-register", as_of="2026-05-21T23:59:59Z"))
    assert before["outstanding"] - after["outstanding"] == 70
    assert any(r["type"] == "credit" and Decimal(r["amount"]) == -70 for r in rows(access(client, "native-register-export", as_of="2026-05-21T23:59:59Z")))
    doc.refresh_from_db()
    assert (bytes(doc.pdf_bytes), doc.sha256) == original


def test_authorization_and_private_download(d5_two_documents, caplog):
    _, admin, owner, _ = d5_two_documents
    record(admin)
    _, viewer = grant("d6-view", "view_native_financial_register")
    exporter, download = grant("d6-export", "export_native_financial_register")
    _, unrelated = grant("d6-unrelated")
    _, inactive = grant("d6-inactive", "view_native_financial_register", "export_native_financial_register", active=False)
    _, nonstaff = grant("d6-nonstaff", "view_native_financial_register", "export_native_financial_register", staff=False)
    page = access(viewer, "native-register")
    assert page.status_code == 200
    assert access(viewer, "native-register-export").status_code in (403, 404)
    assert access(download, "native-register").status_code in (403, 404)
    for client in (Client(), owner, unrelated, inactive, nonstaff):
        for name in ("native-register", "native-register-export"):
            assert access(client, name).status_code in (302, 403, 404)
    with caplog.at_level("INFO"):
        response = access(download, "native-register-export")
    assert response.status_code == 200
    assert "no-store" in response.get("Cache-Control", "")
    assert "attachment" in response.get("Content-Disposition", "")
    assert response.get("X-Content-Type-Options") == "nosniff"
    audit = AuditEvent.objects.filter(action="native_financial_register_exported", actor=exporter)
    assert audit.count() == 1
    for secret in (REFERENCE, PERSONAL_ID, "D5 Synthetic Child", "synthetic@example.invalid"):
        assert secret not in page.content.decode() and secret not in response.content.decode() and secret not in repr(list(audit.values())) and secret not in caplog.text


def test_invalid_ranges_fail_closed(d5_client):
    client = d5_client
    for params in ({"start": "2026-06-01", "end": "2026-05-01"}, {"as_of": "bad"}, {"start": "bad"}):
        for name in ("native-register", "native-register-export"):
            assert access(client, name, **params).status_code in (400, 422)


def test_browser_displays_actual_register(d5_one_document, live_server, tmp_path):
    _, client, _, (doc,) = d5_one_document
    receipt = record(client)
    allocate(client, receipt, (doc, "100"))
    response = access(client, "native-register")
    assert response.status_code == 200
    # Render the actual authenticated response, with no network or synthetic substitute HTML.
    page = tmp_path / "register.html"
    page.write_bytes(response.content)
    result = subprocess.run([browser_path(), "--no-sandbox", "--disable-gpu", "--dump-dom", page.as_uri()], capture_output=True, text=True, timeout=55, check=True)
    dom = result.stdout
    assert "data-d6-total" in dom
    assert totals(type("Response", (), {"content": dom.encode()})())["unallocated"] == 20
    assert "120" in dom and "100" in dom and "20" in dom


def test_void_is_linked_and_preserves_history(d5_one_document):
    from apps.billing.models import NativeInvoiceCorrection

    _, client, _, (doc,) = d5_one_document
    original = bytes(doc.pdf_bytes), doc.sha256
    with frozen("2026-05-20T12:00:00"):
        verified_zero(doc, actor())
        data = d4_data(d5_one_document, doc)
        _, confirmation = preview(data, "100", kind="void")
        assert client.post(correction_url(data), confirmation).status_code in (200, 302, 303)
    early = totals(access(client, "native-register", as_of="2026-05-15T23:59:59Z"))
    late = totals(access(client, "native-register", as_of="2026-05-21T23:59:59Z"))
    assert early["outstanding"] - late["outstanding"] == 100
    correction = NativeInvoiceCorrection.objects.get(document=doc, kind="void")
    exported = rows(access(client, "native-register-export", as_of="2026-05-21T23:59:59Z"))
    assert any(r["type"] == "void" and r["evidence_id"] == str(correction.pk) and r["linked_id"] == str(doc.pk) and Decimal(r["amount"]) == -100 for r in exported)
    doc.refresh_from_db()
    assert (bytes(doc.pdf_bytes), doc.sha256) == original


def test_late_receipt_and_inclusive_riga_boundaries(d5_client):
    from datetime import date

    client = d5_client
    # 21:00Z is midnight on May 10 in Riga (UTC+3).
    with frozen("2026-05-10T00:00:00"):
        late = record(client, value_date=date(2026, 5, 8))
    before = totals(access(client, "native-register", as_of="2026-05-09T20:59:59.999999Z"))
    exact = totals(access(client, "native-register", as_of="2026-05-09T21:00:00Z"))
    assert exact["receipts"] - before["receipts"] == 120
    assert exact["unallocated"] - before["unallocated"] == 120
    prior = rows(access(client, "native-register-export", start="2026-05-08", end="2026-05-08", as_of="2026-05-09T20:59:59.999999Z"))
    known = rows(access(client, "native-register-export", start="2026-05-08", end="2026-05-08", as_of="2026-05-09T21:00:00Z"))
    assert not any(r["type"] == "receipt" and r["evidence_id"] == str(late.pk) for r in prior)
    assert any(r["type"] == "receipt" and r["evidence_id"] == str(late.pk) for r in known)
    # The receipt belongs to its value date, not its later recording date.
    other = rows(access(client, "native-register-export", start="2026-05-10", end="2026-05-10", as_of="2026-05-10T21:00:00Z"))
    assert not any(r["type"] == "receipt" and r["evidence_id"] == str(late.pk) for r in other)


def test_riga_event_period_boundary(d5_one_document):
    _, client, _, (doc,) = d5_one_document
    receipt = record(client)
    with frozen("2026-05-10T00:00:00"):
        allocation = allocate(client, receipt, (doc, "10")).get()
    previous = rows(access(client, "native-register-export", start="2026-05-09", end="2026-05-09", as_of="2026-05-10T21:00:00Z"))
    current = rows(access(client, "native-register-export", start="2026-05-10", end="2026-05-10", as_of="2026-05-10T21:00:00Z"))
    assert not any(r["type"] == "allocation" and r["evidence_id"] == str(allocation.pk) for r in previous)
    assert any(r["type"] == "allocation" and r["evidence_id"] == str(allocation.pk) for r in current)


def test_quarantine_is_separate_synthetic_evidence(d5_one_document, settings):
    _, client, _, (doc,) = d5_one_document
    receipt = record(client)
    allocate(client, receipt, (doc, "100"))
    # Process-owned fixture only, no statement parser, bank input or HTTP writer.
    settings.NATIVE_INVOICE_TEST_REGISTER_QUARANTINE = [
        {"id": "fixture:q1", "amount": "10.00", "currency": "EUR", "recorded_at": "2026-05-09T10:00:00Z"},
        {"id": "fixture:q2", "amount": "5.00", "currency": "EUR", "recorded_at": "2026-05-09T10:00:00Z"},
    ]
    before = financial_state()
    page = access(client, "native-register")
    value = totals(page)
    assert (value["receipts"], value["allocations"], value["unallocated"]) == (120, 100, 20)
    assert (value["quarantine"], value["quarantine_count"]) == (15, 2)
    exported = rows(access(client, "native-register-export"))
    assert not any(r["type"] in ("receipt", "allocation") and r["evidence_id"] in ("fixture:q1", "fixture:q2") for r in exported)
    assert sum(Decimal(r["amount"]) for r in exported if r["type"] == "quarantine") == 15
    assert financial_state() == before


def test_feature_gate_and_report_cache(d5_client, settings):
    client = d5_client
    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = True
    response = access(client, "native-register")
    assert response.status_code == 200 and "no-store" in response.get("Cache-Control", "")
    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = False
    for name in ("native-register", "native-register-export"):
        assert access(client, name).status_code in (403, 404)
    del settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED
    for name in ("native-register", "native-register-export"):
        assert access(client, name).status_code in (403, 404)


def test_audit_failure_never_releases_export(d5_one_document, monkeypatch):
    from importlib import import_module

    _, client, _, _ = d5_one_document
    module = import_module("apps.billing.native_financial_register")
    before = financial_state()
    count = AuditEvent.objects.filter(action="native_financial_register_exported").count()
    def fail_audit(*args, **kwargs):
        raise RuntimeError("synthetic audit failure")
    monkeypatch.setattr(module, "append_register_export_audit", fail_audit)
    client.raise_request_exception = False
    response = access(client, "native-register-export")
    assert response.status_code >= 500
    assert not response.get("Content-Type", "").startswith("text/csv")
    assert AuditEvent.objects.filter(action="native_financial_register_exported").count() == count
    assert financial_state() == before


def test_opening_and_closing_reconcile_from_export(d5_one_document):
    _, client, _, (doc,) = d5_one_document
    with frozen("2026-05-09T12:00:00"):
        receipt = record(client)
        allocate(client, receipt, (doc, "40"))
    with frozen("2026-05-20T12:00:00"):
        allocate(client, receipt, (doc, "60"))
    export = rows(access(client, "native-register-export", start="2026-05-15", end="2026-05-31"))
    # Balance rows are separate from movement rows, and give both ends for every measure.
    for measure, opening, closing in (("receipts", 120, 120), ("allocations", 40, 100), ("unallocated", 80, 20)):
        start = [r for r in export if r["type"] == "opening_balance" and r["evidence_id"] == measure]
        end = [r for r in export if r["type"] == "closing_balance" and r["evidence_id"] == measure]
        assert len(start) == len(end) == 1
        assert Decimal(start[0]["amount"]) == opening and Decimal(end[0]["amount"]) == closing
    assert sum(Decimal(r["amount"]) for r in export if r["type"] == "allocation") == 60
    page = totals(access(client, "native-register", start="2026-05-15", end="2026-05-31"))
    assert (page["receipts"], page["allocations"], page["unallocated"]) == (120, 100, 20)


def test_snapshot_remains_consistent_when_receipt_commits_mid_report(d5_client, monkeypatch):
    """The hook signals a concurrent committed writer after the snapshot is fixed."""
    from concurrent.futures import ThreadPoolExecutor
    from importlib import import_module
    from django.db import close_old_connections
    from tests.acceptance.w2_reconciliation.conftest import SOURCE
    from datetime import date

    client = d5_client
    module = import_module("apps.billing.native_financial_register")
    called = []
    def commit_after_snapshot():
        called.append(True)
        def writer():
            close_old_connections()
            try:
                ledger()[0].objects.create(source=SOURCE, reference="fixture:concurrent", amount=Decimal("10"), currency="EUR", value_date=date(2026, 5, 8), actor_id=actor().pk)
            finally:
                connection.close()
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(writer).result(timeout=10)
    monkeypatch.setattr(module, "after_register_snapshot", commit_after_snapshot)
    export = rows(access(client, "native-register-export"))
    assert called == [True]
    movements = sum(Decimal(r["amount"]) for r in export if r["type"] == "receipt")
    closing = [Decimal(r["amount"]) for r in export if r["type"] == "closing_balance" and r["evidence_id"] == "receipts"]
    assert len(closing) == 1 and movements == closing[0] == 0
    assert ledger()[0].objects.filter(reference="fixture:concurrent").exists()


@pytest.mark.parametrize("email_present", [True, False], ids=["email", "username-fallback"])
def test_export_audit_excludes_actor_and_request_details(d5_one_document, email_present):
    username = "synthetic-export-user-secret"
    email = "synthetic-export-email-secret@example.invalid"
    remote_ip = "198.51.100.91"
    forwarded_ip = "203.0.113.72"
    user_agent = "synthetic-export-user-agent-secret"
    exporter, client = grant(username, "export_native_financial_register")
    exporter.email = email if email_present else ""
    exporter.save(update_fields=["email"])
    before = AuditEvent.objects.filter(action="native_financial_register_exported").count()
    response = client.get(
        url("native-register-export"),
        {"start": "2026-05-01", "end": "2026-05-31", "as_of": "2026-05-31T23:59:59Z"},
        REMOTE_ADDR=remote_ip, HTTP_X_FORWARDED_FOR=forwarded_ip,
        HTTP_USER_AGENT=user_agent,
    )
    assert response.status_code == 200
    events = AuditEvent.objects.filter(action="native_financial_register_exported")
    assert events.count() == before + 1
    event = events.get(actor_id=exporter.pk)
    assert event.actor_id == exporter.pk
    persisted = repr(AuditEvent.objects.filter(pk=event.pk).values().get())
    for secret in (username, email, remote_ip, forwarded_ip, user_agent):
        assert secret not in persisted


@pytest.mark.parametrize(
    ("as_of", "start", "expected"),
    [
        ("2026-05-09T20:59:59Z", "2026-05-10", 400),
        ("2026-05-09T21:00:00Z", "2026-05-10", 200),
    ],
    ids=["before-riga-midnight", "at-riga-midnight"],
)
def test_explicit_start_checked_against_riga_as_of(d5_client, as_of, start, expected):
    client = d5_client
    audits = AuditEvent.objects.filter(action="native_financial_register_exported")
    before = audits.count()
    params = {"start": start, "end": "2026-05-31", "as_of": as_of}
    for name in ("native-register", "native-register-export"):
        response = client.get(url(name), params)
        assert response.status_code == expected
        if expected != 200:
            assert not response.get("Content-Type", "").startswith("text/csv")
            assert audits.count() == before
    assert audits.count() == before + (1 if expected == 200 else 0)


def test_omitted_dates_default_from_riga_as_of(d5_client):
    client = d5_client
    # The wall clock and the as-of date deliberately lie in different months.
    with frozen("2026-06-15T12:00:00"):
        client.force_login(actor())
        params = {"as_of": "2026-05-09T21:00:00Z"}
        page = client.get(url("native-register"), params)
        assert page.status_code == 200
        assert (page.context["start"], page.context["end"]) == ("2026-04-01", "2026-04-30")
        export = client.get(url("native-register-export"), params)
        assert export.status_code == 200
    event = AuditEvent.objects.filter(action="native_financial_register_exported").latest("pk")
    assert (event.metadata["start"], event.metadata["end"]) == ("2026-04-01", "2026-04-30")
