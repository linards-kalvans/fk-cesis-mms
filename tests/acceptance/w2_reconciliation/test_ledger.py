"""Financial invariants and integration at the real Hub write boundary."""

import hashlib
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.urls import reverse

from apps.billing.native_corrections import net_valid_allocations, outstanding
from tests.acceptance.w2_corrections.test_corrections import (
    correction_url,
    corrections,
    post_preview,
    preview,
    snapshot,
    verified_zero,
)
from tests.acceptance.w2_hub.test_hub_native import form, route
from tests.acceptance.w2_native.test_native_issuance import body

from .conftest import (
    AUDITS,
    PERMISSIONS,
    PERSONAL_ID,
    REASON,
    REFERENCE,
    REJECTED,
    SUCCESS,
    allocate,
    allocation_payload,
    audit_rows,
    endpoint,
    ledger,
    new_staff,
    post,
    receipt_payload,
    record,
    reversal_payload,
    service,
    signed,
    state,
)

pytest_plugins = ("tests.acceptance.w2_hub.test_hub_native",)
pytestmark = pytest.mark.django_db


def balances(receipt, documents):
    return service().receipt_remaining(receipt), *(
        outstanding(doc) for doc in documents
    )


def d4_data(d5, doc):
    from apps.registrations.models import RegistrationApplication

    _, client, owner, _ = d5
    app = RegistrationApplication.objects.get(
        approved_member_id=doc.billing_record.member_id
    )
    return app, doc.billing_record, client, owner, doc, bytes(doc.pdf_bytes)


def actor():
    return get_user_model().objects.get(username="w2staff")


def test_multiple_receipts_and_signed_replay(d5_two_documents):
    _, client, _, (one, two) = d5_two_documents
    original = [snapshot(doc) for doc in (one, two)]
    first = record(client, amount="120.00")
    second = record(client, amount="50.00", reference=REFERENCE + "-second")
    _, split = signed(
        client, allocation_payload(first, (one, "50"), (two, "50.00")), first
    )
    before = state()
    assert ledger()[1].objects.count() == 0
    assert client.post(endpoint(), split).status_code in SUCCESS
    committed = state()
    assert committed != before
    assert client.post(endpoint(), split).status_code in (*SUCCESS, 409)
    changed = {**split, "amount": ["40.00", "50.00"]}
    assert client.post(endpoint(), changed).status_code in REJECTED
    assert state() == committed
    assert balances(first, (one, two)) == tuple(map(Decimal, ("20", "50", "50")))
    allocate(client, second, (one, "50.00"))
    assert balances(second, (one, two)) == tuple(map(Decimal, ("0", "0", "50")))
    allocation = ledger()[1].objects.get(receipt=first, document=one)
    _, rev = signed(client, reversal_payload(first, allocation), first)
    assert client.post(endpoint(), rev).status_code in SUCCESS
    committed = state()
    assert client.post(endpoint(), rev).status_code in (*SUCCESS, 409)
    assert (
        client.post(endpoint(), {**rev, "reason": REASON + " altered"}).status_code
        in REJECTED
    )
    assert state() == committed
    reversal = ledger()[2].objects.get(allocation=allocation)
    assert (reversal.actor_id, reversal.reason) == (actor().pk, REASON)
    assert ledger()[1].objects.get(pk=allocation.pk).amount == Decimal("50.00")
    assert balances(first, (one, two)) == tuple(map(Decimal, ("70", "50", "50")))
    for doc in (one, two):
        doc.refresh_from_db()
    assert [snapshot(doc) for doc in (one, two)] == original


@pytest.mark.parametrize(
    "invalid",
    [
        "precision",
        "zero",
        "negative",
        "invoice_cap",
        "receipt_cap",
        "unknown",
        "duplicate",
    ],
)
def test_split_preview_rejects_all_lines_on_error(d5_two_documents, invalid):
    _, client, _, (one, two) = d5_two_documents
    receipt = record(client, amount="120.00")
    if invalid == "duplicate":
        # A combined duplicate amount exceeds the invoice cap regardless of how duplicates are handled.
        payload = allocation_payload(receipt, (one, "50"), (one, "60"))
    else:
        amount = {
            "precision": "1.001",
            "zero": "0",
            "negative": "-1",
            "invoice_cap": "100.01",
            "receipt_cap": "71.00",
            "unknown": "10",
        }[invalid]
        payload = allocation_payload(receipt, (one, "50"), (two, amount))
        if invalid == "unknown":
            payload["document"][1] = str(two.pk + 100000)
    before = state()
    assert post(client, payload, receipt=receipt).status_code in REJECTED
    assert state() == before
    assert balances(receipt, (one, two)) == tuple(map(Decimal, ("120", "100", "100")))


