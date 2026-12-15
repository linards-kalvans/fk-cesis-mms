"""Real confirmation requests must recheck the full receipt scope under lock."""

from concurrent.futures import ThreadPoolExecutor
from queue import Queue
from threading import Event
from time import monotonic, sleep

import pytest
from django.db import DatabaseError, connection, connections, transaction
from django.test import Client

from .conftest import (
    PERMISSIONS,
    SUCCESS,
    allocate,
    allocation_payload,
    ledger,
    new_staff,
    record,
    reversal_payload,
    signed,
    state,
)
from .test_post_scope import submit

pytest_plugins = ("tests.acceptance.w2_hub.test_hub_native",)
pytestmark = pytest.mark.django_db(transaction=True)


def backend_pid():
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_backend_pid()")
        return cursor.fetchone()[0]


def configure_worker():
    with connection.cursor() as cursor:
        cursor.execute("SET lock_timeout = '20s'")
        cursor.execute("SET statement_timeout = '25s'")


def is_blocked_by(waiter, holder):
    with connection.cursor() as cursor:
        cursor.execute("SELECT %s = ANY(pg_blocking_pids(%s))", [holder, waiter])
        return cursor.fetchone()[0]


def wait_for_block_or_finish(future, waiter, holder):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        if is_blocked_by(waiter, holder):
            return True
        if future.done():
            future.result()
            return False
        sleep(0.02)
    pytest.fail(f"PostgreSQL backend {waiter} neither waited on {holder} nor finished")


def start_confirmation(pool, client, confirmation):
    seen_pid = Queue(maxsize=1)
    cookies = {key: morsel.value for key, morsel in client.cookies.items()}

    def run():
        try:
            configure_worker()
            seen_pid.put(backend_pid())
            other = Client(enforce_csrf_checks=True)
            for key, value in cookies.items():
                other.cookies[key] = value
            return submit(other, confirmation)
        finally:
            connections.close_all()

    future = pool.submit(run)
    return future, seen_pid.get(timeout=10)


def lock(row, *, nowait=False):
    return type(row).objects.select_for_update(nowait=nowait).get(pk=row.pk)


def add_allocation(admin, receipt, document):
    return allocate(admin, receipt, (document, "10.00")).get(document=document)


def seed_reversed_history(admin, receipt, document):
    allocation = add_allocation(admin, receipt, document)
    preview = reversal_payload(receipt, allocation, "D5 synthetic earlier reversal")
    _, confirmation = signed(admin, preview, receipt)
    assert submit(admin, confirmation).status_code in SUCCESS
    return ledger()[2].objects.get(allocation=allocation)


def sign_confirmation(admin, receipt, document, operation):
    permission = PERMISSIONS[1] if operation == "allocate" else PERMISSIONS[2]
    _, writer = new_staff("d5-locked-scope-writer", permission)
    if operation == "allocate":
        preview = allocation_payload(receipt, (document, "15.00"))
    else:
        target = add_allocation(admin, receipt, document)
        preview = reversal_payload(receipt, target, "D5 synthetic selected reversal")
    _, confirmation = signed(writer, preview, receipt)
    return writer, confirmation


def test_database_environment():
    assert connection.vendor == "postgresql", "Use disposable PostgreSQL 18"
    assert connection.pg_version // 10000 == 18


