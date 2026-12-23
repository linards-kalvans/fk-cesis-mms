"""Frozen D4 TEST-only contract. See ACCEPTANCE.md for the adapter API."""
import hashlib
import subprocess
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.db import connection
from django.urls import reverse

from tests.acceptance.w2_hub.test_hub_native import route
from tests.acceptance.w2_native.test_native_issuance import Form, body, browser_path, frozen, issue

pytest_plugins = ("tests.acceptance.w2_hub.test_hub_native",)
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def issued(hub, settings):
    from apps.billing.models import NativeInvoiceDocument

    app, record, staff, owner = hub
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = True
    record.final_amount = Decimal("100.00")
    record.base_amount = Decimal("100.00")
    record.scheduled_installment_count = 1
    record.first_billing_month = "2026-05"
    record.save()
    with frozen("2026-05-09T12:00:00"):
        _, _, pdf, _ = issue(staff, record, "2026-05")
    return app, record, staff, owner, NativeInvoiceDocument.objects.get(billing_record=record), pdf


def correction_url(data):
    return route("correction", data[0], data[4])


def post_preview(client, endpoint, payload):
    page = client.get(endpoint)
    if page.status_code != 200:
        return page
    form = Form()
    form.feed(page.content.decode())
    assert form.inputs.get("csrfmiddlewaretoken")
    return client.post(endpoint, {"csrfmiddlewaretoken": form.inputs["csrfmiddlewaretoken"], "intent": "preview", **payload})


def preview(data, amount="20.00", kind="credit", reason="synthetic confidential reason"):
    response = post_preview(data[2], correction_url(data), {"kind": kind, "amount": amount, "reason": reason})
    assert response.status_code == 200
    assert "no-store" in response.get("Cache-Control", "")
    form = Form()
    form.feed(response.content.decode())
    assert form.inputs.get("preview_token") and form.inputs.get("csrfmiddlewaretoken")
    form.inputs["intent"] = "confirm"
    return response, form.inputs


def verified_zero(doc, staff):
    # Trusted process-owned allowlist binds this synthetic fixture to one document.
    from django.conf import settings
    from apps.billing.native_corrections import record_synthetic_zero_evidence
    settings.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES = {
        str(doc.pk): {"fixture:verified-zero-1": "verified_zero", "fixture:conflict": "unknown",
                      "fixture:later-unknown": "unknown"}}
    evidence = record_synthetic_zero_evidence(document=doc, actor=staff, source_id="fixture:verified-zero-1")
    assert evidence.document_id == doc.pk and evidence.source_id == "fixture:verified-zero-1"
    assert evidence.actor_id == staff.pk and evidence.state == "verified_zero"
    return evidence


def test_credit_immutable_replay_and_audit(issued, caplog):
    from apps.billing.models import NativeInvoiceCorrection
    from apps.core.models import AuditEvent

    app, record, client, _, doc, pdf = issued
    from django.contrib.auth import get_user_model
    verified_zero(doc, get_user_model().objects.get(username="w2staff"))
    _, inputs = preview(issued)
    before = bytes(pdf)
    original_snapshot = snapshot(doc)
    audit_before = AuditEvent.objects.filter(action="native_invoice_correction").count()
    assert client.post(correction_url(issued), inputs).status_code in (200, 302, 303)
    audit_after = AuditEvent.objects.filter(action="native_invoice_correction").count()
    assert audit_after == audit_before + 1
    assert client.post(correction_url(issued), inputs).status_code in (200, 302, 303, 409)
    assert AuditEvent.objects.filter(action="native_invoice_correction").count() == audit_after
    events = NativeInvoiceCorrection.objects.filter(document=doc)
    assert events.count() == 1
    audit_event = AuditEvent.objects.get(action="native_invoice_correction", target_type="native_invoice_correction", target_id=str(events.get().pk))
    assert audit_event.actor_id == actor().pk
    assert events.get().amount == Decimal("20.00")
    assert events.get().actor_id == actor().pk
    assert events.get().reason == "synthetic confidential reason"
    from apps.billing.native_corrections import outstanding
    assert outstanding(doc) == Decimal("80.00")
    doc.refresh_from_db()
    assert snapshot(doc) == original_snapshot
    assert doc.sha256 == hashlib.sha256(before).hexdigest()
    assert body(client.get(route("download", app, doc))) == before
    response = client.post(f"/admin/billing/nativeinvoicedocument/{doc.pk}/delete/", {"post": "yes"})
    assert response.status_code in (403, 404, 405)
    assert type(doc).objects.filter(pk=doc.pk).exists()
    assert "synthetic confidential reason" not in caplog.text
    audit = str(list(AuditEvent.objects.values()))
    for secret in ("synthetic confidential reason", "Līga Parauga", "Rūdis Paraugs", "%PDF-"):
        assert secret not in audit


