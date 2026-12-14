"""Frozen black-box contract for staff-confirmed native TEST batches."""
import hashlib
import json
import re
import subprocess
import sys
import types
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.db import connection, connections
from django.test import Client
from django.http import HttpResponse
from django.middleware.csrf import get_token
from django.test import override_settings
from django.urls import include, path, reverse
from django.views.decorators.csrf import csrf_protect

from tests.acceptance.w2_native.test_native_issuance import (
    Form, browser_path, frozen, preview as individual_preview, confirm as individual_confirm,
)
from tests.support import make_guardian

pytest_plugins = ("tests.acceptance.w2_native.test_native_issuance",)
pytestmark = pytest.mark.django_db(transaction=True)
MONTH = "2027-01"
NOW = "2027-01-05T12:00:00"


@pytest.fixture
def batch(scenario):
    from apps.billing.models import BillingRecord
    from apps.members.models import Member

    first, staff, root = scenario
    # Session expiry is computed on login, so login must use the same test clock.
    with frozen(NOW):
        staff.force_login(get_user_model().objects.get(username="w2staff"))
    first.first_billing_month = MONTH
    first.base_amount = first.final_amount = Decimal("1000")
    first.save()
    records = [first]
    for index, status in [(2, "confirmed"), (3, "confirmed"), (4, "draft")]:
        guardian = make_guardian(full_name=f"Synthetic Guardian {index}", email=f"batch{index}@example.invalid")
        member = Member.objects.create(full_name=f"Synthetic Child {index}", guardian=guardian)
        records.append(BillingRecord.objects.create(
            member=member, plan=first.plan, season=first.season,
            base_amount=Decimal("500"), discount_amount=Decimal("0"),
            final_amount=Decimal("500"), payment_mode="installments", status=status,
            first_billing_month=MONTH, scheduled_installment_count=10,
        ))
    return records, staff, root


def batch_url(name):
    return reverse("admin_hub:native-batch-" + name)


def fields(response):
    parsed = Form()
    parsed.feed(response.content.decode())
    assert parsed.inputs.get("csrfmiddlewaretoken")
    assert parsed.inputs.get("preview_token")
    return parsed.inputs


def preview(staff, records):
    response = staff.get(batch_url("preview"), {"month": MONTH, "records": [r.pk for r in records]})
    assert response.status_code == 200
    return response, fields(response)


def confirm(staff, data):
    return staff.post(batch_url("confirm"), data, follow=True)


def dom(response, tmp_path, name):
    page = tmp_path / (name + ".html")
    page.write_bytes(response.content)
    return subprocess.run([browser_path(), "--no-sandbox", "--disable-gpu", "--dump-dom", page.as_uri()],
                          capture_output=True, text=True, timeout=30, check=True).stdout


def docs():
    from apps.billing.models import NativeInvoiceDocument
    return NativeInvoiceDocument.objects.order_by("billing_record_id")


def row(html, name):
    rows = re.findall(r"<tr\b[^>]*>.*?</tr>", html, re.I | re.S)
    return next((r for r in rows if name in r), "")


def test_baseline_hub_entry_authenticated(batch):
    _, staff, _ = batch
    with frozen(NOW):
        response = staff.get(reverse("admin_hub:invoices"))
    assert response.status_code == 200, "the frozen-clock staff session must reach the Hub"
    assert b'<html' in response.content.lower()


