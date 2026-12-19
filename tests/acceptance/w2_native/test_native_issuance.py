"""Black-box W2 contract; all parties, numbers and dates are synthetic."""
import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from html.parser import HTMLParser
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pymupdf
import pytest
from django.contrib.auth import get_user_model
from django.db import connection, connections
from django.test import Client
from django.urls import NoReverseMatch, reverse

pytestmark = pytest.mark.django_db(transaction=True)
RIGA = ZoneInfo("Europe/Riga")
def browser_path():
    configured = os.environ.get("W2_CHROME_HEADLESS_SHELL")
    if configured is not None:
        path = Path(configured)
        if not path.is_file() or not os.access(path, os.X_OK):
            pytest.fail("W2_CHROME_HEADLESS_SHELL must name an executable file: " + configured)
        return str(path.resolve())
    candidate = shutil.which("chrome-headless-shell")
    if candidate:
        return candidate
    cache = Path.home() / ".cache/ms-playwright"
    for path in sorted(cache.glob("chromium_headless_shell-*/chrome-headless-shell-*/chrome-headless-shell"), reverse=True):
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    if os.environ.get("W2_STRICT_ACCEPTANCE") == "1":
        pytest.fail("W2 strict acceptance requires Chromium; set W2_CHROME_HEADLESS_SHELL")
    pytest.skip("Chromium unavailable; set W2_CHROME_HEADLESS_SHELL to run browser acceptance")


def url(name, *args):
    try:
        return reverse("billing:native-" + name, args=args)
    except NoReverseMatch:
        pytest.fail("W2 native staff URL contract is not implemented: " + name)