def test_unverified_payment_evidence_fails_closed(issued):
    from apps.billing.models import NativeInvoiceCorrection
    response = post_preview(issued[2], correction_url(issued), {"kind": "credit", "amount": "20.00", "reason": "test"})
    assert response.status_code in (400, 403, 409, 422)
    denied(post_preview(issued[2], correction_url(issued), {"kind": "void", "amount": "100.00", "reason": "test"}))
    assert not NativeInvoiceCorrection.objects.filter(document=issued[4]).exists()


def test_browser_preview_has_amount_reason_and_confirmation(issued, live_server, settings):
    """Chromium submits both real CSRF-protected Hub forms to the live server."""
    import json
    import sys
    import types
    from django.contrib.auth import login
    from django.http import HttpResponse
    from django.urls import include, path
    from apps.billing.native_corrections import outstanding

    verified_zero(issued[4], actor())
    endpoint = correction_url(issued)
    code = """
    (async () => {
      const fail = s => { document.body.textContent = 'FAILED: ' + s; };
      try {
        let response = await fetch(ENDPOINT, {credentials: 'same-origin'});
        if (!response.ok) return fail('entry ' + response.status);
        let entry = new DOMParser().parseFromString(await response.text(), 'text/html');
        let form = entry.querySelector('form[data-d4-preview]');
        if (!form) return fail('missing preview form');
        let data = new FormData(form);
        data.set('intent', 'preview'); data.set('kind', 'credit');
        data.set('amount', '20.00'); data.set('reason', 'synthetic browser reason');
        response = await fetch(new URL(form.getAttribute('action'), location.href),
          {method:'POST', body:data, credentials:'same-origin'});
        if (!response.ok) return fail('preview ' + response.status);
        let html = await response.text();
        if (!(html.includes('20.00') || html.includes('20,00'))) return fail('missing amount');
        if (!html.includes('synthetic browser reason')) return fail('missing reason');
        let preview = new DOMParser().parseFromString(html, 'text/html');
        form = preview.querySelector('form[data-d4-confirm]');
        if (!form || !form.querySelector('[name=preview_token]') ||
            !form.querySelector('[name=csrfmiddlewaretoken]')) return fail('missing confirm form');
        data = new FormData(form); data.set('intent','confirm');
        response = await fetch(new URL(form.getAttribute('action'), location.href),
          {method:'POST', body:data, credentials:'same-origin'});
        if (!response.ok) return fail('confirm ' + response.status);
        document.body.textContent = 'BROWSER_PREVIEW_AND_CONFIRM_OK';
      } catch (e) { fail(String(e)); }
    })();
    """.replace("ENDPOINT", json.dumps(endpoint))
    def bootstrap(request):
        login(request, actor(), backend="django.contrib.auth.backends.ModelBackend")
        return HttpResponse("<html><body>RUNNING<script>" + code + "</script></body></html>")
    module = types.ModuleType("d4_acceptance_browser_urls")
    module.urlpatterns = [path("__d4_browser__/", bootstrap), path("", include("fk_cesis_mms.urls"))]
    sys.modules[module.__name__] = module
    settings.ROOT_URLCONF = module.__name__
    try:
        result = subprocess.run([browser_path(), "--no-sandbox", "--disable-gpu",
                                 "--virtual-time-budget=15000", "--dump-dom",
                                 live_server.url + "/__d4_browser__/"],
                                capture_output=True, text=True, timeout=40, check=True)
        assert "BROWSER_PREVIEW_AND_CONFIRM_OK" in result.stdout, result.stdout
        assert corrections(issued[4]).count() == 1
        assert corrections(issued[4]).get().amount == Decimal("20.00")
        assert corrections(issued[4]).get().reason == "synthetic browser reason"
        assert outstanding(issued[4]) == Decimal("80.00")
    finally:
        sys.modules.pop(module.__name__, None)


