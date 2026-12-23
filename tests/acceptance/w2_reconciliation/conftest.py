"""Shared fixtures and the public D5 acceptance interface."""

from datetime import date
from decimal import Decimal
from functools import lru_cache
from html.parser import HTMLParser
from importlib import import_module
from secrets import token_hex

import pytest
from django.apps import apps
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import NoReverseMatch, reverse

from tests.acceptance.w2_native.test_native_issuance import Form, frozen, issue

SOURCE = "fixture:d5-account"
SECOND_SOURCE = "fixture:d5-other-account"
REFERENCE = "fixture:d5-synthetic-tx-private-42"
REASON = "D5 synthetic private reversal reason"
PERSONAL_ID = "SYNTHETIC-D5-PERSONAL-ID"
INSTANT = "2026-05-09T12:00:00"
VALUE_DATE = date(2026, 5, 8)
PERMISSIONS = (
    "record_native_payment_receipt",
    "allocate_native_payment_receipt",
    "reverse_native_payment_allocation",
)
SUCCESS = (200, 302, 303)
REJECTED = (400, 403, 404, 409, 422)
AUDITS = (
    "native_payment_receipt_recorded",
    "native_payment_allocated",
    "native_payment_allocation_reversed",
)


def endpoint():
    try:
        return reverse("admin_hub:native-reconciliation")
    except NoReverseMatch:
        pytest.fail(
            "Missing dedicated Hub route admin_hub:native-reconciliation", pytrace=False
        )


def ledger():
    return tuple(
        apps.get_model("billing", name)
        for name in (
            "NativePaymentReceipt",
            "NativePaymentAllocation",
            "NativePaymentAllocationReversal",
        )
    )


def service():
    return import_module("apps.billing.native_reconciliation")


def audit_rows():
    from apps.core.models import AuditEvent

    return AuditEvent.objects.filter(action__in=AUDITS)


def state():
    return tuple(list(model.objects.order_by("pk").values()) for model in ledger()) + (
        list(audit_rows().order_by("pk").values()),
    )


@pytest.fixture
def d5_settings(settings):
    endpoint()  # A concise, intentional red result on the preimplementation baseline.
    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {
        SOURCE: "Synthetic account",
        SECOND_SOURCE: "Second synthetic account",
    }
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = True
    settings.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES = {}
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"


@pytest.fixture
def d5_client(d5_settings):
    """Staff access with an empty ledger and no issued invoices."""
    staff = get_user_model().objects.create_superuser(username="w2staff")
    client = Client(enforce_csrf_checks=True)
    with frozen(INSTANT):
        client.force_login(staff)
        yield client


@pytest.fixture
def d5_documents(hub, d5_settings):
    """Build the requested number of real invoices through HTTP issuance."""
    from apps.billing.models import BillingRecord, NativeInvoiceDocument
    from apps.members.models import Member
    from apps.registrations.models import RegistrationApplication

    application, first, client, owner = hub
    member = first.member
    member.personal_id = PERSONAL_ID
    member.save(update_fields=["personal_id"])

    def issue_documents(count):
        records = [first]
        for index in range(2, count + 1):
            member = Member.objects.create(
                full_name=f"D5 Synthetic Child {index}", guardian=first.member.guardian
            )
            RegistrationApplication.objects.create(approved_member=member)
            records.append(
                BillingRecord.objects.create(
                    member=member,
                    plan=first.plan,
                    season=first.season,
                    status=BillingRecord.Status.CONFIRMED,
                    base_amount=Decimal("100"),
                    final_amount=Decimal("100"),
                )
            )
        documents = []
        for record in records:
            record.base_amount = record.final_amount = Decimal("100.00")
            record.first_billing_month = "2026-05"
            record.scheduled_installment_count = 1
            record.save()
            issue(client, record, "2026-05")
            documents.append(NativeInvoiceDocument.objects.get(billing_record=record))
        return application, client, owner, documents

    with frozen(INSTANT):
        client.force_login(get_user_model().objects.get(username="w2staff"))
        yield issue_documents


@pytest.fixture
def d5_one_document(d5_documents):
    return d5_documents(1)


@pytest.fixture
def d5_two_documents(d5_documents):
    return d5_documents(2)


@pytest.fixture
def d5(d5_documents):
    return d5_documents(3)


@pytest.fixture(scope="module")
def _render_scope_invoice():
    """Share real PDF bytes for identical synthetic invoice snapshots."""
    from apps.billing.native_issuance import render_pdf

    return lru_cache(maxsize=3)(render_pdf)


