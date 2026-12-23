"""W2 D3 black-box acceptance; all people and addresses are synthetic."""
import hashlib
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from urllib.parse import urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import mail
from django.db import connection, connections
from django.test import Client
from django.urls import NoReverseMatch, reverse

from tests.acceptance.w2_native.test_native_issuance import (
    Form, body, browser_path, frozen, issue, snapshot,
)
from tests.support import make_guardian

pytest_plugins = ("tests.acceptance.w2_native.test_native_issuance",)
pytestmark = pytest.mark.django_db(transaction=True)


def route(name, pk):
    try:
        return reverse('billing:' + name, args=[pk])
    except NoReverseMatch:
        pytest.fail('Missing W2 delivery URL: billing:' + name)


def attempts(document):
    from apps.billing.models import NativeInvoiceDeliveryAttempt
    return NativeInvoiceDeliveryAttempt.objects.filter(document=document).order_by('pk')


def parent(account):
    from apps.accounts.session import PARENT_ACCOUNT_SESSION_KEY
    c = Client()
    session = c.session
    session[PARENT_ACCOUNT_SESSION_KEY] = account.pk
    session.save()
    return c


@pytest.fixture
def delivery(scenario, settings):
    from apps.accounts.services import issue_one_time_code, verify_one_time_code
    from apps.billing.models import NativeInvoiceDocument
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = True
    settings.SITE_URL = 'https://club.example.invalid'
    # A configured non-test backend must not be used, even with the gate enabled.
    settings.EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
    record, staff, _ = scenario
    account = record.member.guardian.parent_account
    code = issue_one_time_code(account.email)
    assert verify_one_time_code(account.email, code).pk == account.pk
    with frozen('2026-05-09T12:00:00'):
        _, staff_download, pdf, _ = issue(staff, record, '2026-05')
    doc = NativeInvoiceDocument.objects.get(billing_record=record)
    other = make_guardian(full_name='Otra Persona', email='other@example.invalid')
    return record, staff, doc, pdf, staff_download, parent(record.member.guardian.parent_account), parent(other.parent_account)


def confirmation(staff, doc):
    response = staff.get(route('native-delivery', doc.pk))
    assert response.status_code == 200
    form = Form()
    form.feed(response.content.decode())
    assert form.inputs.get('csrfmiddlewaretoken')
    return response, form.inputs


def send(staff, doc, inputs):
    return staff.post(route('native-delivery', doc.pk), inputs)


def accepted(delivery):
    _, staff, doc, _, _, _, _ = delivery
    _, inputs = confirmation(staff, doc)
    response = send(staff, doc, inputs)
    assert response.status_code in (200, 302, 303)
    return inputs


def test_journey_attachment_portal_and_audit(delivery, caplog):
    from apps.core.models import AuditEvent
    record, staff, doc, pdf, staff_url, owner, foreign = delivery
    original = snapshot(record)
    with caplog.at_level('DEBUG'):
        accepted(delivery)
        assert len(mail.outbox) == 1
        message = mail.outbox[0]
        assert message.to == ['synthetic@example.invalid']
        assert len(message.attachments) == 1
        attachment = message.attachments[0]
        assert attachment[1] == pdf and attachment[2] == 'application/pdf'
        assert hashlib.sha256(pdf).hexdigest() == doc.sha256
        link = route('native-parent-download', doc.pk)
        assert settings_origin(message.body, link)
        portal = owner.get(reverse('registrations:parent-portal'))
        assert portal.status_code == 200 and link in portal.content.decode()
        text = portal.content.decode().lower()
        assert 'maksājuma statuss nav pārbaudīts' in text
        result = owner.get(link)
        assert result.status_code == 200 and body(result) == pdf
        assert 'no-store' in result.get('Cache-Control', '')
        assert body(staff.get(staff_url)) == pdf
        assert foreign.get(link).status_code in (403, 404)
        assert link not in foreign.get(reverse('registrations:parent-portal')).content.decode()
        anon = Client().get(link)
        assert anon.status_code == 302 and '/register/' in anon['Location']
    rows = attempts(doc)
    assert rows.count() == 1 and rows.get().status == 'accepted'
    assert snapshot(record) == original
    audit = list(AuditEvent.objects.filter(action__in=['native_invoice_delivery', 'native_invoice_access']).values())
    assert {a['action'] for a in audit} == {'native_invoice_delivery', 'native_invoice_access'}
    output = repr(audit) + caplog.text
    for secret in ('synthetic@example.invalid', 'Līga Parauga', 'Rūdis Paraugs', 'https://club.example.invalid'):
        assert secret not in output


def settings_origin(text, path):
    links = re.findall(r'https?://[^\s<>"\']+', text)
    return len(links) == 1 and urlsplit(links[0]).netloc == 'club.example.invalid' and urlsplit(links[0]).scheme == 'https' and urlsplit(links[0]).path == path


def test_admin_form_browser_csrf_and_permission(delivery, tmp_path):
    record, staff, doc, _, _, _, _ = delivery
    page = staff.get(reverse('admin:billing_billingrecord_change', args=[record.pk]))
    assert page.status_code == 200 and route('native-delivery', doc.pk) in page.content.decode()
    response, inputs = confirmation(staff, doc)
    html = tmp_path / 'delivery.html'
    html.write_bytes(response.content)
    dom = subprocess.run([browser_path(), '--no-sandbox', '--disable-gpu', '--dump-dom', html.as_uri()], capture_output=True, text=True, timeout=30, check=True).stdout
    assert re.search(r'<form[^>]*method="post"', dom, re.I)
    assert 'csrfmiddlewaretoken' in dom and doc.number_display in dom
    assert staff.post(route('native-delivery', doc.pk), {}).status_code == 403
    user = get_user_model().objects.create_user(username='read-only', is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename='view_nativeinvoicedocument'))
    denied = Client(enforce_csrf_checks=True)
    denied.force_login(user)
    denied_token = staff.cookies['csrftoken'].value
    denied.cookies['csrftoken'] = denied_token
    assert denied.post(route('native-delivery', doc.pk), {'csrfmiddlewaretoken': denied_token}).status_code in (403, 404)
    assert not attempts(doc).exists()