def test_confirm_rollback_and_stale_preview(issued):
    from django.contrib.auth import get_user_model
    from apps.billing.models import NativeInvoiceCorrection
    from apps.billing.native_corrections import outstanding
    from apps.core.models import AuditEvent

    verified_zero(issued[4], get_user_model().objects.get(username="w2staff"))
    _, first = preview(issued, "20.00")
    before = AuditEvent.objects.count()
    with patch("apps.billing.native_corrections.append_correction_audit", side_effect=RuntimeError("precommit failure")):
        with pytest.raises(RuntimeError):
            issued[2].post(correction_url(issued), first)
    assert not NativeInvoiceCorrection.objects.filter(document=issued[4]).exists()
    assert outstanding(issued[4]) == Decimal("100.00")
    assert AuditEvent.objects.count() == before
    _, second = preview(issued, "30.00")
    assert issued[2].post(correction_url(issued), second).status_code in (200, 302, 303)
    assert issued[2].post(correction_url(issued), first).status_code in (400, 409, 422)
    assert NativeInvoiceCorrection.objects.filter(document=issued[4]).count() == 1


def test_requires_postgresql():
    assert connection.vendor == "postgresql", "D4 acceptance requires disposable PostgreSQL"
    assert connection.pg_version // 10000 == 18, "D4 acceptance requires PostgreSQL 18"


def snapshot(doc):
    return {f.attname: bytes(value) if isinstance(value, memoryview) else value
            for f in doc._meta.concrete_fields
            if (value := getattr(doc, f.attname)) is not None} | {
                f.attname: None for f in doc._meta.concrete_fields if getattr(doc, f.attname) is None}


def actor():
    from django.contrib.auth import get_user_model
    return get_user_model().objects.get(username="w2staff")


def denied(response):
    assert response.status_code in (400, 403, 404, 409, 422)


def corrections(doc):
    from apps.billing.models import NativeInvoiceCorrection
    return NativeInvoiceCorrection.objects.filter(document=doc)


def test_permission_csrf_gate_and_reason(issued, settings):
    from django.contrib.auth import get_user_model
    from django.test import Client
    from django.contrib.auth.models import Permission

    doc, client = issued[4], issued[2]
    verified_zero(doc, actor())
    _, inputs = preview(issued)
    unprivileged = get_user_model().objects.create_user("unprivileged", password="synthetic", is_staff=True)
    unprivileged.user_permissions.add(*Permission.objects.filter(codename__in=["issue_native_invoice", "view_nativeinvoicedocument"]))
    other = Client(enforce_csrf_checks=True)
    other.force_login(unprivileged)
    denied(post_preview(other, correction_url(issued), {"kind": "credit", "amount": "20.00", "reason": "test"}))
    denied(other.post(correction_url(issued), inputs))
    missing = dict(inputs)
    missing.pop("csrfmiddlewaretoken")
    assert client.post(correction_url(issued), missing).status_code == 403
    denied(post_preview(client, correction_url(issued), {"kind": "credit", "amount": "20.00", "reason": ""}))
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = False
    denied(client.post(correction_url(issued), inputs))
    assert not corrections(doc).exists()


def test_insufficient_credit_and_conflicting_evidence(issued):
    from apps.billing.native_corrections import record_synthetic_payment_evidence

    doc, client = issued[4], issued[2]
    verified_zero(doc, actor())
    denied(post_preview(client, correction_url(issued), {"kind": "credit", "amount": "100.01", "reason": "test"}))
    record_synthetic_payment_evidence(document=doc, actor=actor(), source_id="fixture:conflict", state="unknown")
    denied(post_preview(client, correction_url(issued), {"kind": "credit", "amount": "20.00", "reason": "test"}))
    assert not corrections(doc).exists()