def mark_ineligible(doc, case):
    from apps.billing.models import BillingInvoice, NativeInvoiceDocument

    if case == "void":
        raise AssertionError("Void fixture must be written through D4")
    if case in ("series", "currency"):
        field, value = ("series", "LIVE") if case == "series" else ("currency", "USD")
        NativeInvoiceDocument.objects.filter(pk=doc.pk).update(**{field: value})
    elif case == "provider_installment":
        BillingInvoice.objects.create(
            billing_record=doc.billing_record,
            sequence=1,
            due_date=doc.due_date,
            covered_month=doc.issue_date.replace(day=1),
            amount=doc.amount,
            external_invoice_id="d5-synthetic-provider-mark",
            paid_to_date=Decimal("1"),
        )
    else:
        record = doc.billing_record
        record.payment_status = "paid"
        record.save(update_fields=["payment_status"])


@pytest.mark.parametrize(
    "case", ["series", "currency", "provider_installment", "provider_record", "void"]
)
def test_scope_rechecked_for_entire_split(d5_two_documents, case):
    _, client, _, (one, two) = d5_two_documents
    receipt = record(client)
    payload = allocation_payload(receipt, (one, "50"), (two, "50"))
    _, confirm = signed(client, payload, receipt)
    if case == "void":
        verified_zero(two, actor())
        data = d4_data(d5_two_documents, two)
        _, void = preview(data, "100", "void")
        assert client.post(correction_url(data), void).status_code in SUCCESS
    else:
        mark_ineligible(two, case)
    before = state()
    assert client.post(endpoint(), confirm).status_code in REJECTED
    assert post(client, payload, receipt=receipt).status_code in REJECTED
    assert state() == before
    assert balances(receipt, (one,)) == (Decimal("120"), Decimal("100"))


def test_stale_actor_operation_and_receipt_binding(d5_two_documents):
    _, client, _, (one, two) = d5_two_documents
    receipt = record(client)
    other_receipt = record(client, reference=REFERENCE + "-other")
    payload = allocation_payload(receipt, (one, "50"), (two, "50"))
    _, confirm = signed(client, payload, receipt)
    _, foreign = new_staff("d5-other-authorized", *PERMISSIONS)
    assert foreign.get(endpoint()).status_code == 200
    before = state()
    for change in (
        {"receipt": other_receipt.pk},
        {"document": [two.pk, one.pk + 100000]},
        {"operation_id": "different-operation"},
        {"preview_token": confirm["preview_token"] + "x"},
        {"amount": ["49.00", "50.00"]},
    ):
        assert client.post(endpoint(), {**confirm, **change}).status_code in REJECTED
    assert (
        foreign.post(
            endpoint(),
            {**confirm, "csrfmiddlewaretoken": foreign.cookies["csrftoken"].value},
        ).status_code
        in REJECTED
    )
    assert state() == before
    allocate(client, receipt, (two, "1.00"))
    after_concurrent_change = state()
    # Both original lines can still fit. A changed signed state must still fail.
    assert client.post(endpoint(), confirm).status_code in REJECTED
    assert state() == after_concurrent_change
    assert balances(receipt, (one, two)) == tuple(map(Decimal, ("119", "100", "99")))
    allocation = ledger()[1].objects.get(receipt=receipt)
    before = state()
    assert (
        post(
            client, reversal_payload(other_receipt, allocation), receipt=other_receipt
        ).status_code
        in REJECTED
    )
    assert (
        post(
            client, reversal_payload(receipt, allocation, ""), receipt=receipt
        ).status_code
        in REJECTED
    )
    assert state() == before


