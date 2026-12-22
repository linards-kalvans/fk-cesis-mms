"""Synthetic-record provenance and correction-only read access boundaries."""

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client
from django.urls import reverse

from tests.acceptance.w2_corrections.test_corrections import (
    actor, correction_url, post_preview, record_termination,
    seed_termination_evidence, termination_url, verified_zero,
)
from tests.acceptance.w2_corrections.test_native_boundaries import derived
from tests.acceptance.w2_native.test_native_issuance import Form, body, frozen, issue

pytest_plugins = ("tests.acceptance.w2_corrections.test_corrections",)
pytestmark = pytest.mark.django_db(transaction=True)


def authenticated_preview(client, endpoint, payload):
    entry = client.get(endpoint)
    assert entry.status_code == 200 and entry.wsgi_request.user.pk == actor().pk
    response = post_preview(client, endpoint, payload)
    assert response.wsgi_request.user.pk == actor().pk
    return response


@pytest.mark.parametrize("issued_march", [False, True], ids=["unissued", "issued"])
@pytest.mark.parametrize("allowlisted", [False, True], ids=["no-allowlist", "allowlisted-without-evidence"])
def test_unattested_record_cannot_preview_or_confirm_termination(hub, settings, issued_march, allowlisted):
    from apps.billing.models import NativeInvoiceCorrection, NativeInvoiceDocument

    app, record, client, _ = derived(hub, settings)
    if issued_march:
        with frozen("2027-02-20T12:00:00"):
            client.force_login(actor())
            issue(client, record, "2027-03")
        doc = NativeInvoiceDocument.objects.get(billing_record=record, covered_month="2027-03")
        verified_zero(doc, actor())
    with frozen("2027-03-05T12:00:00"):
        client.force_login(actor())
        record_termination(record, synthetic_evidence=False)
        settings.NATIVE_INVOICE_TEST_TERMINATION_FIXTURES = (
            {str(record.pk): f"fixture:termination-{record.pk}"} if allowlisted else {}
        )
        response = authenticated_preview(client, termination_url(app, record),
                                         {"covered_month": ["2027-03"], "reason": "test"})
        assert response.status_code in (403, 409, 422)
        assert not NativeInvoiceCorrection.objects.filter(billing_record=record).exists()
        assert not record.invoices.exists()


def test_termination_evidence_removed_or_changed_after_preview(hub, settings):
    from apps.billing.models import NativeInvoiceCorrection

    app, record, client, _ = derived(hub, settings)
    with frozen("2027-03-05T12:00:00"):
        client.force_login(actor())
        record_termination(record)
        endpoint = termination_url(app, record)
        page = authenticated_preview(client, endpoint, {"covered_month": ["2027-03"], "reason": "test"})
        assert page.status_code == 200
        form = Form()
        form.feed(page.content.decode())
        assert form.inputs.get("preview_token")
        form.inputs["intent"] = "confirm"
        settings.NATIVE_INVOICE_TEST_TERMINATION_FIXTURES = {}
        response = client.post(endpoint, form.inputs)
        assert response.wsgi_request.user.pk == actor().pk
        assert response.status_code in (403, 409, 422)
        settings.NATIVE_INVOICE_TEST_TERMINATION_FIXTURES = {str(record.pk): "fixture:other"}
        response = client.post(endpoint, form.inputs)
        assert response.wsgi_request.user.pk == actor().pk
        assert response.status_code in (403, 409, 422)
        assert not NativeInvoiceCorrection.objects.filter(billing_record=record).exists()
        assert not record.invoices.exists()


def test_termination_evidence_requires_gate_series_permission_and_allowlist(hub, settings):
    from apps.billing.native_corrections import CorrectionRejected, record_synthetic_termination_evidence

    _, record, _, _ = derived(hub, settings)
    source_id = f"fixture:termination-{record.pk}"
    settings.NATIVE_INVOICE_TEST_TERMINATION_FIXTURES = {}
    with pytest.raises((CorrectionRejected, ValueError, PermissionError)):
        record_synthetic_termination_evidence(record=record, actor=actor(), source_id=source_id)
    settings.NATIVE_INVOICE_TEST_TERMINATION_FIXTURES = {str(record.pk): source_id}
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = False
    with pytest.raises((CorrectionRejected, ValueError, PermissionError)):
        record_synthetic_termination_evidence(record=record, actor=actor(), source_id=source_id)
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = True
    settings.NATIVE_INVOICE_SERIES = "LIVE"
    with pytest.raises((CorrectionRejected, ValueError, PermissionError)):
        record_synthetic_termination_evidence(record=record, actor=actor(), source_id=source_id)
    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    unauthorized = get_user_model().objects.create_user("no-correction", is_staff=True)
    with pytest.raises((CorrectionRejected, ValueError, PermissionError)):
        record_synthetic_termination_evidence(record=record, actor=unauthorized, source_id=source_id)
    evidence = seed_termination_evidence(record)
    assert evidence.record_id == record.pk and evidence.actor_id == actor().pk


@pytest.mark.parametrize("gate,series", [(True, "LIVE"), (False, "TEST-W2")], ids=["non-test", "closed-gate"])
@pytest.mark.parametrize("surface", ["direct", "hub", "correction"])
def test_correction_only_read_fenced(issued, settings, gate, series, surface):
    app, _, _, _, doc, _ = issued
    type(doc).objects.filter(pk=doc.pk).update(series=series)
    doc.refresh_from_db()
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = gate
    user = get_user_model().objects.create_user("correction-reader", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="correct_native_invoice"))
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    urls = {
        "direct": reverse("billing:native-download", args=[doc.pk]),
        "hub": reverse("admin_hub:native-download", args=[app.pk, doc.pk]),
        "correction": correction_url(issued),
    }
    response = client.get(urls[surface])
    assert response.wsgi_request.user.pk == user.pk
    assert response.status_code in (403, 404)


@pytest.mark.parametrize("gate", [True, False], ids=["open-gate", "closed-gate"])
@pytest.mark.parametrize("surface", ["direct", "hub"])
def test_issuer_original_pdf_access_requires_allowed_series(issued, settings, gate, surface):
    from apps.core.models import AuditEvent

    app, _, issuer, _, doc, pdf = issued
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = gate
    url = (reverse("billing:native-download", args=[doc.pk]) if surface == "direct" else
           reverse("admin_hub:native-download", args=[app.pk, doc.pk]))
    downloads = AuditEvent.objects.filter(action=AuditEvent.Action.NATIVE_INVOICE_DOWNLOADED)
    before = downloads.count()

    # Issuers can read the original TEST invoice even when corrections are closed.
    response = issuer.get(url)
    assert response.status_code == 200 and "no-store" in response.get("Cache-Control", "")
    assert body(response) == pdf
    assert downloads.count() == before + 1

    # The same issuer and URL must not expose a document outside TEST mode.
    type(doc).objects.filter(pk=doc.pk).update(series="LIVE")
    denied = issuer.get(url)
    assert denied.status_code == 404
    assert "Content-Disposition" not in denied
    assert b"%PDF-" not in body(denied)
    assert downloads.count() == before + 1