def test_synthetic_evidence_is_explicit_and_gate_bound(issued, settings):
    from apps.billing.native_corrections import record_synthetic_zero_evidence
    doc = issued[4]
    for source in ("", "provider:mirror", "default", "fixture:not-allowlisted"):
        with pytest.raises((ValueError, PermissionError)):
            record_synthetic_zero_evidence(document=doc, actor=actor(), source_id=source)
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = False
    with pytest.raises((ValueError, PermissionError)):
        record_synthetic_zero_evidence(document=doc, actor=actor(), source_id="fixture:zero")
    assert not corrections(doc).exists()


def test_void_positive_verified_unpaid_and_replay(issued):
    from apps.core.models import AuditEvent
    from apps.billing.native_corrections import outstanding
    doc, client, pdf = issued[4], issued[2], issued[5]
    verified_zero(doc, actor())
    original = snapshot(doc)
    _, data = preview(issued, "100.00", "void")
    audit_before = AuditEvent.objects.filter(action="native_invoice_correction").count()
    assert client.post(correction_url(issued), data).status_code in (200, 302, 303)
    assert AuditEvent.objects.filter(action="native_invoice_correction").count() == audit_before + 1
    assert client.post(correction_url(issued), data).status_code in (200, 302, 303, 409)
    assert AuditEvent.objects.filter(action="native_invoice_correction").count() == audit_before + 1
    assert corrections(doc).count() == 1
    assert AuditEvent.objects.filter(action="native_invoice_correction", target_type="native_invoice_correction", target_id=str(corrections(doc).get().pk), actor=actor()).count() == 1
    assert corrections(doc).get().kind == "void"
    assert outstanding(doc) == Decimal("0.00")
    doc.refresh_from_db()
    assert snapshot(doc) == original
    assert body(client.get(route("download", issued[0], doc))) == pdf


def test_void_after_credit_or_delivery_denied(issued):
    from apps.billing.models import NativeInvoiceDeliveryAttempt
    doc, client = issued[4], issued[2]
    verified_zero(doc, actor())
    # Any attempt, even a known rejection, blocks void.
    NativeInvoiceDeliveryAttempt.objects.create(document=doc, status="rejected", requested_by=actor())
    denied(post_preview(client, correction_url(issued), {"kind": "void", "amount": "100.00", "reason": "test"}))
    assert not corrections(doc).exists()


def test_void_after_partial_credit_denied(issued):
    verified_zero(issued[4], actor())
    _, data = preview(issued)
    assert issued[2].post(correction_url(issued), data).status_code in (200, 302, 303)
    denied(post_preview(issued[2], correction_url(issued), {"kind": "void", "amount": "80.00", "reason": "test"}))
    assert corrections(issued[4]).count() == 1


def test_concurrent_credits_cannot_exceed_balance(issued):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from django.db import connections
    from django.test import Client
    from apps.billing.native_corrections import outstanding

    assert connection.vendor == "postgresql"
    verified_zero(issued[4], actor())
    _, first = preview(issued, "70.00")
    _, second = preview(issued, "60.00")
    barrier = Barrier(2, timeout=15)
    cookie = issued[2].cookies["sessionid"].value
    csrf = issued[2].cookies["csrftoken"].value
    def run(data):
        connections.close_all()
        client = Client(enforce_csrf_checks=True)
        client.cookies["sessionid"] = cookie
        client.cookies["csrftoken"] = csrf
        barrier.wait()
        try:
            return client.post(correction_url(issued), data).status_code
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=2) as pool:
        statuses = list(pool.map(run, [first, second]))
    assert sum(code in (200, 302, 303) for code in statuses) == 1
    assert sum(code in (400, 409, 422) for code in statuses) == 1
    assert corrections(issued[4]).count() == 1
    assert outstanding(issued[4]) in (Decimal("30.00"), Decimal("40.00"))