@pytest.mark.parametrize("kind", ["allocate", "reverse"])
def test_revoking_same_actors_permission_invalidates_confirmation(d5_one_document, kind):
    _, admin, _, (one,) = d5_one_document
    receipt = record(admin)
    allocation = allocate(admin, receipt, (one, "10.00")).get()
    permission = PERMISSIONS[1 if kind == "allocate" else 2]
    staff, client = new_staff("d5-revoked-staff", permission)
    payload = (
        allocation_payload(receipt, (one, "5.00"))
        if kind == "allocate"
        else reversal_payload(receipt, allocation)
    )
    _, confirmation = signed(client, payload, receipt)
    before = state()
    staff.user_permissions.clear()
    assert client.post(endpoint(), confirmation).status_code in REJECTED
    assert state() == before


@pytest.mark.parametrize("operation", ["record", "allocate", "reverse"])
def test_audit_failure_rolls_back_whole_write(d5_two_documents, operation):
    _, client, _, (one, two) = d5_two_documents
    receipt = record(client)
    allocation = allocate(client, receipt, (one, "5.00")).get()
    if operation == "record":
        confirm = receipt_payload(reference=REFERENCE + "-rollback")
    elif operation == "allocate":
        _, confirm = signed(
            client, allocation_payload(receipt, (one, "10"), (two, "10")), receipt
        )
    else:
        _, confirm = signed(client, reversal_payload(receipt, allocation), receipt)
    before = state()
    original_balances = balances(receipt, (one, two))
    real_audit = service().append_reconciliation_audit

    def append_then_fail(*args, **kwargs):
        real_audit(*args, **kwargs)
        assert state()[:-1] != before[:-1] and state()[-1] != before[-1], (
            "Fault injection must follow the durable write and audit insert"
        )
        raise RuntimeError("D5 injected precommit audit failure")

    with patch.object(
        service(), "append_reconciliation_audit", side_effect=append_then_fail
    ) as audit:
        with pytest.raises(RuntimeError, match="D5 injected precommit audit failure"):
            post(client, confirm, receipt=receipt)
    audit.assert_called_once()
    assert state() == before
    assert balances(receipt, (one, two)) == original_balances
    assert post(client, confirm, receipt=receipt).status_code in SUCCESS
    assert audit_rows().count() == len(before[-1]) + 1
    assert [model.objects.count() for model in ledger()] == {
        "record": [2, 1, 0],
        "allocate": [1, 3, 0],
        "reverse": [1, 1, 1],
    }[operation]


def test_redacted_audit_and_no_side_effects(d5_two_documents, caplog, monkeypatch):
    _, client, _, (one, two) = d5_two_documents
    from apps.core.models import AuditEvent

    def external(*args, **kwargs):
        pytest.fail("D5 reached an external side-effect boundary")

    import requests

    monkeypatch.setattr(requests.sessions.Session, "request", external)
    monkeypatch.setattr("socket.create_connection", external)
    before_mail = len(mail.outbox)
    with caplog.at_level("INFO"):
        receipt = record(client)
        allocation, _ = allocate(client, receipt, (one, "20"), (two, "15")).order_by(
            "document_id"
        )
        _, reverse_data = signed(client, reversal_payload(receipt, allocation), receipt)
        assert client.post(endpoint(), reverse_data).status_code in SUCCESS
        assert post(client, receipt_payload(amount="120.01")).status_code == 409
        changed = {**reverse_data, "reason": REASON + " altered"}
        assert client.post(endpoint(), changed).status_code in REJECTED
    assert len(mail.outbox) == before_mail
    reversal = ledger()[2].objects.get(allocation=allocation)
    for action, target, target_type in zip(
        AUDITS,
        (receipt, receipt, reversal),
        (
            "native_payment_receipt",
            "native_payment_receipt",
            "native_payment_allocation_reversal",
        ),
        strict=True,
    ):
        event = audit_rows().get(action=action)
        assert (event.actor_id, event.target_type, event.target_id) == (
            actor().pk,
            target_type,
            str(target.pk),
        )
    redacted = repr(list(AuditEvent.objects.values())) + caplog.text
    for private in (
        REFERENCE,
        REASON,
        one.member_name,
        one.guardian_name,
        PERSONAL_ID,
        "synthetic@example.invalid",
        "%PDF-",
    ):
        assert private not in redacted


