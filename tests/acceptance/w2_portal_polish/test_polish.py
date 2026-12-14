"""Synthetic end-to-end UAT contracts for the Hub and parent portal."""
import re
import subprocess
from decimal import Decimal
from html.parser import HTMLParser

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import Client
from django.urls import reverse

from tests.acceptance.w2_delivery.test_delivery import accepted
from tests.acceptance.w2_native.test_native_issuance import (
    browser_path, frozen,
)

pytest_plugins = ("tests.acceptance.w2_hub.test_hub_native",
                  "tests.acceptance.w2_delivery.test_delivery",)
pytestmark = pytest.mark.django_db(transaction=True)


class Articles(HTMLParser):
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.current = None
        self.articles = []

    def handle_starttag(self, tag, attrs):
        if tag == 'article':
            self.depth += 1
            if self.depth == 1:
                self.current = {'text': [], 'links': [], 'hidden': False}
        if self.current is not None:
            attrs = dict(attrs)
            if 'hidden' in attrs or 'display:none' in attrs.get('style', '').replace(' ', ''):
                self.current['hidden'] = True
            if tag == 'a':
                self.current['links'].append(attrs.get('href', ''))

    def handle_endtag(self, tag):
        if tag == 'article' and self.depth:
            self.depth -= 1
            if not self.depth:
                self.articles.append(self.current)
                self.current = None

    def handle_data(self, data):
        if self.current is not None:
            self.current['text'].append(data)


def browser(response, tmp_path, name):
    assert response.status_code == 200
    page = tmp_path / (name + '.html')
    page.write_bytes(response.content)
    return subprocess.run(
        [browser_path(), '--no-sandbox', '--disable-gpu', '--dump-dom', page.as_uri()],
        capture_output=True, text=True, timeout=30, check=True,
    ).stdout


def legacy_row(record):
    from apps.billing.models import BillingInvoice
    return BillingInvoice.objects.create(
        billing_record=record, sequence=47, due_date='2026-05-20',
        covered_month='2026-05-01', amount=Decimal('37.25'),
        external_invoice_id='synthetic-provider-id', external_status='sent',
    )


def assert_no_legacy(dom, record):
    assert 'Invoice Ninja' not in dom
    assert 'IN statuss' not in dom
    assert 'Rēķinu priekšskatījums' not in dom
    if record:
        assert reverse('admin:billing_billingrecord_push', args=[record.pk]) not in dom
    assert 'Izrakstīt rēķinus →' not in dom


def test_native_hub_preview_and_legacy_rows(hub, tmp_path, settings):
    app, record, staff, _ = hub
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    url = reverse('admin_hub:billing', args=[app.pk])
    with frozen('2026-05-09T12:00:00'):
        dom = browser(staff.get(url), tmp_path, 'staff-preview')
        assert_no_legacy(dom, record)
        assert reverse('admin_hub:native-preview', args=[app.pk, record.pk]) in dom
        assert len(re.findall(r'class="card__step"[^>]*>\s*6\s*<', dom)) == 1
        row = legacy_row(record)
        before = list(type(row).objects.filter(pk=row.pk).values())
        dom = browser(staff.get(url), tmp_path, 'staff-persisted')
        assert_no_legacy(dom, record)
        assert list(type(row).objects.filter(pk=row.pk).values()) == before
        queue = staff.get(reverse('admin_hub:invoices'))
        assert queue.status_code == 200
        assert 'Invoice Ninja' in queue.content.decode()


def test_native_mode_without_issue_permission_or_record(hub, settings):
    app, record, _, _ = hub
    user = get_user_model().objects.create_user(username='synthetic-viewer', is_staff=True)
    staff = Client()
    staff.force_login(user)
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = False
    url = reverse('admin_hub:billing', args=[app.pk])
    legacy_row(record)
    response = staff.get(url)
    assert response.status_code == 200
    assert_no_legacy(response.content.decode(), record)
    record.delete()
    response = staff.get(url)
    assert response.status_code == 200
    assert_no_legacy(response.content.decode(), None)


def test_legacy_mode_preserves_preview_and_persisted_rows(hub, settings):
    app, record, staff, _ = hub
    settings.NATIVE_INVOICE_SERIES = ''
    url = reverse('admin_hub:billing', args=[app.pk])
    preview = staff.get(url).content.decode()
    assert 'Invoice Ninja' in preview and 'Rēķinu priekšskatījums' in preview
    assert reverse('admin:billing_billingrecord_push', args=[record.pk]) in preview
    legacy_row(record)
    persisted = staff.get(url).content.decode()
    assert 'Invoice Ninja' in persisted and 'IN statuss' in persisted
    assert '37,25' in persisted or '37.25' in persisted
    assert reverse('admin:billing_billingrecord_push', args=[record.pk]) in persisted


def test_parent_issued_facts_visibility_and_ownership(delivery, tmp_path):
    record, _, doc, _, _, owner, foreign = delivery
    url = reverse('registrations:parent-portal')
    pdf = reverse('billing:native-parent-download', args=[doc.pk])
    assert pdf not in owner.get(url).content.decode()
    accepted(delivery)
    # Change live fields after issue to prove the card uses issued snapshots.
    record.member.full_name = 'Changed Synthetic Name'
    record.member.save(update_fields=['full_name'])
    record.plan.currency = 'USD'
    record.plan.save(update_fields=['currency'])
    dom = browser(owner.get(url), tmp_path, 'parent')
    parsed = Articles()
    parsed.feed(dom)
    cards = [card for card in parsed.articles if pdf in card['links']]
    assert len(cards) == 1 and not cards[0]['hidden']
    text = ' '.join(cards[0]['text'])
    for value in (doc.number_display, doc.member_name, doc.covered_month,
                  doc.issue_date.strftime('%d.%m.%Y'), doc.due_date.strftime('%d.%m.%Y'),
                  doc.currency):
        assert value in text
    assert re.search(r'50[,.]00', text)
    assert 'maksājuma statuss nav pārbaudīts' in text.lower()
    assert 'Changed Synthetic Name' not in text and 'USD' not in text
    assert doc.sha256 not in text and 'Nav rēķinu' not in dom
    assert owner.get(pdf).status_code == 200
    other = browser(foreign.get(url), tmp_path, 'other-parent')
    for value in (doc.number_display, doc.member_name, doc.covered_month, pdf):
        assert value not in other
    assert foreign.get(pdf).status_code in (403, 404)


def test_legacy_parent_rows_remain_visible(delivery):
    record, _, doc, _, _, owner, _ = delivery
    row = legacy_row(record)
    before = owner.get(reverse('registrations:parent-portal')).content.decode()
    assert '#47' in before and ('37,25' in before or '37.25' in before)
    accepted(delivery)
    after = owner.get(reverse('registrations:parent-portal')).content.decode()
    assert '#47' in after and ('37,25' in after or '37.25' in after)
    assert reverse('billing:native-parent-download', args=[doc.pk]) in after
    row.refresh_from_db()
    assert row.external_invoice_id == 'synthetic-provider-id'


def test_postgresql_18():
    assert connection.vendor == 'postgresql'
    assert connection.pg_version // 10000 == 18