def test_credit_races_allocation_under_same_document_lock(issued):
    """An acceptance-only allocation table stands in for the future D5 ledger."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from django.db import connections, transaction
    from django.test import Client
    from apps.billing.models import BillingRecord, NativeInvoiceDocument
    from apps.billing.native_corrections import outstanding

    assert connection.vendor == "postgresql"
    verified_zero(issued[4], actor())
    _, data = preview(issued, "70.00")
    with connection.cursor() as cursor:
        cursor.execute("CREATE TABLE acceptance_d4_alloc (document_id bigint NOT NULL, amount numeric(8,2) NOT NULL)")
    def allocations(document):
        with connection.cursor() as cursor:
            cursor.execute("SELECT COALESCE(SUM(amount), 0) FROM acceptance_d4_alloc WHERE document_id = %s", [document.pk])
            return cursor.fetchone()[0]
    barrier = Barrier(2, timeout=15)
    cookie = issued[2].cookies["sessionid"].value
    csrf = issued[2].cookies["csrftoken"].value
    def credit():
        connections.close_all()
        client = Client(enforce_csrf_checks=True)
        client.cookies["sessionid"] = cookie
        client.cookies["csrftoken"] = csrf
        barrier.wait()
        try:
            return client.post(correction_url(issued), data).status_code in (200, 302, 303)
        finally:
            connections.close_all()
    def allocate():
        connections.close_all()
        barrier.wait()
        try:
            with transaction.atomic():
                BillingRecord.objects.select_for_update().get(pk=issued[1].pk)
                doc = NativeInvoiceDocument.objects.select_for_update().get(pk=issued[4].pk)
                if outstanding(doc) < Decimal("60.00"):
                    return False
                with connection.cursor() as cursor:
                    cursor.execute("INSERT INTO acceptance_d4_alloc VALUES (%s, %s)", [doc.pk, Decimal("60.00")])
                return True
        finally:
            connections.close_all()
    try:
        with patch("apps.billing.native_corrections.net_valid_allocations", side_effect=allocations):
            with ThreadPoolExecutor(max_workers=2) as pool:
                c, a = pool.submit(credit), pool.submit(allocate)
                outcomes = [c.result(timeout=30), a.result(timeout=30)]
            assert sum(outcomes) == 1
            assert outstanding(issued[4]) in (Decimal("30.00"), Decimal("40.00"))
            assert corrections(issued[4]).count() == int(outcomes[0])
            if outcomes[1]:
                denied(post_preview(issued[2], correction_url(issued), {"kind": "void", "amount": "100.00", "reason": "test"}))
    finally:
        with connection.cursor() as cursor:
            cursor.execute("DROP TABLE acceptance_d4_alloc")


def termination_url(app, record):
    return reverse("admin_hub:native-termination-correction", args=[app.pk, record.pk])


def schedule_fixture(hub, settings, start, skip):
    from apps.billing.services import materialize_installments
    app, record, staff, owner = hub
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = True
    record.first_billing_month = start
    record.base_amount = record.final_amount = Decimal("90.00")
    record.scheduled_installment_count = 3
    record.save()
    plan = record.plan
    plan.annual_amount = Decimal("90.00")
    plan.installment_count = 3
    plan.skip_months = skip
    plan.save()
    return list(materialize_installments(record))



def seed_termination_evidence(record):
    from django.conf import settings
    from apps.billing.native_corrections import record_synthetic_termination_evidence

    source_id = f"fixture:termination-{record.pk}"
    settings.NATIVE_INVOICE_TEST_TERMINATION_FIXTURES = {str(record.pk): source_id}
    evidence = record_synthetic_termination_evidence(record=record, actor=actor(), source_id=source_id)
    assert evidence.record_id == record.pk
    assert evidence.source_id == source_id and evidence.actor_id == actor().pk
    return evidence


def record_termination(record, *, synthetic_evidence=True):
    from datetime import date
    from django.utils import timezone
    from apps.agreements.models import Agreement, AgreementLifecycleEvent
    agreement = Agreement.objects.get(member=record.member, is_current=True)
    agreement.state = Agreement.State.DISCONTINUED
    agreement.save(update_fields=["state"])
    record.agreement = agreement
    record.save(update_fields=["agreement"])
    member = record.member
    member.status = "discontinued"
    member.discontinued_effective_date = date(2027, 2, 28)
    member.discontinued_at = timezone.now()
    member.discontinuation_reason = "synthetic termination"
    member.save()
    AgreementLifecycleEvent.objects.create(agreement=agreement, event_type="discontinued",
        note="synthetic termination", effective_date=date(2027, 2, 28), actor_label="synthetic staff")
    if synthetic_evidence:
        seed_termination_evidence(record)

def test_fin02_a_riga_skipped_months(hub, settings):
    from datetime import date
    with frozen("2027-01-05T12:00:00"):
        rows = schedule_fixture(hub, settings, "2027-01", "2")
    assert [(row.covered_month or row.due_date.replace(day=1)) for row in rows] == [date(2027, 1, 1), date(2027, 3, 1), date(2027, 4, 1)]
    assert [(row.due_date, row.amount) for row in rows] == [
        (date(2027, 1, 20), Decimal("30.00")),
        (date(2027, 3, 20), Decimal("30.00")),
        (date(2027, 4, 20), Decimal("30.00")),
    ]


@pytest.mark.parametrize("issued_march", [False, True], ids=["B1-unissued", "B2-issued"])
def test_fin02_b_selective_termination(hub, settings, issued_march):
    from apps.billing.models import BillingAdjustment, NativeInvoiceCorrection, NativeInvoiceDocument
    from apps.billing.native_corrections import outstanding

    app, record, client, _ = hub
    with frozen("2027-02-20T12:00:00"):
        client.force_login(actor())
        rows = schedule_fixture(hub, settings, "2027-02", "7,12")
        refunds_before = BillingAdjustment.objects.count()
        doc = None
        if issued_march:
            _, _, pdf, _ = issue(client, record, "2027-03")
            doc = NativeInvoiceDocument.objects.get(billing_record=record, covered_month="2027-03")
            verified_zero(doc, actor())
            original = snapshot(doc)
    with frozen("2027-03-05T12:00:00"):
        client.force_login(actor())
        # B2 issuance predates the recorded termination.
        record_termination(record)
        record.plan.annual_amount = Decimal("120.00")
        record.plan.save()
        endpoint = termination_url(app, record)
        page = post_preview(client, endpoint, {"installment": rows[1].pk, "reason": "synthetic termination correction"})
        assert page.status_code == 200
        text = page.content.decode()
        assert "30.00" in text or "30,00" in text
        assert "2027-03" in text
        form = Form()
        form.feed(text)
        assert form.inputs.get("preview_token") and form.inputs.get("csrfmiddlewaretoken")
        form.inputs["intent"] = "confirm"
        assert client.post(endpoint, form.inputs).status_code in (200, 302, 303)
        assert client.post(endpoint, form.inputs).status_code in (200, 302, 303, 409)
    for row in rows:
        row.refresh_from_db()
    assert [row.amount for row in rows] == [Decimal("30.00")] * 3
    assert rows[0].cancelled_at is None and rows[2].cancelled_at is None
    if issued_march:
        assert rows[1].cancelled_at is None
        doc.refresh_from_db()
        assert snapshot(doc) == original
        assert bytes(doc.pdf_bytes) == pdf
        assert corrections(doc).count() == 1 and corrections(doc).get().amount == Decimal("30.00")
        assert outstanding(doc) == Decimal("0.00")
    else:
        assert rows[1].cancelled_at is not None
        event = NativeInvoiceCorrection.objects.get(installment=rows[1], kind="cancel")
        assert event.actor_id == actor().pk
        assert not NativeInvoiceDocument.objects.filter(billing_record=record, covered_month="2027-03").exists()
    assert BillingAdjustment.objects.count() == refunds_before
    assert sum(row.amount for row in (rows[0], rows[2])) == Decimal("60.00")


def test_termination_rejects_stale_selection(hub, settings):
    app, record, client, _ = hub
    with frozen("2027-03-05T12:00:00"):
        client.force_login(actor())
        rows = schedule_fixture(hub, settings, "2027-02", "7,12")
        record_termination(record)
        endpoint = termination_url(app, record)
        entry = client.get(endpoint)
        assert entry.status_code == 200 and entry.wsgi_request.user.pk == actor().pk
        page = post_preview(client, endpoint, {"installment": rows[1].pk, "reason": "test"})
        assert page.status_code == 200 and page.wsgi_request.user.pk == actor().pk
        form = Form()
        form.feed(page.content.decode())
        assert form.inputs.get("preview_token")
        form.inputs["intent"] = "confirm"
        rows[1].amount = Decimal("29.00")
        rows[1].save()
        response = client.post(endpoint, form.inputs)
        assert response.wsgi_request.user.pk == actor().pk
        assert response.status_code == 409
        rows[1].refresh_from_db()
        assert rows[1].cancelled_at is None


@pytest.mark.parametrize("amount", ["0", "-1.00", "0.001", "100.01"])
def test_credit_amount_invalid(issued, amount):
    verified_zero(issued[4], actor())
    denied(post_preview(issued[2], correction_url(issued),
                        {"kind": "credit", "amount": amount, "reason": "test"}))
    assert not corrections(issued[4]).exists()


def test_exact_full_credit_boundary(issued):
    from apps.billing.native_corrections import outstanding
    verified_zero(issued[4], actor())
    _, data = preview(issued, "100.00")
    assert issued[2].post(correction_url(issued), data).status_code in (200, 302, 303)
    assert outstanding(issued[4]) == Decimal("0.00")
    denied(post_preview(issued[2], correction_url(issued),
                        {"kind": "credit", "amount": "0.01", "reason": "test"}))
    assert corrections(issued[4]).count() == 1


def test_stale_evidence_invalidates_confirm(issued):
    from apps.billing.native_corrections import record_synthetic_payment_evidence
    verified_zero(issued[4], actor())
    _, data = preview(issued)
    record_synthetic_payment_evidence(document=issued[4], actor=actor(),
                                      source_id="fixture:later-unknown", state="unknown")
    denied(issued[2].post(correction_url(issued), data))
    assert not corrections(issued[4]).exists()


def test_forged_cross_record_selection(hub, settings):
    from datetime import date
    from apps.billing.models import BillingInvoice, BillingRecord
    from apps.members.models import Member
    from tests.support import make_guardian

    app, record, client, _ = hub
    with frozen("2027-03-05T12:00:00"):
        client.force_login(actor())
        rows = schedule_fixture(hub, settings, "2027-02", "7,12")
        record_termination(record)
        guardian = make_guardian(full_name="Synthetic Other", email="other@example.invalid")
        other = Member.objects.create(full_name="Other Child", guardian=guardian)
        other_record = BillingRecord.objects.create(member=other, plan=record.plan, season=record.season,
            base_amount=Decimal("30"), final_amount=Decimal("30"), discount_amount=Decimal("0"),
            status="confirmed", payment_mode="installments")
        foreign = BillingInvoice.objects.create(billing_record=other_record, sequence=1,
            due_date=date(2027, 3, 20), amount=Decimal("30"))
        endpoint = termination_url(app, record)
        entry = client.get(endpoint)
        assert entry.status_code == 200 and entry.wsgi_request.user.pk == actor().pk
        response = post_preview(client, endpoint, {"installment": foreign.pk, "reason": "test"})
        assert response.wsgi_request.user.pk == actor().pk
        assert response.status_code == 409
        foreign.refresh_from_db()
        assert foreign.cancelled_at is None
        assert all(row.cancelled_at is None for row in rows)


def test_void_allocated_denied_independent_of_race(issued):
    from apps.billing.native_corrections import outstanding
    assert connection.vendor == "postgresql"
    verified_zero(issued[4], actor())
    # The stand-in is injected at the D4 payment boundary; it is not a D5 ledger.
    with patch("apps.billing.native_corrections.net_valid_allocations", return_value=Decimal("1.00")):
        assert outstanding(issued[4]) == Decimal("99.00")
        denied(post_preview(issued[2], correction_url(issued),
                            {"kind": "credit", "amount": "1.00", "reason": "test"}))
        denied(post_preview(issued[2], correction_url(issued),
                            {"kind": "void", "amount": "100.00", "reason": "test"}))
    assert not corrections(issued[4]).exists()


def test_void_zero_invoice_denied(hub, settings):
    from apps.billing.models import NativeInvoiceDocument
    app, record, client, owner = hub
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = True
    record.first_billing_month = "2026-05"
    record.base_amount = record.final_amount = Decimal("0.00")
    record.scheduled_installment_count = 1
    record.save()
    with frozen("2026-05-09T12:00:00"):
        _, _, pdf, _ = issue(client, record, "2026-05")
    doc = NativeInvoiceDocument.objects.get(billing_record=record)
    assert doc.amount == Decimal("0.00")
    verified_zero(doc, actor())
    denied(post_preview(client, route("correction", app, doc),
                        {"kind": "void", "amount": "0.00", "reason": "test"}))
    assert not corrections(doc).exists()