class Form(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inputs = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and attrs.get("name"):
            self.inputs[attrs["name"]] = attrs.get("value", "")


def body(response):
    return b"".join(response.streaming_content) if response.streaming else response.content


def pdf_text(data):
    assert data.startswith(b"%PDF-")
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        return " ".join(page.get_text() for page in doc)


@pytest.fixture
def scenario(settings, tmp_path):
    from apps.billing.models import BillingRecord, MembershipPlan
    from apps.members.models import Member
    from tests.support import make_guardian

    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path / "private"
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.TIME_ZONE = "Europe/Riga"
    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    guardian = make_guardian(full_name="Līga Parauga", email="synthetic@example.invalid")
    member = Member.objects.create(full_name="Rūdis Paraugs", guardian=guardian)
    plan = MembershipPlan.objects.create(name="Synthetic", season="2026/2027", annual_amount=Decimal("500"), installment_count=10, first_installment_month=1, payment_due_day=20, skip_months="7,12")
    record = BillingRecord.objects.create(member=member, plan=plan, season=plan.season, base_amount=Decimal("500"), discount_amount=Decimal("0"), final_amount=Decimal("500"), payment_mode=BillingRecord.PaymentMode.INSTALLMENTS, status=BillingRecord.Status.CONFIRMED, first_billing_month="2026-01", scheduled_installment_count=10)
    staff = get_user_model().objects.create_superuser(username="w2staff", password="synthetic")
    client = Client(enforce_csrf_checks=True)
    client.force_login(staff)
    return record, client, tmp_path


def preview(client, record, month):
    response = client.get(url("preview", record.pk), {"month": month})
    assert response.status_code == 200
    form = Form()
    form.feed(response.content.decode())
    assert form.inputs.get("preview_token"), "preview must contain a signed stale-input token"
    assert form.inputs.get("csrfmiddlewaretoken"), "confirmation form must carry CSRF"
    return response, form.inputs


def confirm(client, record, inputs):
    return client.post(url("confirm", record.pk), inputs)


def issue(client, record, month):
    _, inputs = preview(client, record, month)
    response = confirm(client, record, inputs)
    assert response.status_code in (200, 302, 303)
    download = response.get("Location") or url("download", response.json()["id"])
    result = client.get(download)
    assert result.status_code == 200
    return inputs, download, body(result), result


def frozen(date):
    return patch("django.utils.timezone.now", return_value=datetime.fromisoformat(date).replace(tzinfo=RIGA))


def snapshot(record):
    from apps.billing.models import BillingInvoice, BillingRecord
    return (list(BillingRecord.objects.filter(pk=record.pk).values()), list(BillingInvoice.objects.filter(billing_record=record).values()))


@pytest.mark.parametrize(("instant", "month", "due"), [
    ("2026-05-09T12:00:00", "2026-05", "10.05.2026"),
    ("2026-05-09T12:00:00", "2026-06", "10.06.2026"),
    ("2026-05-10T12:00:00", "2026-05", "10.06.2026"),
    ("2026-06-11T12:00:00", "2026-05", "10.07.2026"),
    ("2026-11-10T12:00:00", "2026-11", "10.12.2026"),
    ("2026-12-20T12:00:00", "2026-11", "10.01.2027"),
])
def test_coverage_due_dates_and_snapshot(scenario, instant, month, due):
    record, client, _ = scenario
    before = snapshot(record)
    with frozen(instant):
        response, _ = preview(client, record, month)
        assert snapshot(record) == before
        _, _, data, _ = issue(client, record, month)
    text = pdf_text(data)
    assert month in text and due in text
    assert re.search(r"50[,.]00", text)
    assert "TEST-W2" in text and "Rūdis Paraugs" in text
    assert snapshot(record) == before


def test_zero_and_excluded_month(scenario):
    record, client, _ = scenario
    record.final_amount = Decimal("0")
    record.discount_amount = Decimal("500")
    record.save()
    with frozen("2026-06-01T12:00:00"):
        assert client.get(url("preview", record.pk), {"month": "2026-07"}).status_code in (400, 404, 409, 422)
        _, _, data, _ = issue(client, record, "2026-06")
    assert re.search(r"0[,.]00", pdf_text(data))


def test_duplicate_stale_immutable_and_private(scenario):
    record, client, _ = scenario
    with frozen("2026-05-09T12:00:00"):
        inputs, download, data, response = issue(client, record, "2026-05")
        assert "no-store" in response.get("Cache-Control", "")
        again = confirm(client, record, inputs)
        assert again.status_code in (200, 302, 303)
        assert body(client.get(download)) == data
        _, stale = preview(client, record, "2026-06")
        record.final_amount = Decimal("400")
        record.save(update_fields=["final_amount"])
        assert confirm(client, record, stale).status_code in (400, 409, 422)
        record.member.full_name = "Changed Synthetic"
        record.member.save(update_fields=["full_name"])
        assert body(client.get(download)) == data
        assert body(client.get(download)) == data


def test_access_post_csrf_and_audit(scenario):
    record, client, _ = scenario
    with frozen("2026-05-09T12:00:00"):
        inputs, download, _, _ = issue(client, record, "2026-05")
        assert client.get(url("confirm", record.pk)).status_code == 405
        assert client.post(url("confirm", record.pk), {"preview_token": inputs["preview_token"]}).status_code == 403
        anonymous = Client()
        outsider = get_user_model().objects.create_user(username="outsider", is_staff=True)
        unauthorized = Client()
        unauthorized.force_login(outsider)
        for c in (anonymous, unauthorized):
            for response in (c.get(url("preview", record.pk), {"month": "2026-05"}), c.post(url("confirm", record.pk), inputs), c.get(download)):
                assert response.status_code in (302, 403, 404)
        from apps.core.models import AuditEvent
        assert AuditEvent.objects.filter().exists(), "issuance and download must be audited"


def test_failure_retry_is_atomic(scenario):
    record, client, root = scenario
    with frozen("2026-05-09T12:00:00"):
        _, inputs = preview(client, record, "2026-05")
        # The renderer boundary is deliberately exposed for failure injection.
        with patch("apps.billing.native_issuance.render_pdf", side_effect=RuntimeError("synthetic render failure")):
            client.raise_request_exception = False
            failed = confirm(client, record, inputs)
            assert failed.status_code >= 500
        assert not list(root.rglob("*.pdf"))
        retry = confirm(client, record, inputs)
        assert retry.status_code in (200, 302, 303)
        download = retry.get("Location") or url("download", retry.json()["id"])
        assert body(client.get(download)).startswith(b"%PDF-")


def test_external_boundaries_and_logs(scenario, monkeypatch, caplog):
    from apps.integrations import invoice_platform
    def forbidden(*args, **kwargs):
        pytest.fail("native issuance invoked an external side effect")
    monkeypatch.setattr("requests.sessions.Session.request", forbidden)
    monkeypatch.setattr("django.core.mail.get_connection", forbidden)
    monkeypatch.setattr("django_q.tasks.async_task", forbidden)
    for name in ("ensure_product", "ensure_client", "create_invoice", "fetch_invoice_payment", "email_invoice", "archive_invoice", "cancel_invoice", "create_credit_note", "apply_credit_to_invoice"):
        monkeypatch.setattr(invoice_platform, name, forbidden)
    record, client, _ = scenario
    with caplog.at_level("DEBUG"), frozen("2026-05-09T12:00:00"):
        issue(client, record, "2026-05")
    assert "Rūdis Paraugs" not in caplog.text
    assert "Līga Parauga" not in caplog.text


def test_preview_browser_dom(scenario, tmp_path):
    browser = browser_path()
    record, client, _ = scenario
    with frozen("2026-05-09T12:00:00"):
        response, _ = preview(client, record, "2026-05")
    page = tmp_path / "preview.html"
    page.write_bytes(response.content)
    result = subprocess.run([browser, "--no-sandbox", "--disable-gpu", "--dump-dom", page.as_uri()], capture_output=True, text=True, timeout=30, check=True)
    assert "Rūdis Paraugs" in result.stdout
    assert "2026-05" in result.stdout
    assert 'name="preview_token"' in result.stdout
    assert re.search(r'<form[^>]+method="post"', result.stdout, re.I)


def test_parallel_confirmation_postgresql(scenario):
    if connection.vendor == "sqlite" and os.environ.get("W2_STRICT_ACCEPTANCE") != "1":
        pytest.skip("PostgreSQL required for concurrency acceptance")
    assert connection.vendor == "postgresql", "This acceptance requires a dedicated PostgreSQL test database; SQLite cannot test locking"
    record, client, _ = scenario
    with frozen("2026-05-09T12:00:00"):
        _, inputs = preview(client, record, "2026-05")
        cookie = client.cookies["sessionid"].value
        csrf = client.cookies["csrftoken"].value
        barrier = Barrier(2)
        def worker():
            connections.close_all()
            c = Client(enforce_csrf_checks=True)
            c.cookies["sessionid"] = cookie
            c.cookies["csrftoken"] = csrf
            try:
                barrier.wait(timeout=10)
                r = confirm(c, record, inputs)
                assert r.status_code in (200, 302, 303)
                location = r.get("Location") or url("download", r.json()["id"])
                return location, body(c.get(location))
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: worker(), range(2)))
    assert outcomes[0] == outcomes[1]
    assert outcomes[0][1].startswith(b"%PDF-")


