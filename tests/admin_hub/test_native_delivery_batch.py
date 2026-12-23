"""Regression coverage for staff-confirmed synthetic batch invoice delivery."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier, Lock

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail, signing
from django.db import connection, connections
from django.test import Client
from django.urls import reverse

from apps.billing import native_delivery, native_delivery_batch
from apps.billing.models import NativeInvoiceCorrection, NativeInvoiceDeliveryAttempt
from apps.core.models import AuditEvent
from tests.admin_hub.test_hub_native_batch import page
from tests.billing.test_native_delivery import (
    PDF,
    consume_verification_code,
    make_document,
    parent_url,
    scenario as scenario,
    snapshot,
)

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def sender(scenario, settings):
    settings.W2_TEST_MAIL_DIRECTORY = ""
    user = get_user_model().objects.create_user(
        username="batch-sender", is_staff=True
    )
    user.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="billing",
            codename="deliver_native_invoice",
        )
    )
    return user


@pytest.fixture
def staff_client(sender):
    client = Client(enforce_csrf_checks=True)
    client.force_login(sender)
    return client


def batch_url():
    return reverse("admin_hub:native-delivery-batch")


def confirm_url():
    return reverse("admin_hub:native-delivery-batch-confirm")


def preview(client, *documents):
    selection = client.get(batch_url())
    assert selection.status_code == 200
    return client.post(
        batch_url(),
        {
            "csrfmiddlewaretoken": page(selection).inputs["csrfmiddlewaretoken"],
            "documents": [str(document.pk) for document in documents],
        },
    )


def confirmation(client, *documents):
    response = preview(client, *documents)
    assert response.status_code == 200
    data = page(response).inputs
    assert data.get("preview_token")
    return response, data


def statuses(response):
    return {row.pk: row.status for row in response.context["rows"]}


def test_read_only_preview_and_idempotent_delivery(scenario, staff_client, sender):
    first = make_document(scenario)
    second = make_document(scenario, number=2, month="2026-06")
    unselected = make_document(scenario, number=3, month="2026-08")
    before = snapshot(scenario)
    before_audits = AuditEvent.objects.count()
    assert not sender.has_perm("billing.issue_native_invoice")
    response, data = confirmation(staff_client, first, second)
    assert statuses(response) == {first.pk: "ready", second.pk: "ready"}
    assert all(
        row.recipient == "synthetic@example.invalid" for row in response.context["rows"]
    )
    assert "no-store" in response.headers["Cache-Control"]
    assert AuditEvent.objects.count() == before_audits
    assert not NativeInvoiceDeliveryAttempt.objects.exists()
    assert not mail.outbox
    decoded = repr(
        signing.loads(data["preview_token"], salt=native_delivery_batch.SALT)
    )
    assert "synthetic@example.invalid" not in decoded
    assert "club.example.invalid" not in decoded
    assert "Rūdis Paraugs" not in decoded

    response = staff_client.post(
        confirm_url(),
        {
            **data,
            "documents": [unselected.pk],
            "recipient": "outside@example.com",
            "url": "https://outside.example.com/",
        },
    )
    assert response.status_code == 200
    assert statuses(response) == {first.pk: "accepted", second.pk: "accepted"}
    assert all(row.sent_now for row in response.context["rows"])
    assert "synthetic@example.invalid" not in response.content.decode()
    assert len(mail.outbox) == 2
    messages = {message.attachments[0][0]: message for message in mail.outbox}
    for document in (first, second):
        name = f"{document.number_display}.pdf"
        message = messages[name]
        assert message.to == ["synthetic@example.invalid"]
        assert message.attachments == [(name, PDF, "application/pdf")]
        assert f"https://club.example.invalid{parent_url(document)}" in message.body
        assert "outside.example.com" not in message.body

    replay = staff_client.post(confirm_url(), data)
    assert replay.status_code == 200
    assert statuses(replay) == statuses(response)
    assert not any(row.sent_now for row in replay.context["rows"])
    assert len(mail.outbox) == 2
    assert set(
        NativeInvoiceDeliveryAttempt.objects.values_list("document_id", flat=True)
    ) == {
        first.pk,
        second.pk,
    }
    assert snapshot(scenario) == before


def test_delivery_confirmation_gates(scenario, staff_client, sender, settings):
    document = make_document(scenario)
    _, data = confirmation(staff_client, document)

    assert (
        staff_client.post(
            confirm_url(), {"preview_token": data["preview_token"]}
        ).status_code
        == 403
    )
    modified = {**data, "preview_token": f"{data['preview_token']}x"}
    assert staff_client.post(confirm_url(), modified).status_code == 400
    sender.user_permissions.clear()
    sender.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="billing",
            codename="recover_native_invoice_delivery",
        )
    )
    assert staff_client.get(batch_url()).status_code == 404
    assert staff_client.post(confirm_url(), data).status_code == 404
    sender.user_permissions.add(
        Permission.objects.get(
            content_type__app_label="billing", codename="deliver_native_invoice"
        )
    )
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    assert staff_client.get(batch_url()).status_code == 404
    assert staff_client.post(confirm_url(), data).status_code == 404
    assert not NativeInvoiceDeliveryAttempt.objects.exists()
    assert not mail.outbox


def test_preview_blocks_void_invalid_pdf_and_non_test_series(scenario, staff_client):
    eligible = make_document(scenario)
    voided = make_document(scenario, number=2, month="2026-06")
    invalid = make_document(scenario, number=3, month="2026-08", sha256="0" * 64)
    non_test = make_document(scenario, number=4, month="2026-09", series="LIVE")
    NativeInvoiceCorrection.objects.create(
        document=voided,
        billing_record=scenario,
        covered_month=voided.covered_month,
        amount=voided.amount,
        kind=NativeInvoiceCorrection.Kind.VOID,
        reason="synthetic void",
    )
    assert preview(staff_client, non_test).status_code == 400
    response, data = confirmation(staff_client, eligible, voided, invalid)
    assert statuses(response)[eligible.pk] == "ready"
    assert statuses(response)[voided.pk] == "blocked"
    assert statuses(response)[invalid.pk] == "blocked"
    result = staff_client.post(confirm_url(), data)
    assert result.status_code == 200
    assert list(
        NativeInvoiceDeliveryAttempt.objects.values_list("document_id", flat=True)
    ) == [eligible.pk]
    assert len(mail.outbox) == 1


@pytest.mark.parametrize(
    "recipient", ["unverified@example.invalid", "real@example.com"]
)
def test_preview_blocks_unverified_or_real_recipient(scenario, staff_client, recipient):
    document = make_document(scenario)
    account = scenario.member.guardian.parent_account
    account.email = recipient
    account.save(update_fields=["email"])
    response = preview(staff_client, document)
    assert response.status_code == 200
    assert statuses(response) == {document.pk: "blocked"}
    assert recipient not in response.content.decode()
    assert not NativeInvoiceDeliveryAttempt.objects.exists()
    assert not mail.outbox


def test_changed_verified_recipient_requires_new_confirmation(scenario, staff_client):
    document = make_document(scenario)
    _, data = confirmation(staff_client, document)
    account = scenario.member.guardian.parent_account
    account.email = "replacement@example.invalid"
    account.save(update_fields=["email"])
    consume_verification_code(account.email)

    response = staff_client.post(confirm_url(), data)
    assert response.status_code == 200
    assert statuses(response) == {document.pk: "stale"}
    assert not NativeInvoiceDeliveryAttempt.objects.exists()
    assert not mail.outbox

    _, refreshed = confirmation(staff_client, document)
    assert staff_client.post(confirm_url(), refreshed).status_code == 200
    assert [message.to for message in mail.outbox] == [[account.email]]


def test_mixed_delivery_outcomes_keep_later_rows_and_never_resend(
    scenario, staff_client, monkeypatch
):
    statuses_by_month = {
        "2026-05": "unknown",
        "2026-06": "rejected",
        "2026-08": "failed",
        "2026-09": "accepted",
    }
    documents = [
        make_document(scenario, number=number, month=month)
        for number, month in enumerate(statuses_by_month, start=1)
    ]
    calls = []

    def synthetic_sink(message):
        attachment = message.attachments[0][0]
        calls.append(attachment)
        if attachment == f"{documents[0].number_display}.pdf":
            return 0
        if attachment == f"{documents[1].number_display}.pdf":
            raise native_delivery.VerifiedSinkRejection()
        if attachment == f"{documents[2].number_display}.pdf":
            raise RuntimeError("unavailable synthetic sink")
        return 1

    monkeypatch.setattr(native_delivery, "send_test_message", synthetic_sink)
    _, data = confirmation(staff_client, *documents)
    result = staff_client.post(confirm_url(), data)
    assert result.status_code == 200
    expected = {
        document.pk: statuses_by_month[document.covered_month] for document in documents
    }
    assert statuses(result) == expected
    assert sorted(calls) == sorted(
        f"{document.number_display}.pdf" for document in documents
    )
    review = staff_client.get(batch_url(), {"status": "review"})
    assert review.status_code == 200
    assert statuses(review) == {
        pk: status for pk, status in expected.items() if status != "accepted"
    }
    replay = staff_client.post(confirm_url(), data)
    assert replay.status_code == 200
    assert statuses(replay) == expected
    assert len(calls) == 4


def test_concurrent_single_and_batch_share_one_durable_attempt(
    scenario, staff_client, sender, monkeypatch
):
    if connection.vendor != "postgresql":
        pytest.skip("Concurrent reservations require PostgreSQL row locks")
    document = make_document(scenario)
    _, data = confirmation(staff_client, document)
    cookies = staff_client.cookies.copy()
    barrier = Barrier(2, timeout=10)
    calls = []
    calls_lock = Lock()

    def synthetic_sink(message):
        assert not connection.in_atomic_block
        with calls_lock:
            calls.append(message.attachments[0][0])
        return 1

    monkeypatch.setattr(native_delivery, "send_test_message", synthetic_sink)

    def send_single():
        try:
            current_user = get_user_model().objects.get(pk=sender.pk)
            barrier.wait()
            native_delivery.deliver(document, actor=current_user)
        finally:
            connections.close_all()

    def send_batch():
        try:
            client = Client(enforce_csrf_checks=True)
            client.cookies.update(cookies)
            barrier.wait()
            assert client.post(confirm_url(), data).status_code == 200
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(send_single), pool.submit(send_batch)]
        for future in futures:
            future.result(timeout=20)

    assert calls == [f"{document.number_display}.pdf"]
    attempt = NativeInvoiceDeliveryAttempt.objects.get(document=document)
    assert attempt.status == "accepted"
    assert attempt.events.filter(kind="reserved").count() == 1


def test_overview_filters_attempted_and_unsent_after_reload(scenario, staff_client):
    first = make_document(scenario)
    second = make_document(scenario, number=2, month="2026-06")
    _, data = confirmation(staff_client, first)
    assert staff_client.post(confirm_url(), data).status_code == 200

    all_invoices = staff_client.get(batch_url(), {"status": "all"})
    unsent = staff_client.get(batch_url(), {"status": "unsent"})
    attempted = staff_client.get(batch_url(), {"status": "attempted"})
    assert (
        all_invoices.status_code == unsent.status_code == attempted.status_code == 200
    )
    assert statuses(all_invoices) == {first.pk: "accepted", second.pk: "ready"}
    assert statuses(unsent) == {second.pk: "ready"}
    assert statuses(attempted) == {first.pk: "accepted"}
    assert "synthetic@example.invalid" not in all_invoices.content.decode()
    assert len(mail.outbox) == 1


def test_recovery_hold_after_preview_prevents_sink_and_attempt(
    scenario, staff_client, settings
):
    document = make_document(scenario)
    _, data = confirmation(staff_client, document)
    settings.W2_RECOVERY_REQUIRED = True
    response = staff_client.post(confirm_url(), data)
    assert response.status_code in {200, 409}
    if response.status_code == 200:
        assert statuses(response)[document.pk] in {"blocked", "error", "stale"}
    assert not mail.outbox
    assert not NativeInvoiceDeliveryAttempt.objects.exists()


def test_signed_preview_belongs_to_staff_member(scenario, staff_client):
    document = make_document(scenario)
    _, data = confirmation(staff_client, document)
    other = get_user_model().objects.create_superuser(username="other-sender")
    staff_client.force_login(other)
    assert staff_client.get(batch_url()).status_code == 200
    data["csrfmiddlewaretoken"] = staff_client.cookies["csrftoken"].value
    assert staff_client.post(confirm_url(), data).status_code == 400
    assert not mail.outbox
    assert not NativeInvoiceDeliveryAttempt.objects.exists()


@pytest.mark.parametrize("selection", [["０"], ["0"], ["9" * 20], ["1"] * 51])
def test_bad_document_selection_writes_nothing(scenario, staff_client, selection):
    response = staff_client.get(batch_url())
    assert response.status_code == 200
    result = staff_client.post(
        batch_url(),
        {
            "csrfmiddlewaretoken": page(response).inputs["csrfmiddlewaretoken"],
            "documents": selection,
        },
    )
    assert result.status_code == 400
    assert not NativeInvoiceDeliveryAttempt.objects.exists()
    assert not mail.outbox


def test_expired_preview_requires_review(scenario, staff_client, monkeypatch):
    document = make_document(scenario)
    _, data = confirmation(staff_client, document)
    now = signing.time.time()
    monkeypatch.setattr(signing.time, "time", lambda: now + 16 * 60)
    assert staff_client.post(confirm_url(), data).status_code == 400
    assert not mail.outbox
    assert not NativeInvoiceDeliveryAttempt.objects.exists()


def test_attempt_filters_see_rows_beyond_first_page(scenario, staff_client):
    first = make_document(scenario, month="2021-01")
    _, data = confirmation(staff_client, first)
    assert staff_client.post(confirm_url(), data).status_code == 200
    for index in range(50):
        year, month = divmod(index, 12)
        make_document(
            scenario, number=index + 2, month=f"{year + 2022}-{month + 1:02d}"
        )
    page_one = staff_client.get(batch_url(), {"status": "all"})
    page_two = staff_client.get(batch_url(), {"status": "all", "page": 2})
    attempted = staff_client.get(batch_url(), {"status": "attempted"})
    unsent = staff_client.get(batch_url(), {"status": "unsent"})
    assert (
        page_one.status_code
        == page_two.status_code
        == attempted.status_code
        == unsent.status_code
        == 200
    )
    assert first.pk not in statuses(page_one)
    assert statuses(page_two) == statuses(attempted) == {first.pk: "accepted"}
    assert len(statuses(unsent)) == 50


def test_full_page_delivery_stays_independent_after_a_pause(
    scenario, staff_client, settings, monkeypatch
):
    docs = [
        make_document(
            scenario, number=i + 1, month=f"{2022 + i // 12}-{1 + i % 12:02d}"
        )
        for i in range(50)
    ]
    _, data = confirmation(staff_client, *docs)
    sink = native_delivery.send_test_message

    def pause_after_first(message):
        result = sink(message)
        settings.W2_FINANCIAL_PAUSED = True
        return result

    monkeypatch.setattr(native_delivery, "send_test_message", pause_after_first)
    result = staff_client.post(confirm_url(), data)
    assert result.context["sent_count"] == 1
    assert len(mail.outbox) == NativeInvoiceDeliveryAttempt.objects.count() == 1
    assert all(row.status == "blocked" for row in result.context["rows"][1:])

    settings.W2_FINANCIAL_PAUSED = False
    monkeypatch.setattr(native_delivery, "send_test_message", sink)
    resumed = staff_client.post(confirm_url(), data)
    assert resumed.context["sent_count"] == 49
    assert len(mail.outbox) == NativeInvoiceDeliveryAttempt.objects.count() == 50
    assert len({message.attachments[0][0] for message in mail.outbox}) == 50


def test_blocked_at_preview_cannot_join_after_repair(scenario, staff_client):
    eligible = make_document(scenario)
    bad = make_document(scenario, number=2, month="2026-06", sha256="0" * 64)
    _, data = confirmation(staff_client, eligible, bad)
    type(bad).objects.filter(pk=bad.pk).update(sha256=eligible.sha256)
    result = staff_client.post(confirm_url(), data)
    assert statuses(result) == {eligible.pk: "accepted", bad.pk: "blocked"}
    assert len(mail.outbox) == 1


def test_changed_pdf_and_void_after_preview_are_not_delivered(scenario, staff_client):
    import hashlib

    changed = make_document(scenario)
    voided = make_document(scenario, number=2, month="2026-06")
    _, data = confirmation(staff_client, changed, voided)
    replacement = PDF + b"\n% synthetic replacement"
    type(changed).objects.filter(pk=changed.pk).update(
        pdf_bytes=replacement,
        file_size=len(replacement),
        sha256=hashlib.sha256(replacement).hexdigest(),
    )
    NativeInvoiceCorrection.objects.create(
        document=voided,
        billing_record=scenario,
        covered_month=voided.covered_month,
        amount=voided.amount,
        kind=NativeInvoiceCorrection.Kind.VOID,
        reason="synthetic void",
    )
    response = staff_client.post(confirm_url(), data)
    assert statuses(response) == {changed.pk: "stale", voided.pk: "blocked"}
    assert not mail.outbox
    assert not NativeInvoiceDeliveryAttempt.objects.exists()


def test_delivery_only_history_returns_to_overview(scenario, staff_client, settings):
    settings.W2_NATIVE_ONLY = True
    settings.W2_OPERATIONS_READY = settings.W2_DELIVERY_ENABLED = True
    document = make_document(scenario)
    _, data = confirmation(staff_client, document)
    result = staff_client.post(confirm_url(), data)
    history = staff_client.get(result.context["rows"][0].detail_url)
    assert history.status_code == 200
    assert f'href="{batch_url()}"' in history.content.decode()
    assert reverse("admin:billing_billingrecord_change", args=[scenario.pk]) not in history.content.decode()
    assert staff_client.get(batch_url()).status_code == 200


@pytest.fixture
def verified_smtp_record(scenario, settings):
    settings.W2_NATIVE_ONLY = True
    settings.W2_OPERATIONS_READY = settings.W2_DELIVERY_ENABLED = True
    settings.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    settings.EMAIL_USE_TLS = True
    settings.EMAIL_USE_SSL = False
    account = scenario.member.guardian.parent_account
    account.email = "owner+dev@example.org"
    account.save(update_fields=["email"])
    consume_verification_code(account.email)
    return scenario


@pytest.fixture
def dev_invoice(verified_smtp_record, settings):
    settings.NATIVE_INVOICE_SERIES = "TEST-DEV"
    settings.W2_DEV_SMTP_VERIFIED_FROM = datetime(2026, 1, 1, tzinfo=UTC)
    return make_document(verified_smtp_record, series="TEST-DEV")


@pytest.fixture
def local_invoice(verified_smtp_record, settings, sender):
    sender.user_permissions.add(Permission.objects.get(codename="email_local_invoice"))
    settings.LOCAL_BILLING_ENABLED = True
    settings.NATIVE_INVOICE_SERIES = "FKC"
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    settings.W2_DEV_SMTP_VERIFIED_FROM = None
    return make_document(verified_smtp_record, series="FKC")


@pytest.mark.parametrize("route", ["individual", "batch"])
def test_local_smtp_requires_confirmation_and_replays(
    local_invoice, staff_client, sender, monkeypatch, route
):
    sent = []
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: sent.append(self) or 1)
    with pytest.raises(native_delivery.DeliveryRejected):
        native_delivery.deliver(local_invoice, actor=sender)
    assert not NativeInvoiceDeliveryAttempt.objects.exists()
    before = snapshot(local_invoice.billing_record)

    if route == "individual":
        url = reverse("billing:native-delivery", args=[local_invoice.pk])
        response = staff_client.get(url)
        assert response.status_code == 200
        data = page(response).inputs
        assert data["smtp_preview"]
    else:
        response, data = confirmation(staff_client, local_invoice)
        assert statuses(response) == {local_invoice.pk: "ready"}
        url = confirm_url()

    assert not sent
    assert not NativeInvoiceDeliveryAttempt.objects.exists()
    for _ in range(2):
        result = staff_client.post(url, {**data, "recipient": "outside@example.net"})
        assert result.status_code == (302 if route == "individual" else 200)
        if route == "batch":
            assert statuses(result) == {local_invoice.pk: "accepted"}

    message, = sent
    assert message.recipients() == ["owner+dev@example.org"]
    assert message.attachments[0].content == PDF
    assert native_delivery.portal_link(local_invoice) in message.body
    attempt = NativeInvoiceDeliveryAttempt.objects.get(document=local_invoice)
    assert attempt.outcome_code == "smtp_accepted"
    assert not native_delivery.retry_allowed(attempt)
    assert snapshot(local_invoice.billing_record) == before


@pytest.mark.parametrize(
    "change", ["disable_delivery", "revoke_verification", "change_series", "revoke_permission"]
)
def test_local_smtp_refuses_stale_confirmation(
    local_invoice, staff_client, sender, settings, monkeypatch, change
):
    from apps.accounts.models import EmailVerificationCode

    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: pytest.fail("unexpected SMTP"))
    _, data = confirmation(staff_client, local_invoice)
    if change == "disable_delivery":
        settings.W2_DELIVERY_ENABLED = False
    elif change == "revoke_verification":
        EmailVerificationCode.objects.all().delete()
    elif change == "change_series":
        settings.NATIVE_INVOICE_SERIES = "OTHER"
    else:
        sender.user_permissions.clear()
    staff_client.post(confirm_url(), data)
    assert not NativeInvoiceDeliveryAttempt.objects.exists()


@pytest.mark.parametrize("route", ["individual", "batch"])
def test_local_smtp_rejects_invoice_credited_after_preview(
    local_invoice, staff_client, monkeypatch, route
):
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: pytest.fail("unexpected SMTP"))
    if route == "individual":
        url = reverse("billing:native-delivery", args=[local_invoice.pk])
        data = page(staff_client.get(url)).inputs
        assert data["smtp_preview"]
    else:
        _, data = confirmation(staff_client, local_invoice)
        url = confirm_url()

    NativeInvoiceCorrection.objects.create(
        billing_record=local_invoice.billing_record,
        document=local_invoice,
        covered_month=local_invoice.covered_month,
        kind=NativeInvoiceCorrection.Kind.CREDIT,
        amount="1.00",
    )
    result = staff_client.post(url, data)
    if route == "individual":
        assert result.status_code == 409
        held = staff_client.get(url)
        assert not page(held).inputs.get("smtp_preview")
        assert "Rēķinam ir reģistrēta korekcija" in held.content.decode()
        assert "Adresāts nav pieejams" not in held.content.decode()
    else:
        assert result.status_code == 200
        assert statuses(result) == {local_invoice.pk: "blocked"}
        fresh = preview(staff_client, local_invoice)
        assert statuses(fresh) == {local_invoice.pk: "blocked"}
        assert not page(fresh).inputs.get("preview_token")
    assert not NativeInvoiceDeliveryAttempt.objects.exists()


def test_dev_smtp_requires_preview(dev_invoice, staff_client, sender, monkeypatch):
    sent = []
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: sent.append(self) or 1)
    with pytest.raises(native_delivery.DeliveryRejected):
        native_delivery.deliver(dev_invoice, actor=sender)
    response, data = confirmation(staff_client, dev_invoice)
    assert "SMTP" in response.content.decode() and not sent
    data["recipient"] = "other@example.org"
    for _ in range(2):
        result = staff_client.post(confirm_url(), data)
        assert statuses(result)[dev_invoice.pk] == "accepted"
    message, = sent
    assert message.connection.timeout == 5
    assert message.recipients() == ["owner+dev@example.org"]
    assert message.attachments[0].content == PDF
    assert native_delivery.portal_link(dev_invoice) in message.body
    assert dev_invoice.delivery_attempt.outcome_code == "smtp_accepted"


@pytest.mark.parametrize("setting,value", [
    ("W2_DEV_SMTP_VERIFIED_FROM", None),
    ("DEBUG", True),
    ("W2_NATIVE_ONLY", False), ("EMAIL_USE_TLS", False),
    ("EMAIL_BACKEND", "django.core.mail.backends.locmem.EmailBackend"),
    ("NATIVE_INVOICE_SERIES", "TEST-W2"),
])
def test_dev_smtp_rechecks_gate(dev_invoice, staff_client, settings, setting, value, monkeypatch):
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: pytest.fail("unexpected SMTP"))
    _, data = confirmation(staff_client, dev_invoice)
    setattr(settings, setting, value)
    staff_client.post(confirm_url(), data)
    assert not NativeInvoiceDeliveryAttempt.objects.exists()


def test_dev_smtp_failure_is_not_retried(dev_invoice, staff_client, monkeypatch, caplog):
    sent = []

    def fail(message):
        sent.append(message)
        raise OSError("private SMTP detail")

    monkeypatch.setattr(mail.EmailMessage, "send", fail)
    _, data = confirmation(staff_client, dev_invoice)
    for _ in range(2):
        result = staff_client.post(confirm_url(), data)
        assert statuses(result)[dev_invoice.pk] == "failed"
    assert len(sent) == 1
    assert "private SMTP detail" not in caplog.text
    assert not native_delivery.retry_allowed(dev_invoice.delivery_attempt)


def test_dev_smtp_requires_current_verified_owner(dev_invoice, staff_client, monkeypatch):
    from apps.accounts.models import EmailVerificationCode

    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: pytest.fail("unexpected SMTP"))
    _, data = confirmation(staff_client, dev_invoice)
    EmailVerificationCode.objects.all().delete()
    staff_client.post(confirm_url(), data)
    assert not NativeInvoiceDeliveryAttempt.objects.exists()


def test_dev_smtp_changed_guardian_snapshot_is_blocked(dev_invoice, staff_client, monkeypatch):
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: pytest.fail("unexpected SMTP"))
    guardian = dev_invoice.billing_record.member.guardian
    guardian.family_name = "Different"
    guardian.save(update_fields=["family_name"])
    assert statuses(preview(staff_client, dev_invoice))[dev_invoice.pk] == "blocked"


def test_dev_smtp_two_guardians_receive_only_their_own_pdf(dev_invoice, staff_client, monkeypatch):
    from copy import copy

    from apps.members.models import Member
    from tests.support import make_guardian

    other = copy(dev_invoice.billing_record)
    other.pk = None
    guardian = make_guardian(full_name="Second Family", email="second@example.net")
    consume_verification_code(guardian.parent_account.email)
    other.member = Member.objects.create(full_name="Second Child", guardian=guardian)
    other.save(force_insert=True)
    second = make_document(other, number=2, series="TEST-DEV", pdf=PDF + b"\n% second")
    sent = []
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: sent.append(self) or 1)
    _, data = confirmation(staff_client, dev_invoice, second)
    staff_client.post(confirm_url(), data)
    assert [(m.recipients(), m.attachments[0].content) for m in sent] == [
        (["owner+dev@example.org"], PDF),
        (["second@example.net"], PDF + b"\n% second"),
    ]


def test_single_dev_smtp_stale_address(dev_invoice, staff_client, monkeypatch):
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: pytest.fail("unexpected SMTP"))
    url = reverse("billing:native-delivery", args=[dev_invoice.pk])
    data = page(staff_client.get(url)).inputs
    assert data["smtp_preview"]
    account = dev_invoice.billing_record.member.guardian.parent_account
    account.email = "replacement@example.net"
    account.save(update_fields=["email"])
    consume_verification_code(account.email)
    assert staff_client.post(url, data).status_code == 409
    assert not NativeInvoiceDeliveryAttempt.objects.exists()


def test_dev_smtp_requires_new_proof(dev_invoice, staff_client, settings):
    from django.utils import timezone

    settings.W2_DEV_SMTP_VERIFIED_FROM = timezone.now()
    assert statuses(preview(staff_client, dev_invoice))[dev_invoice.pk] == "blocked"
    consume_verification_code(dev_invoice.billing_record.member.guardian.parent_account.email)
    assert statuses(preview(staff_client, dev_invoice))[dev_invoice.pk] == "ready"


def test_dev_smtp_slow_batch_defers_unsent(dev_invoice, staff_client, monkeypatch):
    second = make_document(dev_invoice.billing_record, month="2026-06", number=2, series="TEST-DEV")
    sent = []
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: sent.append(self) or 1)
    monkeypatch.setattr(native_delivery_batch, "monotonic", lambda: len(sent) * 15)
    _, data = confirmation(staff_client, dev_invoice, second)
    response = staff_client.post(confirm_url(), data)
    assert statuses(response) == {dev_invoice.pk: "accepted", second.pk: "deferred"}
    assert not NativeInvoiceDeliveryAttempt.objects.filter(document=second).exists()
    _, data = confirmation(staff_client, second)
    staff_client.post(confirm_url(), data)
    assert len(sent) == 2
