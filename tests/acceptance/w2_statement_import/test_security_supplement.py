"""Supplemental D7 security acceptance for review of candidate 506d170."""

import base64
import zlib

import pytest
from django.apps import apps
from django.core.files.uploadhandler import TemporaryFileUploadHandler
from django.http.multipartparser import MultiPartParser
from django.test import Client
from django.urls import reverse

from apps.core.models import AuditEvent
from tests.acceptance.w2_reconciliation.conftest import (
    d5_client as d5_client,
    d5_settings as d5_settings,
)
from tests.acceptance.w2_register.test_register import grant
from tests.acceptance.w2_statement_import.test_statement_import import (
    ACCOUNT,
    confirmation,
    entry,
    preview,
    statement_client as statement_client,
    statement,
    statement_settings as statement_settings,
    url,
)

pytestmark = pytest.mark.django_db


def test_upload_boundary_precedes_parsing_and_never_spools(statement_client, settings, monkeypatch):
    staff = statement_client
    _, viewer = grant("d7-security-viewer", "view_native_statement_import")
    denied = Client(enforce_csrf_checks=True)
    denied.cookies.update(viewer.cookies)
    settings.FILE_UPLOAD_MAX_MEMORY_SIZE = 1
    assert staff.get(url()).status_code == 200

    def no_parse(*args, **kwargs):
        pytest.fail("Unauthorized or oversized upload reached multipart parsing")

    with monkeypatch.context() as patch:
        patch.setattr(MultiPartParser, "parse", no_parse)
        assert preview(denied, statement(entry())).status_code in (403, 404)
        assert preview(staff, b"x" * (1024 * 1024 + 1)).status_code in (400, 413, 422)

    def no_temporary_file(*args, **kwargs):
        pytest.fail("An authorized statement reached a temporary-file upload handler")

    with monkeypatch.context() as patch:
        patch.setattr(TemporaryFileUploadHandler, "new_file", no_temporary_file)
        response = preview(staff, statement(entry("fixture:security-valid")))
        data = confirmation(response)
    assert preview(staff, statement(entry()), csrf=False).status_code == 403
    without_csrf = {key: value for key, value in data.items() if key != "csrfmiddlewaretoken"}
    assert staff.post(url(), without_csrf).status_code == 403
    assert staff.post(url(), data).status_code in (200, 302, 303)


def readable_signed_payload(token):
    # Django signing signs a base64 payload; a leading dot means zlib compression.
    compressed = token.startswith(".")
    encoded = token.lstrip(".").split(":", 1)[0]
    payload = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    return zlib.decompress(payload) if compressed else payload


def test_unsafe_identifier_never_disclosed_or_persisted(statement_client):
    _, importer = grant("d7-security-importer", "import_native_statement", "retain_native_statement")
    _, viewer = grant("d7-security-reader", "view_native_statement_import")
    quarantine = apps.get_model("billing", "NativeStatementQuarantine")
    imports = apps.get_model("billing", "NativeStatementImport")
    before_ids = set(quarantine.objects.values_list("pk", flat=True))
    before_imports = set(imports.objects.values_list("pk", flat=True))
    before_audits = set(AuditEvent.objects.values_list("pk", flat=True))
    # An account number is printable but is not a valid fixture: transaction ID.
    row = entry("fixture:safe-identity").replace("<NtryRef>fixture:safe-identity</NtryRef>", f"<NtryRef>{ACCOUNT}</NtryRef>")
    response = preview(importer, statement(row))
    assert response.status_code == 200 and ACCOUNT not in response.content.decode()
    data = confirmation(response)
    assert ACCOUNT.encode() not in readable_signed_payload(data["preview_token"])
    assert importer.post(url(), data).status_code in (200, 302, 303)
    created = list(quarantine.objects.exclude(pk__in=before_ids).values())
    assert len(created) == 1 and ACCOUNT not in repr(created)
    assert ACCOUNT not in repr(list(imports.objects.exclude(pk__in=before_imports).values()))
    assert ACCOUNT not in repr(list(AuditEvent.objects.exclude(pk__in=before_audits).values()))
    for client in (importer, viewer):
        page = client.get(url())
        assert page.status_code == 200 and ACCOUNT not in page.content.decode()


def test_hub_navigation_requires_d7_role_and_open_gate(d5_settings, statement_settings, settings):
    link = reverse("admin_hub:native-statement-import")
    clients = [grant("d7-nav-" + name, *permissions)[1] for name, *permissions in (
        ("viewer", "view_native_statement_import"),
        ("importer", "import_native_statement", "retain_native_statement"),
        ("details", "view_native_statement_bank_details"),
    )]
    _, unrelated = grant("d7-nav-unrelated")
    page_url = reverse("admin_hub:queue")
    for client in clients:
        page = client.get(page_url)
        assert page.status_code == 200 and f'href="{link}"' in page.content.decode()
    page = unrelated.get(page_url)
    assert page.status_code == 200 and f'href="{link}"' not in page.content.decode()
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = False
    for client in clients:
        page = client.get(page_url)
        assert page.status_code == 200 and f'href="{link}"' not in page.content.decode()