@pytest.mark.django_db(transaction=True)
def test_d4_hook_evidence_and_parent_provider_compatibility(d5):
    _, client, owner, (one, two, delivered) = d5
    from apps.billing.models import BillingInvoice, BillingRecord

    # Establish parent visibility through the accepted D3 synthetic sink.
    delivery = route("delivery", d4_data(d5, delivered)[0], delivered)
    assert client.post(delivery, form(client.get(delivery))).status_code in SUCCESS
    parent_pdf = reverse("billing:native-parent-download", args=[delivered.pk])
    provider_before = (
        list(BillingRecord.objects.values()),
        list(BillingInvoice.objects.values()),
    )
    portal = reverse("registrations:parent-portal")
    parent_mark = "maksājuma statuss nav pārbaudīts"
    before_portal = owner.get(portal).content.decode().lower()
    assert parent_mark in before_portal and parent_pdf in before_portal
    original = snapshot(one)
    receipt = record(client)
    data = d4_data(d5, one)
    allocation = allocate(client, receipt, (one, "25")).get()
    assert net_valid_allocations(one) == Decimal("25")
    assert outstanding(one) == Decimal("75")
    verified_zero(one, actor())
    for kind, amount in (("credit", "10"), ("void", "100")):
        result = post_preview(
            client,
            correction_url(data),
            {"kind": kind, "amount": amount, "reason": "D4 test"},
        )
        assert result.status_code in REJECTED
    assert not corrections(one).exists()
    assert not corrections(two).exists()
    allocate(client, receipt, (delivered, "12"))
    assert outstanding(delivered) == Decimal("88")
    _, rev = signed(client, reversal_payload(receipt, allocation), receipt)
    assert client.post(endpoint(), rev).status_code in SUCCESS
    assert net_valid_allocations(one) == 0 and outstanding(one) == Decimal("100")
    two_allocation = allocate(client, receipt, (two, "10")).get(document=two)
    _, rev = signed(client, reversal_payload(receipt, two_allocation), receipt)
    assert client.post(endpoint(), rev).status_code in SUCCESS
    # This invoice never had a trusted verified-zero attestation.
    for kind in ("credit", "void"):
        assert (
            post_preview(
                client,
                correction_url(d4_data(d5, two)),
                {
                    "kind": kind,
                    "amount": "10",
                    "reason": "D4 independent verification required",
                },
            ).status_code
            in REJECTED
        )
    assert not corrections(two).exists()
    one.refresh_from_db()
    assert snapshot(one) == original
    pdf = body(client.get(route("download", d5[0], one)))
    assert bytes(one.pdf_bytes) == pdf and hashlib.sha256(pdf).hexdigest() == one.sha256
    parent_html = owner.get(portal).content.decode()
    assert (
        parent_mark in parent_html.lower()
        and parent_pdf in parent_html
        and REFERENCE not in parent_html
        and REASON not in parent_html
    )
    assert provider_before == (
        list(BillingRecord.objects.values()),
        list(BillingInvoice.objects.values()),
    )


def test_effective_credit_and_net_allocation_share_outstanding(d5_one_document):
    _, client, _, (doc,) = d5_one_document
    verified_zero(doc, actor())
    data = d4_data(d5_one_document, doc)
    _, credit = preview(data, "70")
    assert client.post(correction_url(data), credit).status_code in SUCCESS
    receipt = record(client, amount="100")
    assert (
        post(
            client, allocation_payload(receipt, (doc, "30.01")), receipt=receipt
        ).status_code
        in REJECTED
    )
    allocation = allocate(client, receipt, (doc, "30")).get()
    assert balances(receipt, (doc,)) == (Decimal("70"), Decimal("0"))
    assert net_valid_allocations(doc) == Decimal("30")
    _, reversal = signed(client, reversal_payload(receipt, allocation), receipt)
    assert client.post(endpoint(), reversal).status_code in SUCCESS
    assert balances(receipt, (doc,)) == (Decimal("100"), Decimal("30"))
    assert net_valid_allocations(doc) == 0
    assert corrections(doc).get().amount == Decimal("70")
