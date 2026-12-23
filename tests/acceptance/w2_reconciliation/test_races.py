"""Competing, unmocked D4 and D5 HTTP writes on separate PostgreSQL sessions."""

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from time import monotonic, sleep

import pytest
from django.db import connection, connections, transaction
from django.test import Client

from apps.billing.models import BillingRecord
from apps.billing.native_corrections import net_valid_allocations, outstanding
from tests.acceptance.w2_corrections.test_corrections import (
    correction_url,
    corrections,
    preview,
    verified_zero,
)

from .conftest import (
    AUDITS,
    REFERENCE,
    REJECTED,
    SUCCESS,
    allocate,
    allocation_payload,
    audit_rows,
    endpoint,
    ledger,
    record,
    reversal_payload,
    signed,
)
from .test_ledger import actor, balances, d4_data

pytest_plugins = ("tests.acceptance.w2_hub.test_hub_native",)
pytestmark = pytest.mark.django_db(transaction=True)


def race(client, blocker, requests, *, unlocked=()):
    """Hold the shared parent until both real confirmations reach PostgreSQL locks."""
    assert connection.vendor == "postgresql" and connection.pg_version // 10000 == 18
    cookies = {key: morsel.value for key, morsel in client.cookies.items()}
    ready = Barrier(3, timeout=15)
    pids = [None, None]

    def worker(index, url, data):
        db = connections["default"]
        try:
            with db.cursor() as cursor:
                cursor.execute("SET lock_timeout = '20s'")
                cursor.execute("SET statement_timeout = '25s'")
                cursor.execute("SELECT pg_backend_pid()")
                pids[index] = cursor.fetchone()[0]
            other = Client(enforce_csrf_checks=True)
            for key, value in cookies.items():
                other.cookies[key] = value
            ready.wait()
            return other.post(url, data).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        with transaction.atomic():
            type(blocker).objects.select_for_update().get(pk=blocker.pk)
            futures = [
                pool.submit(worker, index, url, data)
                for index, (url, data) in enumerate(requests)
            ]
            ready.wait()
            assert len(set(pids)) == 2
            deadline = monotonic() + 10
            while monotonic() < deadline:
                with connection.cursor() as cursor:
                    cursor.execute("SELECT pg_stat_clear_snapshot()")
                    cursor.execute(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE pid IN (%s, %s) AND wait_event_type = 'Lock'",
                        pids,
                    )
                    if cursor.fetchone()[0] == 2:
                        break
                assert not any(future.done() for future in futures), (
                    "A writer bypassed the held parent lock"
                )
                sleep(0.02)
            else:
                pytest.fail("Both confirmations must contend on PostgreSQL locks")
            if unlocked:
                # The higher record and documents must still be free while both
                # writers wait at the first (lowest) billing record.
                with transaction.atomic():
                    for row in unlocked:
                        type(row).objects.select_for_update(nowait=True).get(pk=row.pk)
                    transaction.set_rollback(True)
        return [future.result(timeout=30) for future in futures]


def distinct_winner(statuses):
    assert sum(code in SUCCESS for code in statuses) == 1, statuses
    assert sum(code in REJECTED for code in statuses) == 1, statuses
    return next(index for index, code in enumerate(statuses) if code in SUCCESS)


def test_two_allocations_contend_for_receipt(d5_two_documents):
    _, client, _, (one, two) = d5_two_documents
    receipt = record(client, amount="100")
    confirms = [
        signed(client, allocation_payload(receipt, (doc, "70")), receipt)[1]
        for doc in (one, two)
    ]
    winner = distinct_winner(
        race(client, receipt, [(endpoint(), data) for data in confirms])
    )
    allocation = ledger()[1].objects.get(receipt=receipt)
    assert allocation.document_id == (one, two)[winner].pk
    assert allocation.amount == Decimal("70")
    expected = (
        (Decimal("30"), Decimal("100"))
        if winner == 0
        else (Decimal("100"), Decimal("30"))
    )
    assert balances(receipt, (one, two)) == (Decimal("30"), *expected)
    assert audit_rows().filter(action=AUDITS[1]).count() == 1