@pytest.mark.django_db(transaction=True)
def test_fresh_replay_preserves_distinct_missing_id_quarantines(statement_client):
    from decimal import Decimal

    from tests.acceptance.w2_register.test_register import access, totals

    staff = statement_client
    quarantine = apps.get_model("billing", "NativeStatementQuarantine")
    before_ids = set(quarantine.objects.values_list("pk", flat=True))
    content = statement(entry("", "5.00"), entry("", "7.00"))
    first = confirmation(preview(staff, content))
    assert staff.post(url(), first).status_code in (200, 302, 303)
    original = list(quarantine.objects.exclude(pk__in=before_ids).order_by("pk").values())
    assert len(original) == 2
    assert {row["amount"] for row in original} == {Decimal("5.00"), Decimal("7.00")}
    first_totals = totals(access(staff, "native-register"))
    assert (first_totals["quarantine_count"], first_totals["quarantine"]) == (2, 12)
    fresh = confirmation(preview(staff, content))
    assert fresh["preview_token"] != first["preview_token"]
    assert staff.post(url(), fresh).status_code in (200, 302, 303, 409)
    assert list(quarantine.objects.exclude(pk__in=before_ids).order_by("pk").values()) == original
    after = totals(access(staff, "native-register"))
    assert (after["quarantine_count"], after["quarantine"]) == (2, 12)


@pytest.mark.django_db(transaction=True)
def test_present_invalid_value_date_is_quarantined(statement_client):
    from tests.acceptance.w2_reconciliation.conftest import ledger
    from tests.acceptance.w2_register.test_register import access, totals

    staff = statement_client
    quarantine = apps.get_model("billing", "NativeStatementQuarantine")
    before_ids = set(quarantine.objects.values_list("pk", flat=True))
    row = entry("fixture:bad-value-date", "11.00").replace(
        "<ValDt><Dt>2026-05-08</Dt></ValDt>", "<ValDt><Dt>2026-02-30</Dt></ValDt>"
    )
    response = preview(staff, statement(row))
    assert response.status_code == 200 and b"date" in response.content.lower()
    assert staff.post(url(), confirmation(response)).status_code in (200, 302, 303)
    assert not ledger()[0].objects.filter(reference="fixture:bad-value-date").exists()
    created = list(quarantine.objects.exclude(pk__in=before_ids).values())
    assert len(created) == 1 and "date" in created[0]["reason"].lower()
    numbers = totals(access(staff, "native-register"))
    assert (numbers["quarantine_count"], numbers["quarantine"], numbers["receipts"]) == (1, 11, 0)


def test_debug_downstream_preview_exception_is_private(statement_client, settings, monkeypatch, caplog):
    from uuid import uuid4

    from apps.admin_hub import statement_import_views
    from apps.billing import native_statement_import
    from tests.acceptance.w2_reconciliation.conftest import state

    staff = statement_client
    settings.DEBUG = True
    staff.raise_request_exception = False
    assert staff.get(url()).status_code == 200
    before = state()
    marker = uuid4().hex
    raw_marker = f"synthetic-raw-{marker}"
    exception_marker = f"synthetic-exception-{marker}"
    content = statement(entry("fixture:debug-safe")).replace(
        b"</GrpHdr>", f"<!--{raw_marker}--></GrpHdr>".encode()
    )
    parsed = []
    original = native_statement_import.preview_statement

    def observe_parse(*args, **kwargs):
        result = original(*args, **kwargs)
        parsed.append(True)
        return result

    def fail_after_parse(*args, **kwargs):
        raise RuntimeError(exception_marker)

    monkeypatch.setattr(native_statement_import, "preview_statement", observe_parse)
    monkeypatch.setattr(statement_import_views, "_base_context", fail_after_parse)
    with caplog.at_level("INFO"):
        response = preview(staff, content)
    assert parsed == [True]
    assert response.status_code == 500
    assert "no-store" in response.get("Cache-Control", "")
    assert b"Traceback" not in response.content and b"RuntimeError" not in response.content
    for secret in (raw_marker, exception_marker):
        assert secret not in response.content.decode() and secret not in caplog.text
    assert state() == before


@pytest.mark.parametrize("account", [ACCOUNT, "LV15HABA0000007654321"], ids=["configured", "other-fictional"])
@pytest.mark.django_db(transaction=True)
def test_fixture_prefixed_bank_identifier_is_quarantined_privately(statement_client, account):
    from tests.acceptance.w2_reconciliation.conftest import ledger
    from tests.acceptance.w2_register.test_register import access, totals

    staff = statement_client
    _, importer = grant("d7-fixture-account-importer", "import_native_statement", "retain_native_statement")
    _, viewer = grant("d7-fixture-account-viewer", "view_native_statement_import")
    quarantine = apps.get_model("billing", "NativeStatementQuarantine")
    imports = apps.get_model("billing", "NativeStatementImport")
    before_ids = set(quarantine.objects.values_list("pk", flat=True))
    before_imports = set(imports.objects.values_list("pk", flat=True))
    before_audits = set(AuditEvent.objects.values_list("pk", flat=True))
    before_receipts = list(ledger()[0].objects.order_by("pk").values())
    identifier = f"fixture:{account}"
    response = preview(importer, statement(entry(identifier, "13.00")))
    assert response.status_code == 200 and account not in response.content.decode()
    assert b"data-d7-quarantine" in response.content
    assert importer.post(url(), confirmation(response)).status_code in (200, 302, 303)
    assert list(ledger()[0].objects.order_by("pk").values()) == before_receipts
    created = list(quarantine.objects.exclude(pk__in=before_ids).values())
    assert len(created) == 1 and created[0]["reference"] and account not in repr(created)
    assert account not in repr(list(imports.objects.exclude(pk__in=before_imports).values()))
    assert account not in repr(list(AuditEvent.objects.exclude(pk__in=before_audits).values()))
    for client in (importer, viewer):
        page = client.get(url())
        assert page.status_code == 200 and account not in page.content.decode()
    report = access(staff, "native-register")
    export = access(staff, "native-register-export")
    assert report.status_code == export.status_code == 200
    assert account not in report.content.decode() and account not in export.content.decode()
    numbers = totals(report)
    assert (numbers["quarantine_count"], numbers["quarantine"]) == (1, 13)
