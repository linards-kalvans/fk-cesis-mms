from decimal import Decimal

import pytest

from apps.billing import native_reconciliation as ledger
from apps.billing import native_statement_import as bank
from apps.billing import payer_memory, receipt_review, statement_details
from apps.billing.models import NativePaymentReceipt
from tests.billing.test_fidavista_statement_import import (
    SOURCE,
    ACCOUNT,
    statement,
    transaction,
)
from tests.billing.test_native_reconciliation import (
    configured as configured,
    scenario as scenario,
    staff as staff,
)

pytestmark = pytest.mark.django_db


def test_fidavista_split_payers_and_review(scenario, settings):
    records, docs, actor = scenario
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {SOURCE: "Synthetic"}
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {SOURCE: ACCOUNT}
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {SOURCE: "ab" * 32}
    settings.W2_PAYER_KEY = "synthetic-test-key"
    first_account = "GB82WEST12345698765432"
    second_account = "GB29NWBK60161331926819"

    def row(ref, account, purpose, amount="40.00"):
        return (
            transaction(ref, amount)
            .replace("TEST-W2-001", purpose)
            .replace(
                "</TrxSet>", f"<CPartySet><AccNo>{account}</AccNo></CPartySet></TrxSet>"
            )
        )

    raw = statement(
        row("1200000000000001", first_account, "Treniņu maksa", "80.00"),
        row("1200000000000002", first_account, "Treniņu maksa"),
        row("1200000000000003", second_account, "Treniņu maksa"),
        row("1200000000000004", first_account, "Ziedojums"),
        row("1200000000000005", first_account, "Treniņu maksa"),
        row("1200000000000006", first_account, "Treniņu maksa"),
    )
    preview = bank.preview_statement(actor=actor, source=SOURCE, raw=raw)
    bank.confirm_statement(actor=actor, token=preview.token, data=raw)
    receipts = list(NativePaymentReceipt.objects.order_by("pk"))
    assert len(receipts) == 6
    replay = bank.preview_statement(actor=actor, source=SOURCE, raw=raw)
    bank.confirm_statement(actor=actor, token=replay.token, data=raw)
    assert NativePaymentReceipt.objects.count() == 6

    def allocate(receipt, documents, amounts):
        ids = [str(d.pk) for d in documents]
        preview = ledger.preview_allocation(
            actor=actor, receipt_id=receipt.pk, documents=ids, amounts=amounts
        )
        return ledger.confirm_allocation(
            actor=actor,
            receipt_id=receipt.pk,
            documents=ids,
            amounts=amounts,
            token=preview.token,
            operation_id=preview.operation_id,
        )

    allocate(receipts[0], docs, ["30", "30"])
    statement_details.attach(actor, [receipts[0]])
    token = payer_memory.consent_token(actor, receipts[0])
    links = payer_memory.remember(
        actor, receipts[0].pk, [r.member_id for r in records], token=token
    )
    statement_details.attach(actor, [receipts[1], receipts[2]])
    assert payer_memory.supported_members(receipts[1]) == {
        r.member_id: 1 for r in records
    }
    assert not payer_memory.supported_members(receipts[2])
    allocate(receipts[1], [docs[0]], ["10"])
    payer_memory.remember(actor, receipts[1].pk, [records[0].member_id])
    assert payer_memory.supported_members(receipts[1]) == {
        records[0].member_id: 2,
        records[1].member_id: 1,
    }
    allocate(receipts[2], [docs[0]], ["10"])
    payer_memory.remember(actor, receipts[2].pk, [records[0].member_id])
    assert payer_memory.supported_members(receipts[2]) == {records[0].member_id: 1}
    payer_memory.revoke(actor, links[1].pk)
    with pytest.raises(payer_memory.Rejected):
        payer_memory.remember(
            actor, receipts[0].pk, [records[1].member_id], token=token
        )
    assert payer_memory.supported_members(receipts[1]) == {records[0].member_id: 2}
    index = receipt_review.refresh(actor)
    assert receipts[3].pk not in index.open_ids
    assert receipts[5].pk in index.consecutive
    assert ledger.receipt_remaining(receipts[0]) == Decimal("20.00")
    allocation = receipts[1].allocations.get()
    reversal = ledger.preview_reversal(
        actor=actor,
        receipt_id=receipts[1].pk,
        allocation_id=allocation.pk,
        reason="Synthetic correction",
    )
    ledger.confirm_reversal(
        actor=actor,
        receipt_id=receipts[1].pk,
        allocation_id=allocation.pk,
        reason="Synthetic correction",
        token=reversal.token,
        operation_id=reversal.operation_id,
    )
    assert payer_memory.supported_members(receipts[1]) == {records[0].member_id: 1}
    from apps.billing.models import NativeInvoiceCorrection

    NativeInvoiceCorrection.objects.create(
        document=docs[0],
        billing_record=records[0],
        kind="credit",
        amount=5,
        actor=actor,
        reason="Synthetic",
    )
    assert not payer_memory.supported_members(receipts[1])
    assert not payer_memory.supported_members(receipts[2])
