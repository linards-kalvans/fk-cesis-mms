"""Frozen local TEST delivery recovery contract; synthetic data only."""
import json
import subprocess
import sys
import types
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail
from django.db import connection, connections
from django.http import HttpResponse
from django.test import Client, override_settings
from django.urls import include, path, reverse
from django.utils import timezone

from tests.acceptance.w2_delivery.test_delivery import attempts, parent
from tests.acceptance.w2_hub.test_hub_native import route
from tests.acceptance.w2_native.test_native_issuance import Form, body, browser_path, frozen, issue

pytest_plugins = ("tests.acceptance.w2_hub.test_hub_native",)
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def recovery(hub):
    from apps.billing.models import NativeInvoiceDocument

    app, record, staff, owner = hub
    with frozen("2026-05-09T12:00:00"):
        _, _, pdf, _ = issue(staff, record, "2026-05")
    doc = NativeInvoiceDocument.objects.get(billing_record=record)
    return app, record, staff, owner, doc, pdf


def page(data):
    app, _, staff, _, doc, _ = data
    response = staff.get(route("delivery", app, doc))
    assert response.status_code == 200
    return response


def post(data, action, client=None):
    app, _, staff, _, doc, _ = data
    staff = client or staff
    parsed = Form()
    parsed.feed(page(data).content.decode())
    return staff.post(route("delivery", app, doc), {
        "csrfmiddlewaretoken": parsed.inputs["csrfmiddlewaretoken"],
        "action": action, "attempt_id": str(attempts(doc).get().pk),
    }, follow=True)


def initial(data, result):
    app, _, staff, _, doc, _ = data
    parsed = Form()
    parsed.feed(page(data).content.decode())
    with patch("apps.billing.native_delivery.send_test_message", side_effect=result) as sink:
        staff.post(route("delivery", app, doc), parsed.inputs)
        assert sink.call_count == 1
    return attempts(doc).get()


def rejected(data):
    from apps.billing.native_delivery import VerifiedSinkRejection

    return initial(data, VerifiedSinkRejection())


def test_known_rejection_retry_owner_and_replay(recovery):
    from apps.core.models import AuditEvent
    from tests.support import make_guardian

    app, _, staff, owner, doc, pdf = recovery
    rejected(recovery)
    before = AuditEvent.objects.filter(action="native_invoice_delivery").count()
    def sink(message):
        assert not connection.in_atomic_block
        assert AuditEvent.objects.filter(action="native_invoice_delivery").count() > before
        assert message.attachments[0][1] == pdf
        assert message.to == ["synthetic@example.invalid"]
        return 1
    with patch("apps.billing.native_delivery.send_test_message", side_effect=sink) as mock:
        assert post(recovery, "retry").status_code == 200
        post(recovery, "retry")
        assert mock.call_count == 1
    assert attempts(doc).count() == 1
    html = page(recovery).content.decode().lower()
    assert "rejected" in html and "synthetic" in html and "accepted" in html
    url = reverse("billing:native-parent-download", args=[doc.pk])
    response = owner.get(url)
    assert response.status_code == 200 and body(response) == pdf
    assert "no-store" in response.get("Cache-Control", "")
    other = make_guardian(full_name="Other Person", email="other@example.invalid")
    assert parent(other.parent_account).get(url).status_code in (403, 404)


def test_audit_failure_rolls_back_before_sink(recovery):
    rejected(recovery)
    from apps.billing import native_delivery
    with patch.object(native_delivery, "_audit_delivery", return_value=False), patch.object(native_delivery, "send_test_message") as sink:
        post(recovery, "retry")
        sink.assert_not_called()
    assert attempts(recovery[4]).count() == 1


def test_ambiguity_close_and_legacy_no_resend(recovery, caplog):
    from apps.core.models import AuditEvent
    _, _, _, owner, doc, _ = recovery
    with caplog.at_level("DEBUG"):
        attempt = initial(recovery, RuntimeError("secret raw exception"))
        with patch("apps.billing.native_delivery.send_test_message") as sink:
            post(recovery, "retry")
            post(recovery, "close")
            post(recovery, "close")
            post(recovery, "retry")
            sink.assert_not_called()
        html = page(recovery).content.decode().lower()
        assert "closed" in html and "accepted" not in html
        url = reverse("billing:native-parent-download", args=[doc.pk])
        assert owner.get(url).status_code in (403, 404)
        attempt.refresh_from_db()
        evidence = repr(list(AuditEvent.objects.values())) + caplog.text
        for secret in ("secret raw exception", "synthetic@example.invalid", "Līga Parauga", "Rūdis Paraugs", "https://club.example.invalid"):
            assert secret not in evidence


