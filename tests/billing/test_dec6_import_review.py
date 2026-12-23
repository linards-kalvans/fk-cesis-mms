"""Synthetic review of possible manual and statement overlaps."""

import pytest

from apps.billing import native_reconciliation, native_statement_import
from apps.billing.models import NativePaymentReceipt
from tests.billing.test_native_statement_import import (
    configured as configured,
    staff as staff,
)
from tests.billing.test_fidavista_statement_import import (
    SOURCE,
    context as context,
    preview,
    statement,
    transaction,
)

pytestmark = pytest.mark.django_db


def test_manual_overlap_requires_review_and_detects_changes(context, settings):
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES[SOURCE + "-manual"] = "Manual"
    initial = preview(context, statement(transaction()))
    native_reconciliation.record_receipt(
        actor=context,
        source=SOURCE + "-manual",
        reference="fixture:manual-1",
        amount="20.00",
        currency="EUR",
        value_date="2026-05-08",
    )
    with pytest.raises(
        native_statement_import.StatementRejected, match="stale_preview"
    ):
        native_statement_import.confirm_statement(
            actor=context,
            token=initial.token,
            reviewed=True,
            data=statement(transaction()),
        )
    fresh = preview(context, statement(transaction()))
    assert fresh.receipts[0].manual_overlap_count == 1
    with pytest.raises(
        native_statement_import.StatementRejected, match="review_required"
    ):
        native_statement_import.confirm_statement(
            actor=context, token=fresh.token, data=statement(transaction())
        )
    assert NativePaymentReceipt.objects.count() == 1
    native_statement_import.confirm_statement(
        actor=context, token=fresh.token, reviewed=True, data=statement(transaction())
    )
    assert NativePaymentReceipt.objects.count() == 2


def test_overpayment_and_changed_balance(configured, staff):
    from decimal import Decimal

    from apps.billing.models import NativePaymentAllocation
    from tests.billing.test_native_statement_import import (
        SOURCE as CAMT_SOURCE,
        entry,
        make_document,
        statement as camt_statement,
    )

    document = make_document(number=1, amount="100.00")
    raw = camt_statement(
        entry("fixture:overpayment", amount="120.00", reference=document.number_display)
    )
    first = native_statement_import.preview_statement(
        actor=staff, source=CAMT_SOURCE, raw=raw
    )
    assert first.receipts[0].overpayment
    with pytest.raises(
        native_statement_import.StatementRejected, match="review_required"
    ):
        native_statement_import.confirm_statement(
            actor=staff, token=first.token, data=raw
        )
    receipt = NativePaymentReceipt.objects.create(
        source=CAMT_SOURCE,
        reference="fixture:other",
        amount=Decimal("20.00"),
        currency="EUR",
        value_date="2026-05-08",
        actor=staff,
    )
    NativePaymentAllocation.objects.create(
        receipt=receipt, document=document, amount=Decimal("20.00"), actor=staff
    )
    with pytest.raises(
        native_statement_import.StatementRejected, match="stale_preview"
    ):
        native_statement_import.confirm_statement(
            actor=staff, token=first.token, reviewed=True, data=raw
        )
    fresh = native_statement_import.preview_statement(
        actor=staff, source=CAMT_SOURCE, raw=raw
    )
    assert fresh.receipts[0].overpayment
    native_statement_import.confirm_statement(
        actor=staff, token=fresh.token, reviewed=True, data=raw
    )
    assert NativePaymentAllocation.objects.count() == 1