@pytest.mark.parametrize("operation", ["allocate", "reverse"])
@pytest.mark.parametrize("change", ["different-series", "ambiguous-provider"])
def test_locked_confirmation_rechecks_unrelated_active_invoice(d5, operation, change):
    _, admin, _, (selected, sibling, history_doc) = d5
    receipt = record(admin)
    sibling_allocation = add_allocation(admin, receipt, sibling)
    historical_reversal = seed_reversed_history(admin, receipt, history_doc)
    writer, confirmation = sign_confirmation(admin, receipt, selected, operation)
    before = state()

    # The first parent lock stalls the confirmation after the HTTP scope check.
    # This connection commits the eligibility change while the request waits.
    assert selected.billing_record_id < sibling.billing_record_id
    holder = backend_pid()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with transaction.atomic():
            lock(selected.billing_record)
            future, waiter = start_confirmation(pool, writer, confirmation)
            assert waiter != holder
            assert wait_for_block_or_finish(future, waiter, holder), (
                "Confirmation must reach its parent lock after passing HTTP scope"
            )
            sibling_record = lock(sibling.billing_record)
            if change == "different-series":
                sibling = lock(sibling)
                sibling.series = "TEST-OTHER-LOCKED-SCOPE"
                sibling.save(update_fields=["series"])
            else:
                sibling_record.payment_error_code = (
                    "d5_synthetic_provider_status_unavailable"
                )
                sibling_record.save(update_fields=["payment_error_code"])
            assert state() == before, (
                "The concurrent change must preserve allocation identity and amount"
            )
        response = future.result(timeout=25)

    after = state()
    assert (
        response.status_code,
        response.content[:200],
        tuple(len(rows) for rows in after),
    ) == (404, b"not_found", tuple(len(rows) for rows in before))
    assert after == before, (
        "Confirmation must preserve existing ledger and audit evidence"
    )
    assert (
        ledger()[1]
        .objects.filter(pk=sibling_allocation.pk, amount=sibling_allocation.amount)
        .exists()
    )
    assert ledger()[2].objects.filter(pk=historical_reversal.pk).exists()


def insert_and_guard_earlier_parent(earlier, receipt, actor_id, ready, release):
    """Commit a competing fixture row, then guard its earlier record for the lock probe."""
    try:
        configure_worker()
        holder = backend_pid()
        receipt_model, allocation_model, _ = ledger()
        with transaction.atomic():
            lock(earlier.billing_record)
            lock(earlier)
            receipt_model.objects.select_for_update().get(pk=receipt.pk)
            inserted = allocation_model.objects.create(
                receipt=receipt,
                document=earlier,
                amount="10.00",
                actor_id=actor_id,
            )
        with transaction.atomic():
            lock(earlier.billing_record)
            ready.put((holder, inserted.pk))
            assert release.wait(timeout=20), "Test did not release earlier parent guard"
    finally:
        connections.close_all()


@pytest.mark.parametrize("operation", ["allocate", "reverse"])
def test_active_set_growth_cannot_lock_new_earlier_parent_out_of_order(d5, operation):
    _, admin, _, (earlier, history_doc, selected) = d5
    receipt = record(admin)
    seed_reversed_history(admin, receipt, history_doc)
    writer, confirmation = sign_confirmation(admin, receipt, selected, operation)

    selected_record = selected.billing_record
    assert earlier.billing_record_id < selected_record.pk
    coordinator = backend_pid()
    ready = Queue(maxsize=1)
    release = Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            with transaction.atomic():
                lock(selected_record)
                future, waiter = start_confirmation(pool, writer, confirmation)
                assert wait_for_block_or_finish(future, waiter, coordinator)
                contender = pool.submit(
                    insert_and_guard_earlier_parent,
                    earlier,
                    receipt,
                    receipt.actor_id,
                    ready,
                    release,
                )
                guard, inserted_id = ready.get(timeout=12)
                assert len({coordinator, waiter, guard}) == 3
                before = state()

            if wait_for_block_or_finish(future, waiter, guard):
                # Restarting can wait at the earlier parent. It must first
                # release all later locks from the original lock set.
                try:
                    with transaction.atomic():
                        lock(selected_record, nowait=True)
                        lock(selected, nowait=True)
                        lock(receipt, nowait=True)
                except DatabaseError as exc:
                    pytest.fail(
                        f"Confirmation waited for an earlier parent while holding a later lock: {exc}"
                    )
        finally:
            release.set()
        contender.result(timeout=25)
        response = future.result(timeout=25)

    assert response.status_code == 409, (response.status_code, response.content[:200])
    assert state() == before, (
        "A stale confirmation must preserve the competing allocation and all prior evidence"
    )
    assert (
        ledger()[1]
        .objects.filter(pk=inserted_id, receipt=receipt, document=earlier)
        .exists()
    )