def browser_journey(batch, live_server, *, baseline=False):
    """Drive same-origin iframe navigations with a real Chromium process."""
    records, staff, _ = batch
    entry_url = reverse("admin_hub:invoices")
    preview_url = "" if baseline else batch_url("preview")
    confirm_url = "" if baseline else batch_url("confirm")
    session = staff.cookies["sessionid"].value
    script = """
    <iframe id="hub"></iframe><pre id="out">waiting</pre>
    <script>
    const frame = document.getElementById('hub'), out = document.getElementById('out');
    const selected = IDS, entry = ENTRY, preview = PREVIEW, confirm = CONFIRM, baseline = __BASELINE_FLAG__;
    let stage = 0;
    function fail(message) { out.textContent = 'ERROR: ' + message; }
    frame.onload = () => { try {
      const doc = frame.contentDocument;
      if (!doc || frame.contentWindow.location.href === 'about:blank') return;
      if (stage === 0) {
        if (frame.contentWindow.location.pathname !== entry) return fail('Hub redirected to ' + frame.contentWindow.location.pathname);
        if (baseline) { stage = 4; frame.src = '/__w2_batch_csrf__/'; return; }
        const link = [...doc.querySelectorAll('a')].find(a => new URL(a.href).pathname === preview);
        if (!link) return fail('batch entry link missing');
        stage = 1; link.click();
      } else if (stage === 1) {
        const form = [...doc.forms].find(f => new URL(f.action).pathname === preview);
        if (!form) return fail('selection form missing');
        const month = form.querySelector('[name=month]');
        if (!month) return fail('month control missing');
        month.value = '2027-01';
        for (const id of selected) {
          const box = [...form.querySelectorAll('[name=records]')].find(e => e.value === id);
          if (!box || box.disabled) return fail('selectable record missing: ' + id);
          box.checked = true;
        }
        stage = 2; form.requestSubmit();
      } else if (stage === 2) {
        const form = [...doc.forms].find(f => new URL(f.action).pathname === confirm);
        if (!form || form.method.toLowerCase() !== 'post' || !form.querySelector('[name=preview_token]') || !form.querySelector('[name=csrfmiddlewaretoken]')) return fail('confirmation form or CSRF token missing');
        if (!doc.body.textContent.includes('Rūdis Paraugs') || !doc.body.textContent.includes('Synthetic Child 2')) return fail('preview rows missing');
        stage = 3; form.requestSubmit();
      } else if (stage === 3) {
        out.textContent = 'COMPLETE ' + doc.body.textContent;
      } else if (stage === 4) {
        const form = doc.querySelector('form');
        if (!form || !form.querySelector('[name=csrfmiddlewaretoken]')) return fail('CSRF form missing');
        stage = 5; form.requestSubmit();
      } else if (stage === 5) {
        if (doc.body.textContent !== 'CSRF_OK') return fail('CSRF POST rejected');
        stage = 6;
        fetch('/__w2_batch_csrf__/', {method: 'POST', credentials: 'same-origin'})
          .then(response => { if (response.status !== 403) return fail('missing CSRF token accepted');
                              out.textContent = 'BASELINE_OK CSRF_OK'; })
          .catch(error => fail(String(error)));
      }
    } catch (error) { fail(String(error)); } };
    frame.src = entry;
    </script>
    """.replace("IDS", json.dumps([str(r.pk) for r in records[:2]])).replace(
        "ENTRY", json.dumps(entry_url)
    ).replace("PREVIEW", json.dumps(preview_url)).replace("CONFIRM", json.dumps(confirm_url)).replace("__BASELINE_FLAG__", json.dumps(baseline))

    def bootstrap(request):
        response = HttpResponse(script)
        response.set_cookie("sessionid", session, httponly=True, samesite="Lax")
        return response

    @csrf_protect
    def csrf_probe(request):
        if request.method == "POST":
            return HttpResponse("CSRF_OK")
        token = get_token(request)
        return HttpResponse(f'<form method="post"><input name="csrfmiddlewaretoken" value="{token}"></form>')

    module = types.ModuleType("w2_batch_test_urls")
    module.urlpatterns = [path("__w2_batch_browser__/", bootstrap), path("__w2_batch_csrf__/", csrf_probe), path("", include("fk_cesis_mms.urls"))]
    sys.modules[module.__name__] = module
    try:
        with override_settings(ROOT_URLCONF=module.__name__, X_FRAME_OPTIONS="SAMEORIGIN"), frozen(NOW):
            result = subprocess.run(
                [browser_path(), "--no-sandbox", "--disable-gpu", "--virtual-time-budget=15000",
                 "--dump-dom", live_server.url + "/__w2_batch_browser__/"],
                capture_output=True, text=True, timeout=45, check=True,
            )
        return result.stdout
    finally:
        del sys.modules[module.__name__]


