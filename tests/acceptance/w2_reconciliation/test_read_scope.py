"""D5 read authorization and scope for receipt and invoice evidence."""

import re
from unittest.mock import patch

import pytest
from django.urls import reverse

from apps.billing import native_corrections
from apps.billing.models import NativeInvoiceDocument

from .conftest import (
    PERMISSIONS,
    REASON,
    REFERENCE,
    SECOND_SOURCE,
    SOURCE,
    SUCCESS,
    allocate,
    endpoint,
    new_staff,
    record,
    reversal_payload,
    signed,
)
from .test_ledger import mark_ineligible

pytest_plugins = ("tests.acceptance.w2_hub.test_hub_native",)
pytestmark = pytest.mark.django_db

READ_PERMISSION = "view_nativepaymentreceipt"
DENIED_READ = (302, 403, 404)


def receipt_with_history(
    client, doc, *, source=SOURCE, reference=REFERENCE, reason=REASON
):
    receipt = record(client, source=source, reference=reference)
    allocation = allocate(client, receipt, (doc, "10.00")).get()
    _, confirmation = signed(
        client, reversal_payload(receipt, allocation, reason), receipt
    )
    assert client.post(endpoint(), confirmation).status_code in SUCCESS
    return receipt


def read_pages(client, receipt):
    return {
        "list": client.get(endpoint()),
        "detail": client.get(endpoint(), {"receipt": receipt.pk}),
    }


def hub_link_is_visible(client, *, denied=False):
    queue = client.get(reverse("admin_hub:queue"))
    assert queue.status_code in ((200, *DENIED_READ) if denied else (200,))
    return f'href="{endpoint()}"' in queue.content.decode()


def exposed(pages, *sentinels):
    return {
        (page, sentinel)
        for page, response in pages.items()
        for sentinel in sentinels
        if sentinel in response.content.decode()
    }


def test_d5_read_only_and_each_writer_can_read(d5_scope_documents):
    _, admin, _, (doc,) = d5_scope_documents(1)
    receipt = receipt_with_history(admin, doc)
    for codename in (READ_PERMISSION, *PERMISSIONS):
        _, client = new_staff(f"d5-read-{codename}", codename)
        pages = read_pages(client, receipt)
        assert [response.status_code for response in pages.values()] == [200, 200]
        assert exposed(pages, REFERENCE, REASON, doc.number_display) >= {
            ("list", REFERENCE),
            ("detail", REFERENCE),
            ("detail", REASON),
            ("detail", doc.number_display),
        }
        assert hub_link_is_visible(client)
        if codename == READ_PERMISSION:
            for response in pages.values():
                assert not re.search(
                    r"<form\b[^>]*\bdata-d5-form=", response.content.decode()
                )


@pytest.mark.parametrize("role", ["unrelated", "invoice-staff", "inactive", "nonstaff"])
def test_d5_read_refuses_unrelated_or_ineligible_users(d5_scope_documents, role):
    _, admin, _, (allowed, outside) = d5_scope_documents(2)
    receipt = receipt_with_history(admin, allowed)
    NativeInvoiceDocument.objects.filter(pk=outside.pk).update(
        series="LIVE-READ-SENTINEL"
    )
    outside.refresh_from_db()

    permissions = {
        "unrelated": (),
        "invoice-staff": ("view_nativeinvoicedocument", "issue_native_invoice"),
        "inactive": (READ_PERMISSION,),
        "nonstaff": (READ_PERMISSION, *PERMISSIONS),
    }[role]
    staff, client = new_staff(
        f"d5-denied-{role}", *permissions, is_staff=role != "nonstaff"
    )
    if role == "inactive":
        staff.is_active = False
        staff.save(update_fields=["is_active"])

    pages = read_pages(client, receipt)
    leaks = exposed(
        pages,
        REFERENCE,
        REASON,
        outside.number_display,
        f'data-d5-receipt="{receipt.pk}"',
        f'data-d5-invoice="{outside.pk}"',
    )
    unauthorized_pages = {
        page: response.status_code
        for page, response in pages.items()
        if response.status_code not in DENIED_READ
    }
    assert (unauthorized_pages, leaks, hub_link_is_visible(client, denied=True)) == (
        {},
        set(),
        False,
    )


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        ("NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED", False),
        ("NATIVE_INVOICE_SERIES", ""),
        ("NATIVE_INVOICE_SERIES", "LIVE"),
        ("NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES", {}),
        ("NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES", "fixture:not-a-source-map"),
    ],
    ids=["gate-off", "no-series", "live-series", "no-sources", "invalid-sources"],
)
def test_d5_read_closed_boundary_hides_data_before_balances(
    d5_scope_documents, settings, setting, value
):
    _, admin, _, (doc, outside) = d5_scope_documents(2)
    receipt = receipt_with_history(admin, doc)
    NativeInvoiceDocument.objects.filter(pk=outside.pk).update(
        series="LIVE-GATE-SENTINEL"
    )
    outside.refresh_from_db()
    _, reader = new_staff("d5-closed-gate-reader", READ_PERMISSION)
    setattr(settings, setting, value)

    with patch.object(
        native_corrections, "outstanding", wraps=native_corrections.outstanding
    ) as balance:
        pages = read_pages(reader, receipt)
    assert all(response.status_code in (200, 403, 404) for response in pages.values())
    leaks = exposed(
        pages,
        REFERENCE,
        REASON,
        doc.number_display,
        outside.number_display,
        "data-d5-receipt=",
        "data-d5-history=",
        "data-d5-invoice=",
    )
    assert (leaks, balance.call_count, hub_link_is_visible(reader)) == (set(), 0, False)