def test_migration_chain_and_legacy_backfill():
    from django.db import transaction
    from uuid import uuid4
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connection)
    old = ("billing", "0015_billingrecord_scheduled_installment_count")
    covered = ("billing", "0016_billinginvoice_covered_month")
    native = ("billing", "0017_native_issuance")
    assert covered in executor.loader.disk_migrations, "billing 0016 covered-month migration is missing"
    assert native in executor.loader.disk_migrations, "billing 0017 native migration is missing"
    assert covered in executor.loader.disk_migrations[native].dependencies
    assert old in executor.loader.disk_migrations[covered].dependencies
    # DEC-6 creates a privileged role in irreversible migration 0027.
    # Exercise a real forward upgrade without unwinding the shared test DB.
    if connection.vendor != "postgresql":
        pytest.skip("The isolated migration schema requires PostgreSQL")
    schema = connection.ops.quote_name("w2_upgrade_" + uuid4().hex)
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute(f"CREATE SCHEMA {schema}")
            cursor.execute(f"SET LOCAL search_path TO {schema}")
            cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
        executor = MigrationExecutor(connection)
        executor.migrate([old])
        old_apps = executor.loader.project_state([old]).apps
        guardian = old_apps.get_model("members", "Guardian").objects.create(full_name="Legacy Guardian")
        member = old_apps.get_model("members", "Member").objects.create(full_name="Legacy Member", guardian=guardian)
        plan = old_apps.get_model("billing", "MembershipPlan").objects.create(name="Legacy", season="2026/2027")
        record = old_apps.get_model("billing", "BillingRecord").objects.create(
            member=member, plan=plan, season=plan.season, base_amount=Decimal("37.25"), final_amount=Decimal("37.25")
        )
        invoice = old_apps.get_model("billing", "BillingInvoice").objects.create(
            billing_record_id=record.pk, sequence=99, due_date="2026-05-20", amount=Decimal("37.25")
        )
        executor = MigrationExecutor(connection)
        executor.migrate([covered])
        new_apps = executor.loader.project_state([covered]).apps
        migrated = new_apps.get_model("billing", "BillingInvoice").objects.get(pk=invoice.pk)
        assert str(migrated.covered_month)[:7] == "2026-05"
        assert migrated.amount == Decimal("37.25")
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        from apps.billing.models import BillingInvoice, NativeReceiptReview, NativePayerLink
        assert BillingInvoice.objects.get(pk=invoice.pk).covered_month == migrated.covered_month
        assert not NativeReceiptReview.objects.exists()
        assert not NativePayerLink.objects.exists()
        transaction.set_rollback(True)


def test_stored_covered_month_and_amount_survive_different_due_month(scenario):
    from apps.billing.models import BillingInvoice

    record, client, _ = scenario
    assert any(field.name == "covered_month" for field in BillingInvoice._meta.fields), "billing 0016 covered_month is missing"
    field = BillingInvoice._meta.get_field("covered_month")
    covered = "2026-05-01" if field.get_internal_type() == "DateField" else "2026-05"
    invoice = BillingInvoice.objects.create(
        billing_record=record, sequence=5, covered_month=covered,
        due_date="2026-06-10", amount=Decimal("37.25"),
    )
    with frozen("2026-05-09T12:00:00"):
        response, _ = preview(client, record, "2026-05")
        assert "2026-05" in response.content.decode()
        assert re.search(r"37[,.]25", response.content.decode())
        _, _, data, _ = issue(client, record, "2026-05")
    text = pdf_text(data)
    assert "2026-05" in text
    assert re.search(r"37[,.]25", text)
    invoice.refresh_from_db()
    assert str(invoice.covered_month)[:7] == "2026-05"
    assert str(invoice.due_date) == "2026-06-10"
    assert invoice.amount == Decimal("37.25")