@pytest.fixture
def d5_scope_documents(d5_documents, monkeypatch, _render_scope_invoice):
    """Issue fresh documents for cases that exercise access and scoping."""
    from apps.billing import native_issuance

    def issue_with_cached_render(count):
        # NativeInvoiceData is frozen and contains every fact printed in the
        # PDF. Numbering, storage and auditing still run through HTTP issuance.
        with monkeypatch.context() as patch:
            patch.setattr(native_issuance, "render_pdf", _render_scope_invoice)
            return d5_documents(count)

    return issue_with_cached_render


def new_staff(name, *codenames, is_staff=True):
    from django.contrib.auth.models import Permission

    user = get_user_model().objects.create_user(name, is_staff=is_staff)
    for codename in codenames:
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label="billing", codename=codename)
        )
    client = Client(enforce_csrf_checks=True)
    client.force_login(user)
    # Read-only views need not render a CSRF form. Give negative POST tests a
    # valid cookie and token so they reach authorization instead of failing CSRF.
    client.cookies["csrftoken"] = token_hex(16)
    return user, client


def receipt_payload(
    *,
    amount="120.00",
    reference=REFERENCE,
    source=SOURCE,
    currency="EUR",
    value_date=None,
):
    return {
        "intent": "record",
        "source": source,
        "reference": reference,
        "amount": amount,
        "currency": currency,
        "value_date": VALUE_DATE.isoformat() if value_date is None else value_date,
    }


def post(client, data, *, receipt=None):
    response = client.get(endpoint(), {"receipt": receipt.pk} if receipt else {})
    if response.status_code != 200:
        return response
    form = Form()
    form.feed(response.content.decode())
    token = form.inputs.get("csrfmiddlewaretoken") or client.cookies["csrftoken"].value
    return client.post(endpoint(), {"csrfmiddlewaretoken": token, **data})


def record(client, **kwargs):
    payload = receipt_payload(**kwargs)
    response = post(client, payload)
    assert response.status_code in SUCCESS, response.content[:500]
    return ledger()[0].objects.get(
        source=payload["source"], reference=payload["reference"]
    )


def allocation_payload(receipt, *lines):
    return {
        "intent": "preview_allocate",
        "receipt": str(receipt.pk),
        "document": [str(doc.pk) for doc, _ in lines],
        "amount": [amount for _, amount in lines],
    }


def reversal_payload(receipt, allocation, reason=REASON):
    return {
        "intent": "preview_reverse",
        "receipt": str(receipt.pk),
        "allocation": str(allocation.pk),
        "reason": reason,
    }


class ConfirmationForm(HTMLParser):
    def __init__(self, intent):
        super().__init__()
        self.intent = intent
        self.active = False
        self.inputs = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form" and attrs.get("data-d5-form") == self.intent:
            assert attrs.get("method", "").lower() == "post"
            assert attrs.get("action") in (None, "", endpoint())
            self.active = True
        if self.active and tag == "input" and attrs.get("name"):
            self.inputs.setdefault(attrs["name"], []).append(attrs.get("value", ""))

    def handle_endtag(self, tag):
        if tag == "form":
            self.active = False


def signed(client, payload, receipt):
    response = post(client, payload, receipt=receipt)
    assert response.status_code == 200, response.content[:500]
    intent = payload["intent"].replace("preview_", "confirm_")
    form = ConfirmationForm(intent)
    form.feed(response.content.decode())
    for name in ("csrfmiddlewaretoken", "preview_token", "operation_id"):
        assert form.inputs.get(name, [""])[0], f"Missing confirmation input {name}"
    assert form.inputs.get("intent") == [intent]
    assert form.inputs.get("receipt") == [str(receipt.pk)]
    if intent == "confirm_allocate":
        actual = dict(
            zip(
                form.inputs["document"],
                map(Decimal, form.inputs["amount"]),
                strict=True,
            )
        )
        expected = dict(
            zip(payload["document"], map(Decimal, payload["amount"]), strict=True)
        )
        assert actual == expected
    else:
        assert form.inputs.get("allocation") == [payload["allocation"]]
        assert form.inputs.get("reason") == [payload["reason"]]
    return response, {
        key: values if key in ("document", "amount") else values[0]
        for key, values in form.inputs.items()
    }


def allocate(client, receipt, *lines):
    _, data = signed(client, allocation_payload(receipt, *lines), receipt)
    assert client.post(endpoint(), data).status_code in SUCCESS
    return ledger()[1].objects.filter(receipt=receipt)