def test_d5_read_filters_unconfigured_receipt_sources(d5_scope_documents, settings):
    _, admin, _, (doc,) = d5_scope_documents(1)
    removed_reference = REFERENCE + "-removed-source"
    removed_reason = "D5 private history of a receipt from a removed source"
    removed = receipt_with_history(
        admin,
        doc,
        source=SECOND_SOURCE,
        reference=removed_reference,
        reason=removed_reason,
    )
    allowed = receipt_with_history(admin, doc)
    _, reader = new_staff("d5-source-reader", READ_PERMISSION)
    original = reader.get(endpoint(), {"receipt": removed.pk})
    assert original.status_code == 200 and removed_reason in original.content.decode()
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {SOURCE: "Synthetic account"}

    pages = read_pages(reader, removed)
    assert pages["list"].status_code == 200
    assert REFERENCE in pages["list"].content.decode()
    allowed_detail = reader.get(endpoint(), {"receipt": allowed.pk})
    assert (
        allowed_detail.status_code == 200 and REASON in allowed_detail.content.decode()
    )
    leaks = exposed(
        {**pages, "allowed detail": allowed_detail},
        removed_reference,
        removed_reason,
        SECOND_SOURCE,
        f'data-d5-receipt="{removed.pk}"',
    )
    assert (pages["detail"].status_code in (403, 404), leaks) == (True, set())


@pytest.mark.parametrize(
    "case",
    ["non-test", "different-series", "provider_installment", "ambiguous-provider"],
)
def test_d5_read_filters_invoice_scope_before_balances(d5_scope_documents, case):
    _, admin, _, (allowed, excluded) = d5_scope_documents(2)
    # Retain actual history for the invoice that later falls out of the TEST boundary.
    receipt = receipt_with_history(admin, excluded)
    if case in ("non-test", "different-series"):
        series = "LIVE-INVOICE-SENTINEL" if case == "non-test" else "TEST-OTHER-SERIES"
        NativeInvoiceDocument.objects.filter(pk=excluded.pk).update(series=series)
    elif case == "provider_installment":
        mark_ineligible(excluded, case)
    else:
        billing_record = excluded.billing_record
        billing_record.payment_error_code = "d5_synthetic_provider_status_unavailable"
        billing_record.save(update_fields=["payment_error_code"])
    excluded.refresh_from_db()

    _, reader = new_staff("d5-invoice-scope-reader", READ_PERMISSION)
    with patch.object(
        native_corrections, "outstanding", wraps=native_corrections.outstanding
    ) as balance:
        pages = read_pages(reader, receipt)
    assert [response.status_code for response in pages.values()] == [200, 200]
    assert exposed(pages, allowed.number_display) >= {
        ("detail", allowed.number_display)
    }
    leaks = exposed(
        pages,
        excluded.number_display,
        f'data-d5-invoice="{excluded.pk}"',
        f'data-d5-document="{excluded.pk}"',
    )
    calculated = {
        (call.args[0] if call.args else call.kwargs["document"]).pk
        for call in balance.call_args_list
    }
    assert (leaks, excluded.pk in calculated) == (set(), False)