def test_browser_baseline_authenticated_and_csrf(batch, live_server):
    dom = browser_journey(batch, live_server, baseline=True)
    assert '<pre id="out">BASELINE_OK CSRF_OK</pre>' in dom, dom


def test_browser_submits_selection_and_confirmation(batch, live_server):
    dom = browser_journey(batch, live_server)
    assert '<pre id="out">COMPLETE ' in dom, dom
    assert all(name in dom for name in ("Rūdis Paraugs", "Synthetic Child 2"))
    assert docs().filter(covered_month=MONTH).count() == 2


def test_preview_confirm_replay_browser_and_no_egress(batch, tmp_path, monkeypatch):
    from apps.billing.models import NativeInvoiceDeliveryAttempt
    from apps.core.models import AuditEvent
    from apps.integrations import invoice_platform
    records, staff, _ = batch
    def forbidden(*args, **kwargs):
        pytest.fail("batch reached a delivery or provider boundary")
    monkeypatch.setattr("requests.sessions.Session.request", forbidden)
    monkeypatch.setattr("django.core.mail.get_connection", forbidden)
    monkeypatch.setattr("django_q.tasks.async_task", forbidden)
    for name in ("ensure_product", "ensure_client", "create_invoice", "email_invoice"):
        monkeypatch.setattr(invoice_platform, name, forbidden)
    before = list(type(records[0]).objects.order_by("pk").values())
    audit_before = AuditEvent.objects.count()
    with frozen(NOW):
        entry = staff.get(reverse("admin_hub:invoices"))
        assert entry.status_code == 200 and batch_url("preview") in dom(entry, tmp_path, "entry")
        page, data = preview(staff, [records[0], records[1], records[3]])
        html = dom(page, tmp_path, "preview")
        for value in ("Rūdis Paraugs", "Synthetic Child 2", "Synthetic Child 4", MONTH, "10.01.2027", "preview_token", "csrfmiddlewaretoken"):
            assert value in html
        for amount in ("100", "50", "150"):
            assert re.search(rf"(?<!\d){amount}[,.]00(?!\d)", html)
        assert re.search(r"(?<!\d)100[,.]00(?!\d)", row(html, "Rūdis Paraugs"))
        assert re.search(r"(?<!\d)50[,.]00(?!\d)", row(html, "Synthetic Child 2"))
        assert re.search(r"draft|sagatav|neapstiprin", row(html, "Synthetic Child 4"), re.I)
        assert not docs().exists() and AuditEvent.objects.count() == audit_before
        assert list(type(records[0]).objects.order_by("pk").values()) == before
        result = confirm(staff, data)
        assert result.status_code == 200
        result_html = dom(result, tmp_path, "result")
        assert all(name in result_html for name in ("Rūdis Paraugs", "Synthetic Child 2", "Synthetic Child 4"))
        for name in ("Rūdis Paraugs", "Synthetic Child 2"):
            assert re.search(r"issued|izsnieg", row(result_html, name), re.I)
        assert re.search(r"skipped|izlaist|neizsnieg|sagatav", row(result_html, "Synthetic Child 4"), re.I)
        issued = list(docs())
        assert len(issued) == 2 and sum(d.amount for d in issued) == Decimal("150")
        assert {d.billing_record_id for d in issued} == {records[0].pk, records[1].pk}
        assert all(d.covered_month == MONTH and d.series.startswith("TEST") for d in issued)
        assert len({d.number_display for d in issued}) == 2
        originals = [(d.number_display, bytes(d.pdf_bytes), d.sha256) for d in issued]
        assert all(pdf.startswith(b"%PDF-") and hashlib.sha256(pdf).hexdigest() == digest for _, pdf, digest in originals)
        replay = confirm(staff, data)
        assert replay.status_code == 200
        for name in ("Rūdis Paraugs", "Synthetic Child 2"):
            assert re.search(r"already|jau", row(replay.content.decode(), name), re.I)
        assert re.search(r"skipped|izlaist|neizsnieg|sagatav", row(replay.content.decode(), "Synthetic Child 4"), re.I)
        assert [(d.number_display, bytes(d.pdf_bytes), d.sha256) for d in docs()] == originals
    assert not NativeInvoiceDeliveryAttempt.objects.exists()
    assert list(type(records[0]).objects.order_by("pk").values()) == before
    events = AuditEvent.objects.filter(action="native_invoice_issued")
    assert events.count() == 2
    for document in issued:
        assert events.filter(target_type="nativeinvoicedocument", target_id=str(document.pk)).count() == 1


