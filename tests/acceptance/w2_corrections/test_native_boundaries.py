"""D4 and existing native issuance/delivery boundaries on disposable PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from threading import Event
from unittest.mock import patch

import pytest
from django.db import connections
from django.test import Client
from django.urls import reverse

from tests.acceptance.w2_corrections.test_corrections import (
    actor, correction_url, corrections, denied, post_preview, preview,
    record_termination, seed_termination_evidence, snapshot, termination_url, verified_zero,
)
from tests.acceptance.w2_native.test_native_issuance import Form, frozen, issue

pytest_plugins = ("tests.acceptance.w2_corrections.test_corrections",)
pytestmark = pytest.mark.django_db(transaction=True)


def derived(hub, settings):
    from apps.billing.native_issuance import installment_obligations
    app, record, client, owner = hub
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = True
    record.first_billing_month = "2027-02"
    record.base_amount = record.final_amount = Decimal("90.00")
    record.scheduled_installment_count = 3
    record.save()
    record.plan.annual_amount = Decimal("90.00")
    record.plan.installment_count = 3
    record.plan.skip_months = "7,12"
    record.plan.save()
    assert not record.invoices.exists()
    assert installment_obligations(record) == {m: Decimal("30.00") for m in ("2027-02", "2027-03", "2027-04")}
    return app, record, client, owner


def confirm_month(client, endpoint, months):
    page = post_preview(client, endpoint, {"covered_month": months, "reason": "synthetic termination"})
    assert page.status_code == 200
    assert "no-store" in page.get("Cache-Control", "")
    form = Form()
    form.feed(page.content.decode())
    assert form.inputs.get("preview_token") and form.inputs.get("csrfmiddlewaretoken")
    form.inputs["intent"] = "confirm"
    assert client.post(endpoint, form.inputs).status_code in (200, 302, 303)
    return form.inputs


def test_derived_cancellation_excludes_single_and_batch_without_materializing(hub, settings):
    from apps.billing.models import NativeInvoiceCorrection, NativeInvoiceDocument
    from apps.billing.native_issuance import installment_obligations
    from apps.core.models import AuditEvent
    from tests.acceptance.w2_batch.test_batch import batch_url

    app, record, client, _ = derived(hub, settings)
    with frozen("2027-03-05T12:00:00"):
        client.force_login(actor())
        record_termination(record)
        plan_before = snapshot(record.plan)
        before = AuditEvent.objects.filter(action="native_invoice_correction").count()
        inputs = confirm_month(client, termination_url(app, record), ["2027-03"])
        event = NativeInvoiceCorrection.objects.get(billing_record=record, covered_month="2027-03", kind="cancel")
        assert event.actor_id == actor().pk
        assert AuditEvent.objects.filter(action="native_invoice_correction", target_type="native_invoice_correction", target_id=str(event.pk), actor=actor()).count() == 1
        assert AuditEvent.objects.filter(action="native_invoice_correction").count() == before + 1
        audit_text = repr(list(AuditEvent.objects.filter(action="native_invoice_correction").values()))
        for secret in ("synthetic termination", "Līga Parauga", "Rūdis Paraugs", "%PDF-"):
            assert secret not in audit_text
        assert client.post(termination_url(app, record), inputs).status_code in (200, 302, 303, 409)
        assert AuditEvent.objects.filter(action="native_invoice_correction").count() == before + 1
        assert not record.invoices.exists()
        assert snapshot(record.plan) == plan_before
        assert installment_obligations(record) == {"2027-02": Decimal("30.00"), "2027-04": Decimal("30.00")}
        single = client.get(reverse("billing:native-preview", args=[record.pk]), {"month": "2027-03"})
        denied(single)
        batch = client.get(batch_url("preview"), {"month": "2027-03", "records": [record.pk]})
        if batch.status_code == 200:
            form = Form()
            form.feed(batch.content.decode())
            if form.inputs.get("preview_token"):
                client.post(batch_url("confirm"), form.inputs)
        else:
            denied(batch)
        assert not NativeInvoiceDocument.objects.filter(billing_record=record, covered_month="2027-03").exists()
        assert not record.invoices.exists()
        assert installment_obligations(record) == {"2027-02": Decimal("30.00"), "2027-04": Decimal("30.00")}


def test_derived_issued_march_full_credit_only(hub, settings):
    from apps.billing.models import NativeInvoiceCorrection, NativeInvoiceDocument
    from apps.billing.native_corrections import outstanding
    from apps.billing.native_issuance import installment_obligations
    app, record, client, _ = derived(hub, settings)
    with frozen("2027-02-20T12:00:00"):
        client.force_login(actor())
        _, _, pdf, _ = issue(client, record, "2027-03")
        doc = NativeInvoiceDocument.objects.get(billing_record=record, covered_month="2027-03")
        original = snapshot(doc)
        verified_zero(doc, actor())
    with frozen("2027-03-05T12:00:00"):
        client.force_login(actor())
        record_termination(record)
        confirm_month(client, termination_url(app, record), ["2027-03"])
        doc.refresh_from_db()
        assert snapshot(doc) == original and bytes(doc.pdf_bytes) == pdf
        assert NativeInvoiceCorrection.objects.filter(document=doc, kind="credit", amount=Decimal("30.00")).count() == 1
        assert outstanding(doc) == Decimal("0.00")
        assert not record.invoices.exists()
        obligations = installment_obligations(record)
        assert obligations["2027-02"] == obligations["2027-04"] == Decimal("30.00")


@pytest.mark.parametrize("case", ["active", "before_effective", "same_month", "different_agreement", "restored_agreement"])
def test_termination_selection_requires_current_ended_agreement(hub, settings, case):
    from apps.agreements.models import Agreement
    app, record, client, _ = derived(hub, settings)
    with frozen("2027-03-05T12:00:00"):
        client.force_login(actor())
        if case != "active":
            record_termination(record)
        else:
            seed_termination_evidence(record)
        if case == "before_effective":
            record.member.discontinued_effective_date = date(2027, 3, 10)
            record.member.save()
        if case == "same_month":
            record.member.discontinued_effective_date = date(2027, 3, 1)
            record.member.save()
        if case == "restored_agreement":
            agreement = record.agreement
            agreement.state = Agreement.State.SIGNED
            agreement.save()
        if case == "different_agreement":
            old = record.agreement
            old.is_current = False
            old.save()
            Agreement.objects.create(member=record.member, generated_at=old.generated_at, state="signed", is_current=True)
        endpoint = termination_url(app, record)
        entry = client.get(endpoint)
        assert entry.status_code == 200 and entry.wsgi_request.user.pk == actor().pk
        # April is after the future March effective month, isolating the
        # reached-date check from the separate same-month exclusion.
        selected_month = "2027-04" if case == "before_effective" else "2027-03"
        response = post_preview(client, endpoint, {"covered_month": [selected_month], "reason": "test"})
        assert response.wsgi_request.user.pk == actor().pk
        assert response.status_code == 409
        assert not record.invoices.exists()


def test_legacy_discontinuation_refuses_issued_native_target(hub, settings):
    from apps.billing.services import create_discontinuation_adjustments, materialize_installments
    app, record, client, _ = derived(hub, settings)
    rows = materialize_installments(record)
    with frozen("2027-02-20T12:00:00"):
        client.force_login(actor())
        issue(client, record, "2027-03")
    before = snapshot(rows[1])
    with pytest.raises(ValueError):
        create_discontinuation_adjustments(record.member, None, [rows[1].pk], "synthetic")
    rows[1].refresh_from_db()
    assert snapshot(rows[1]) == before
    assert create_discontinuation_adjustments(record.member, None, [], "synthetic") == ([], [])
    create_discontinuation_adjustments(record.member, None, [rows[2].pk], "synthetic")
    rows[2].refresh_from_db()
    assert rows[2].cancelled_at is not None


@pytest.mark.parametrize("winner", ["void", "delivery"])
def test_void_delivery_reservation_serializes_both_orderings(issued, winner):
    from apps.billing.models import NativeInvoiceDeliveryAttempt
    from apps.billing import native_corrections, native_delivery
    from tests.acceptance.w2_delivery.test_delivery import confirmation, route as delivery_route

    doc, client = issued[4], issued[2]
    verified_zero(doc, actor())
    _, void_inputs = preview(issued, "100.00", "void")
    _, delivery_inputs = confirmation(client, doc)
    void_url = correction_url(issued)
    send_url = delivery_route("native-delivery", doc.pk)
    cookie = client.cookies["sessionid"].value
    csrf = client.cookies["csrftoken"].value
    entered, release, contender = Event(), Event(), Event()
    original_audit = (native_corrections.append_correction_audit if winner == "void"
                      else native_delivery._audit_delivery)
    def pause(*args, **kwargs):
        entered.set()
        assert release.wait(15)
        return original_audit(*args, **kwargs)
    def call(url, inputs, is_contender):
        connections.close_all()
        worker = Client(enforce_csrf_checks=True)
        worker.cookies["sessionid"] = cookie
        worker.cookies["csrftoken"] = csrf
        if is_contender:
            contender.set()
        try:
            return worker.post(url, inputs).status_code
        finally:
            connections.close_all()
    target = ("apps.billing.native_corrections.append_correction_audit" if winner == "void"
              else "apps.billing.native_delivery._audit_delivery")
    first = (void_url, void_inputs) if winner == "void" else (send_url, delivery_inputs)
    second = (send_url, delivery_inputs) if winner == "void" else (void_url, void_inputs)
    with patch(target, side_effect=pause), patch("apps.billing.native_delivery.send_test_message", return_value=1) as sink:
        with ThreadPoolExecutor(max_workers=2) as pool:
            initial = pool.submit(call, *first, False)
            assert entered.wait(15), "winner must reach its durable write"
            competing = pool.submit(call, *second, True)
            assert contender.wait(15)
            release.set()
            assert initial.result(timeout=30) in (200, 302, 303)
            assert competing.result(timeout=30) in (400, 403, 404, 409, 422)
        if winner == "void":
            assert corrections(doc).filter(kind="void").count() == 1
            assert not NativeInvoiceDeliveryAttempt.objects.filter(document=doc).exists()
            assert sink.call_count == 0
        else:
            assert NativeInvoiceDeliveryAttempt.objects.filter(document=doc).count() == 1
            assert not corrections(doc).filter(kind="void").exists()
            assert sink.call_count == 1
    assert client.get(reverse("admin_hub:native-download", args=[issued[0].pk, doc.pk])).status_code == 200


def test_preview_is_actor_bound(issued):
    from django.contrib.auth import get_user_model
    from django.middleware.csrf import get_token
    from django.test import RequestFactory
    verified_zero(issued[4], actor())
    _, inputs = preview(issued)
    second = get_user_model().objects.create_superuser(username="second-staff", password="synthetic")
    client = Client(enforce_csrf_checks=True)
    client.force_login(second)
    request = RequestFactory().get("/")
    token = get_token(request)
    client.cookies["csrftoken"] = request.META["CSRF_COOKIE"]
    inputs["csrfmiddlewaretoken"] = token
    denied(client.post(correction_url(issued), inputs))
    assert not corrections(issued[4]).exists()


def test_correction_permission_grants_narrow_original_access(issued):
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission
    from tests.acceptance.w2_native.test_native_issuance import body
    verified_zero(issued[4], actor())
    user = get_user_model().objects.create_user("correct-only", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="correct_native_invoice"))
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    page = client.get(correction_url(issued))
    assert page.status_code == 200 and "no-store" in page.get("Cache-Control", "")
    result = client.get(reverse("admin_hub:native-download", args=[issued[0].pk, issued[4].pk]))
    assert result.status_code == 200 and "no-store" in result.get("Cache-Control", "")
    assert body(result) == issued[5]


def test_derived_fixture_baseline(hub, settings):
    from apps.billing.models import NativeInvoiceDocument
    from apps.billing.native_issuance import installment_obligations
    app, record, client, _ = derived(hub, settings)
    with frozen("2027-02-20T12:00:00"):
        client.force_login(actor())
        _, _, pdf, _ = issue(client, record, "2027-03")
        doc = NativeInvoiceDocument.objects.get(billing_record=record, covered_month="2027-03")
        assert doc.amount == Decimal("30.00") and bytes(doc.pdf_bytes) == pdf
        assert not record.invoices.exists()
    with frozen("2027-03-05T12:00:00"):
        record_termination(record, synthetic_evidence=False)
        assert record.member.status == "discontinued"
        assert record.member.discontinued_effective_date == date(2027, 2, 28)
        assert record.agreement.lifecycle_events.filter(event_type="discontinued").exists()
        assert installment_obligations(record)["2027-04"] == Decimal("30.00")
        assert not record.invoices.exists()


def test_fresh_multiple_credits_and_void_denial(issued):
    from apps.billing.native_corrections import outstanding
    verified_zero(issued[4], actor())
    _, first = preview(issued, "20.00")
    assert issued[2].post(correction_url(issued), first).status_code in (200, 302, 303)
    _, second = preview(issued, "30.00")
    assert issued[2].post(correction_url(issued), second).status_code in (200, 302, 303)
    assert corrections(issued[4]).filter(kind="credit").count() == 2
    assert outstanding(issued[4]) == Decimal("50.00")
    denied(post_preview(issued[2], correction_url(issued), {"kind": "void", "amount": "50.00", "reason": "test"}))


def test_derived_multiple_selected_months(hub, settings):
    from apps.billing.models import NativeInvoiceCorrection
    from apps.billing.native_issuance import installment_obligations
    app, record, client, _ = derived(hub, settings)
    with frozen("2027-03-05T12:00:00"):
        client.force_login(actor())
        record_termination(record)
        confirm_month(client, termination_url(app, record), ["2027-03", "2027-04"])
        assert set(NativeInvoiceCorrection.objects.filter(billing_record=record, kind="cancel").values_list("covered_month", flat=True)) == {"2027-03", "2027-04"}
        assert installment_obligations(record) == {"2027-02": Decimal("30.00")}
        assert not record.invoices.exists()


def test_termination_confirm_rechecks_reached_effective_date(hub, settings):
    app, record, client, _ = derived(hub, settings)
    with frozen("2027-03-05T12:00:00"):
        client.force_login(actor())
        record_termination(record)
        endpoint = termination_url(app, record)
        entry = client.get(endpoint)
        assert entry.status_code == 200 and entry.wsgi_request.user.pk == actor().pk
        page = post_preview(client, endpoint, {"covered_month": ["2027-04"], "reason": "test"})
        assert page.status_code == 200 and page.wsgi_request.user.pk == actor().pk
        form = Form()
        form.feed(page.content.decode())
        assert form.inputs.get("preview_token")
        form.inputs["intent"] = "confirm"
        record.member.discontinued_effective_date = date(2027, 3, 10)
        record.member.save(update_fields=["discontinued_effective_date"])
        response = client.post(endpoint, form.inputs)
        assert response.wsgi_request.user.pk == actor().pk
        assert response.status_code == 409
        assert not record.invoices.exists()