def test_owner_checked_on_every_request_and_hash(delivery):
    record, _, doc, _, _, owner, foreign = delivery
    link = route('native-parent-download', doc.pk)
    assert owner.get(link).status_code in (403, 404)
    accepted(delivery)
    assert owner.get(link).status_code == 200
    record.member.guardian = make_guardian(full_name='New Owner', email='new@example.invalid')
    record.member.save(update_fields=['guardian'])
    assert owner.get(link).status_code in (403, 404)
    new_owner = parent(record.member.guardian.parent_account)
    assert new_owner.get(link).status_code == 200
    doc.pdf_bytes = b'%PDF-tampered'
    doc.save(update_fields=['pdf_bytes'])
    assert new_owner.get(link).status_code in (404, 409, 422, 500)
    assert foreign.get(link).status_code in (403, 404)


def test_gate_series_recipient_origin_and_egress(delivery, settings, monkeypatch):
    record, staff, doc, _, _, _, _ = delivery
    _, inputs = confirmation(staff, doc)
    def forbidden(*args, **kwargs):
        pytest.fail('network or configured SMTP backend reached')
    monkeypatch.setattr('django.core.mail.backends.smtp.EmailBackend.send_messages', forbidden)
    monkeypatch.setattr('requests.sessions.Session.request', forbidden)
    monkeypatch.setattr('socket.socket.connect', forbidden)

    def assert_refused(status, reason):
        response = send(staff, doc, inputs)
        assert response.status_code == status
        assert response.content.decode() == reason
        assert not attempts(doc).exists()

    assert not connection.in_atomic_block
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    assert send(staff, doc, inputs).status_code == 404
    assert not attempts(doc).exists()
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = True
    doc.series = 'LIVE'
    doc.save(update_fields=['series'])
    assert_refused(409, 'not_test_series')
    doc.series = 'TEST-W2'
    doc.save(update_fields=['series'])
    account = record.member.guardian.parent_account
    account.email = 'live@example.com'
    account.save(update_fields=['email'])
    assert_refused(422, 'recipient_not_synthetic')
    account.email = 'synthetic@example.invalid'
    account.save(update_fields=['email'])
    with patch('apps.billing.native_delivery.send_test_message') as sink:
        for invalid_origin in ('https://club.example.invalid:abc', 'https://club.example.invalid:65536'):
            settings.SITE_URL = invalid_origin
            assert_refused(409, 'site_url_invalid')
            sink.assert_not_called()
        settings.SITE_URL = 'https://club.example.invalid'
        account.email = 'unverified@example.invalid'
        account.save(update_fields=['email'])
        assert_refused(422, 'recipient_unverified')
        sink.assert_not_called()
    account.email = 'synthetic@example.invalid'
    account.save(update_fields=['email'])
    inputs.update({'recipient': 'attacker@example.com', 'origin': 'https://attacker.example', 'url': 'https://attacker.example/'})
    assert send(staff, doc, inputs).status_code in (200, 302, 303)
    assert mail.outbox[0].to == ['synthetic@example.invalid']
    assert settings_origin(mail.outbox[0].body, route('native-parent-download', doc.pk))


@pytest.mark.parametrize(('result', 'status'), [(RuntimeError('sensitive synthetic error'), 'failed'), (0, 'unknown')])
def test_failure_and_unknown_are_durable_and_not_retried(delivery, result, status, caplog):
    _, staff, doc, _, _, _, _ = delivery
    _, inputs = confirmation(staff, doc)
    def sink(message):
        assert attempts(doc).count() == 1, 'intent must commit before sink is touched'
        if isinstance(result, Exception):
            raise result
        return result
    with caplog.at_level('DEBUG'), patch('apps.billing.native_delivery.send_test_message', side_effect=sink) as mocked:
        send(staff, doc, inputs)
        send(staff, doc, inputs)
        assert mocked.call_count == 1
    assert attempts(doc).get().status == status
    assert 'sensitive synthetic error' not in caplog.text
    response, _ = confirmation(staff, doc)
    assert status in response.content.decode().lower()


def test_repeated_and_concurrent_confirmation_postgresql(delivery):
    if connection.vendor != 'postgresql':
        if os.environ.get('W2_STRICT_ACCEPTANCE') == '1':
            pytest.fail('PostgreSQL required for strict concurrency acceptance')
        pytest.skip('PostgreSQL required for concurrency acceptance')
    _, staff, doc, _, _, _, _ = delivery
    _, inputs = confirmation(staff, doc)
    session = staff.cookies['sessionid'].value
    csrf = staff.cookies['csrftoken'].value
    barrier = Barrier(2)
    def worker(_):
        connections.close_all()
        c = Client(enforce_csrf_checks=True)
        c.cookies['sessionid'] = session
        c.cookies['csrftoken'] = csrf
        try:
            barrier.wait(timeout=10)
            return send(c, doc, inputs).status_code
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, range(2)))
    assert all(code in (200, 302, 303, 409) for code in results)
    send(staff, doc, inputs)
    assert attempts(doc).count() == 1 and len(mail.outbox) == 1