@pytest.mark.parametrize("kind", ["credit", "void"])
def test_d4_and_d5_share_first_writer_locks(d5_one_document, kind):
    _, client, _, (doc,) = d5_one_document
    verified_zero(doc, actor())
    receipt = record(client, amount="100")
    data = d4_data(d5_one_document, doc)
    correction_amount = "70" if kind == "credit" else "100"
    _, correct = preview(data, correction_amount, kind)
    _, allocation = signed(client, allocation_payload(receipt, (doc, "60")), receipt)
    winner = distinct_winner(
        race(
            client,
            doc.billing_record,
            [(correction_url(data), correct), (endpoint(), allocation)],
        )
    )
    if winner == 0:
        event = corrections(doc).get()
        assert event.kind == kind
        assert not ledger()[1].objects.exists()
        assert balances(receipt, (doc,)) == (
            Decimal("100"),
            Decimal("30" if kind == "credit" else "0"),
        )
        assert net_valid_allocations(doc) == 0
    else:
        assert not corrections(doc).exists()
        assert ledger()[1].objects.get(receipt=receipt, document=doc).amount == Decimal(
            "60"
        )
        assert balances(receipt, (doc,)) == (Decimal("40"), Decimal("40"))
        assert net_valid_allocations(doc) == Decimal("60")
    assert audit_rows().filter(action=AUDITS[1]).count() == winner


def test_overlapping_splits_in_opposite_order(d5_two_documents):
    _, client, _, (one, two) = d5_two_documents
    receipts = [record(client, reference=REFERENCE + str(index)) for index in range(2)]
    confirms = []
    for receipt, documents in zip(receipts, ((one, two), (two, one)), strict=True):
        payload = allocation_payload(receipt, *((doc, "60") for doc in documents))
        _, confirmation = signed(client, payload, receipt)
        # Send opposite line orders even when the preview renders them sorted.
        confirms.append(
            {
                **confirmation,
                "document": payload["document"],
                "amount": payload["amount"],
            }
        )
    first, second = sorted(
        BillingRecord.objects.filter(
            pk__in=[one.billing_record_id, two.billing_record_id]
        ),
        key=lambda r: r.pk,
    )
    winner = distinct_winner(
        race(
            client,
            first,
            [(endpoint(), data) for data in confirms],
            unlocked=(second, one, two, *receipts),
        )
    )
    assert set(
        ledger()[1].objects.values_list("receipt_id", "document_id", "amount")
    ) == {(receipts[winner].pk, doc.pk, Decimal("60")) for doc in (one, two)}
    assert [outstanding(doc) for doc in (one, two)] == [Decimal("40")] * 2
    assert balances(receipts[winner], ()) == (Decimal("0"),)
    assert balances(receipts[1 - winner], ()) == (Decimal("120"),)
    assert audit_rows().filter(action=AUDITS[1]).count() == 1


def test_two_reversals_append_once(d5_one_document):
    _, client, _, (doc,) = d5_one_document
    receipt = record(client)
    allocation = allocate(client, receipt, (doc, "50")).get()
    reasons = ("synthetic reversal A", "synthetic reversal B")
    confirms = [
        signed(client, reversal_payload(receipt, allocation, reason), receipt)[1]
        for reason in reasons
    ]
    assert confirms[0]["operation_id"] != confirms[1]["operation_id"]
    winner = distinct_winner(
        race(client, doc.billing_record, [(endpoint(), data) for data in confirms])
    )
    reversal = ledger()[2].objects.get(allocation=allocation)
    assert reversal.actor_id == actor().pk and reversal.reason == reasons[winner]
    assert balances(receipt, (doc,)) == (Decimal("120"), Decimal("100"))
    assert (
        ledger()[1].objects.count()
        == audit_rows().filter(action=AUDITS[2]).count()
        == 1
    )
