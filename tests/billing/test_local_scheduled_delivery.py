import pytest
from django.core import mail

from apps.billing.models import NativeInvoiceCorrection, NativeInvoiceDeliveryAttempt
from tests.admin_hub.test_native_delivery_batch import (
    local_invoice as local_invoice,
    sender as sender,
    verified_smtp_record as verified_smtp_record,
)
from tests.billing.test_native_delivery import make_document, scenario as scenario

pytestmark = pytest.mark.django_db(transaction=True)


def test_scheduled_first_delivery_only(local_invoice, sender, settings, monkeypatch):
    from apps.billing import scheduled_delivery as jobs

    sent = []
    queued = []
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: sent.append(self) or 1)
    monkeypatch.setattr(jobs, "async_task", lambda func, *args: queued.append(args))
    assert jobs.dispatch() == 0
    settings.LOCAL_INVOICE_AUTO_ENABLED = True
    settings.LOCAL_INVOICE_AUTO_USER_ID = sender.pk
    doc = make_document(local_invoice.billing_record, series="FKC", number=2, month="2026-06")
    make_document(local_invoice.billing_record, series="TEST-DEV", number=3, month="2026-07")
    assert jobs.dispatch() == 2
    args, earlier = queued
    assert args[0] == doc.pk
    settings.W2_FINANCIAL_PAUSED = True
    assert jobs.send_one(*args) == "held"
    settings.W2_FINANCIAL_PAUSED = False
    assert jobs.send_one(*args) == "accepted"
    assert jobs.send_one(*earlier) == "accepted"
    jobs.send_one(*args)
    assert jobs.dispatch() == 0
    message, older = sent
    assert local_invoice.number_display in older.subject
    assert message.to == ["owner+dev@example.org"]
    assert "test" not in (message.subject + message.body).lower()
    assert NativeInvoiceDeliveryAttempt.objects.count() == 2


def test_scheduled_rechecks_owner_and_permission(local_invoice, sender, settings, monkeypatch):
    from apps.billing import scheduled_delivery as jobs

    settings.LOCAL_INVOICE_AUTO_ENABLED = True
    settings.LOCAL_INVOICE_AUTO_USER_ID = sender.pk
    queued = []
    monkeypatch.setattr(jobs, "async_task", lambda func, *args: queued.append(args))
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: pytest.fail("unexpected send"))
    assert jobs.dispatch() == 1
    args, = queued
    guardian = local_invoice.billing_record.member.guardian
    guardian.first_name = "Different Guardian"
    guardian.save()
    assert jobs.send_one(*args) == "held"
    sender.user_permissions.clear()
    assert jobs.dispatch() == 0
    assert not NativeInvoiceDeliveryAttempt.objects.exists()


def test_scheduled_holds_invoice_credited_after_queueing(local_invoice, sender, settings, monkeypatch):
    from apps.billing import scheduled_delivery as jobs

    settings.LOCAL_INVOICE_AUTO_ENABLED = True
    settings.LOCAL_INVOICE_AUTO_USER_ID = sender.pk
    queued = []
    monkeypatch.setattr(jobs, "async_task", lambda func, *args: queued.append(args))
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: pytest.fail("unexpected send"))
    assert jobs.dispatch() == 1
    args, = queued
    NativeInvoiceCorrection.objects.create(
        billing_record=local_invoice.billing_record,
        document=local_invoice,
        covered_month=local_invoice.covered_month,
        kind=NativeInvoiceCorrection.Kind.CREDIT,
        amount=local_invoice.amount,
    )
    assert jobs.send_one(*args) == "held"
    assert jobs.dispatch() == 0
    assert not NativeInvoiceDeliveryAttempt.objects.exists()


def test_daily_schedule_registration_and_worker(local_invoice, sender, settings, monkeypatch):
    from django.core.management import call_command
    from django.core.management.base import CommandError
    from django.utils import timezone
    from django_q.conf import Conf
    from django_q.models import Schedule
    from django_q.tasks import async_task

    monkeypatch.setattr(Conf, "SYNC", True)

    sent = []
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: sent.append(self) or 1)
    with pytest.raises(CommandError):
        call_command("schedule_local_invoice_delivery")
    settings.LOCAL_INVOICE_AUTO_ENABLED = True
    settings.LOCAL_INVOICE_AUTO_USER_ID = sender.pk
    with monkeypatch.context() as patch:
        patch.setattr(settings, "SITE_URL", "http://localhost")
        with pytest.raises(CommandError, match="SITE_URL"):
            call_command("schedule_local_invoice_delivery")
    for _ in range(2):
        call_command("schedule_local_invoice_delivery")
    schedule = Schedule.objects.get(name="local-invoice-delivery")
    assert schedule.schedule_type == Schedule.DAILY
    assert timezone.localtime(schedule.next_run).strftime("%H:%M") == "09:00"
    assert not sent
    for _ in range(2):
        async_task(schedule.func, sync=True)
    assert len(sent) == 1


def test_test_sink_permission_cannot_email_local(local_invoice, sender, settings):
    from django.contrib.auth.models import Permission

    from apps.billing import native_delivery, scheduled_delivery

    sender.user_permissions.remove(Permission.objects.get(codename="email_local_invoice"))
    settings.LOCAL_INVOICE_AUTO_ENABLED = True
    settings.LOCAL_INVOICE_AUTO_USER_ID = sender.pk
    assert not native_delivery.user_can_deliver(sender)
    assert not scheduled_delivery.dispatch()


def test_test_reviewer_cannot_close_local_attempt(local_invoice):
    from django.urls import reverse

    from tests.billing.test_native_delivery_recovery import _hub_application, _permission_user

    application = _hub_application(local_invoice.billing_record)
    attempt = NativeInvoiceDeliveryAttempt.objects.create(document=local_invoice, status="unknown")
    _, client = _permission_user("test-only", "recover_native_invoice_delivery")
    urls = [
        reverse("billing:native-delivery", args=[local_invoice.pk]),
        reverse("admin_hub:native-delivery", args=[application.pk, local_invoice.pk]),
    ]
    from django.middleware.csrf import get_token
    from django.test import RequestFactory

    request = RequestFactory().get("/")
    token = get_token(request)
    client.cookies["csrftoken"] = request.META["CSRF_COOKIE"]
    for url in urls:
        assert client.get(url).status_code == 404
        assert client.post(url, {
            "action": "close", "attempt_id": attempt.pk, "csrfmiddlewaretoken": token,
        }).status_code == 404
    attempt.refresh_from_db()
    assert attempt.status == "unknown"
    _, reviewer = _permission_user("local-review", "recover_local_invoice_delivery")
    for url in urls:
        assert reviewer.get(url).status_code == 200