def test_stranded_pending_threshold_and_late_ack(recovery):
    from apps.billing.models import NativeInvoiceDeliveryAttempt
    from apps.billing import native_delivery
    _, _, _, _, doc, _ = recovery
    attempt = NativeInvoiceDeliveryAttempt.objects.create(document=doc, status="pending")
    with patch.object(native_delivery, "send_test_message") as sink:
        post(recovery, "close")
        assert "closed" not in page(recovery).content.decode().lower()
        NativeInvoiceDeliveryAttempt.objects.filter(pk=attempt.pk).update(created_at=timezone.now() - timedelta(days=30))
        post(recovery, "close")
        assert "closed" in page(recovery).content.decode().lower()
        # A late real acknowledgement must not be discarded or lead to another send.
        native_delivery._settle(attempt, "accepted", "")
        assert "accepted" in page(recovery).content.decode().lower()
        post(recovery, "retry")
        sink.assert_not_called()


def test_permissions_csrf_gate_series_and_revalidation(recovery, settings):
    app, record, staff, _, doc, _ = recovery
    rejected(recovery)
    url = route("delivery", app, doc)
    assert staff.post(url, {"action": "retry"}).status_code == 403
    user = get_user_model().objects.create_user(username="recovery-only", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="recover_native_invoice_delivery"))
    limited = Client(enforce_csrf_checks=True)
    limited.force_login(user)
    limited.cookies["csrftoken"] = staff.cookies["csrftoken"].value
    with patch("apps.billing.native_delivery.send_test_message") as sink:
        assert post(recovery, "retry", limited).status_code in (403, 404)
        settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
        assert staff.post(url, {"action": "retry", "csrfmiddlewaretoken": staff.cookies["csrftoken"].value}).status_code in (403, 404, 409)
        settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = True
        doc.series = "LIVE"
        doc.save(update_fields=["series"])
        post(recovery, "retry")
        doc.series = "TEST-W2"
        doc.pdf_bytes = b"tampered"
        doc.save(update_fields=["series", "pdf_bytes"])
        post(recovery, "retry")
        sink.assert_not_called()


def test_concurrent_retry_postgresql(recovery):
    assert connection.vendor == "postgresql", "strict acceptance requires PostgreSQL"
    rejected(recovery)
    app, _, staff, _, doc, _ = recovery
    url = route("delivery", app, doc)
    session, csrf = staff.cookies["sessionid"].value, staff.cookies["csrftoken"].value
    attempt_id = attempts(doc).get().pk
    barrier = Barrier(2)
    def worker(_):
        connections.close_all()
        client = Client(enforce_csrf_checks=True)
        client.cookies["sessionid"], client.cookies["csrftoken"] = session, csrf
        try:
            barrier.wait(timeout=10)
            return client.post(url, {"action": "retry", "attempt_id": attempt_id, "csrfmiddlewaretoken": csrf}).status_code
        finally:
            connections.close_all()
    with patch("apps.billing.native_delivery.send_test_message", return_value=1) as sink:
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(worker, range(2)))
        assert all(code in (200, 302, 303, 409) for code in results)
        assert sink.call_count == 1
    assert attempts(doc).count() == 1


def test_browser_hub_recovery_journey(recovery, live_server):
    app, _, staff, _, doc, _ = recovery
    initial(recovery, RuntimeError("synthetic ambiguous outcome"))
    entry = reverse("admin_hub:billing", args=[app.pk])
    delivery_url = route("delivery", app, doc)
    script = """<iframe id="hub"></iframe><pre id="out">waiting</pre><script>
    const f=document.getElementById('hub'), out=document.getElementById('out'); let stage=0;
    function fail(s){out.textContent='ERROR '+s}
    f.onload=()=>{try {const d=f.contentDocument;if(!d || f.contentWindow.location.href==='about:blank')return;
    if(stage===0){const a=[...d.querySelectorAll('a')].find(x=>new URL(x.href).pathname===DELIVERY);if(!a)return fail('entry link');stage=1;a.click()}
    else if(stage===1){const form=[...d.forms].find(x=>x.querySelector('[name=action][value=close]'));if(!form || !form.querySelector('[name=csrfmiddlewaretoken]'))return fail('close form');stage=2;form.requestSubmit(form.querySelector('[name=action][value=close]'))}
    else {out.textContent='COMPLETE '+d.body.textContent}}
    catch(e){fail(String(e))}};f.src=ENTRY;</script>""".replace("DELIVERY", json.dumps(delivery_url)).replace("ENTRY", json.dumps(entry))
    def bootstrap(request):
        response = HttpResponse(script)
        response.set_cookie("sessionid", staff.cookies["sessionid"].value, httponly=True, samesite="Lax")
        return response
    module = types.ModuleType("w2_recovery_browser_urls")
    module.urlpatterns = [path("__recovery_browser__/", bootstrap), path("", include("fk_cesis_mms.urls"))]
    sys.modules[module.__name__] = module
    try:
        with override_settings(ROOT_URLCONF=module.__name__, X_FRAME_OPTIONS="SAMEORIGIN"):
            result = subprocess.run([browser_path(), "--no-sandbox", "--disable-gpu", "--virtual-time-budget=15000", "--dump-dom", live_server.url + "/__recovery_browser__/"], capture_output=True, text=True, timeout=45, check=True)
        assert '<pre id="out">COMPLETE ' in result.stdout, result.stdout
        assert "closed" in result.stdout.lower()
        assert not mail.outbox
    finally:
        del sys.modules[module.__name__]