def test_permission_csrf_and_series(batch, settings):
    records, staff, _ = batch
    with frozen(NOW):
        _, data = preview(staff, records[:2])
        assert staff.post(batch_url("confirm"), {}).status_code == 403
        user = get_user_model().objects.create_user(username="batch-denied", is_staff=True)
        denied = Client(enforce_csrf_checks=True)
        denied.force_login(user)
        denied.cookies["csrftoken"] = staff.cookies["csrftoken"].value
        assert denied.post(batch_url("confirm"), data).status_code in (403, 404)
        settings.NATIVE_INVOICE_SERIES = ""
        assert staff.post(batch_url("confirm"), data).status_code in (400, 403, 404, 409, 422)
        assert not docs().exists()


def test_stale_and_failure_recovery(batch):
    records, staff, _ = batch
    with frozen(NOW):
        _, data = preview(staff, records[:2])
        records[0].final_amount = Decimal("900")
        records[0].save(update_fields=["final_amount"])
        response = confirm(staff, data)
        assert response.status_code in (200, 409, 422)
        assert re.search(r"stale|changed|mainīj|novecoj", row(response.content.decode(), "Rūdis Paraugs"), re.I)
        assert not docs().filter(billing_record=records[0]).exists()
        _, fresh = preview(staff, [records[0]])
        with patch("apps.billing.native_issuance.render_pdf", side_effect=RuntimeError("synthetic failure")):
            failure = confirm(staff, fresh)
        assert failure.status_code == 200
        assert re.search(r"failed|error|kļūd|neizdev", row(failure.content.decode(), "Rūdis Paraugs"), re.I)
        assert not docs().filter(billing_record=records[0]).exists()
        assert confirm(staff, fresh).status_code == 200
        assert docs().filter(billing_record=records[0], covered_month=MONTH).count() == 1


def test_concurrent_individual_and_batch_postgresql(batch):
    records, staff, _ = batch
    assert connection.vendor == "postgresql" and connection.pg_version // 10000 == 18
    with frozen(NOW):
        _, batch_data = preview(staff, [records[0]])
        _, single_data = individual_preview(staff, records[0], MONTH)
        session, csrf = staff.cookies["sessionid"].value, staff.cookies["csrftoken"].value
        barrier = Barrier(2)
        def worker(kind):
            connections.close_all()
            client = Client(enforce_csrf_checks=True)
            client.cookies["sessionid"], client.cookies["csrftoken"] = session, csrf
            try:
                barrier.wait(timeout=10)
                return (confirm(client, batch_data) if kind == "batch" else individual_confirm(client, records[0], single_data)).status_code
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert all(code in (200, 302, 303) for code in pool.map(worker, ("batch", "single")))
        assert docs().filter(billing_record=records[0], covered_month=MONTH).count() == 1
