from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model

from apps.billing import native_reconciliation as ledger
from apps.billing import receipt_classification as service
from tests.billing.test_native_reconciliation import (
    SOURCE,
    configured as configured,
    scenario as scenario,
    staff as staff,
)

pytestmark = pytest.mark.django_db


def record(actor, key):
    return ledger.record_receipt(
        actor=actor,
        source=SOURCE,
        reference="fixture:" + key,
        amount="100.00",
        currency="EUR",
        value_date="2026-05-12",
    )


def test_atomic_bulk_undo_and_stale(configured, scenario):
    _, _, actor = scenario
    a, b = record(actor, "a"), record(actor, "b")
    selected = {a.pk: 0, b.pk: 0}
    reader = get_user_model().objects.create_user(username="reader", is_staff=True)
    with pytest.raises(service.Rejected):
        service.change(reader, selected, "other")
    with (
        patch.object(service, "audit_change", side_effect=RuntimeError),
        pytest.raises(RuntimeError),
    ):
        service.change(actor, selected, "other")
    assert not a.classifications.exists()
    service.change(actor, selected, "other")
    assert service.describe(a)["kind"] == "other"
    with pytest.raises(service.Rejected):
        service.change(actor, {a.pk: service.describe(a)["version"], b.pk: 0}, "undo")
    assert service.describe(a)["kind"] == "other"
    service.change(actor, {a.pk: service.describe(a)["version"]}, "undo")
    assert service.describe(a)["kind"] == "unknown"
    assert ledger.receipt_remaining(a) == a.amount


def test_allocation_and_classification_exclude_each_other(configured, scenario):
    _, docs, actor = scenario
    receipt = record(actor, "classify")
    fields = dict(
        actor=actor,
        receipt_id=str(receipt.pk),
        documents=[str(docs[0].pk)],
        amounts=["10.00"],
    )
    plan = ledger.preview_allocation(**fields)
    service.change(actor, {receipt.pk: 0}, "other")
    with pytest.raises(ledger.ReconciliationRejected):
        ledger.confirm_allocation(
            token=plan.token, operation_id=plan.operation_id, **fields
        )
    with pytest.raises(ledger.ReconciliationRejected):
        ledger.preview_allocation(**fields)
    service.change(actor, {receipt.pk: service.describe(receipt)["version"]}, "undo")
    version = service.describe(receipt)["version"]
    plan = ledger.preview_allocation(**fields)
    ledger.confirm_allocation(
        token=plan.token, operation_id=plan.operation_id, **fields
    )
    with pytest.raises(service.Rejected):
        service.change(actor, {receipt.pk: version}, "other")
    assert service.describe(receipt)["kind"] == "invoice"


@pytest.mark.django_db(transaction=True)
def test_classification_racing_allocation_has_one_winner(configured, scenario):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from django.db import connection, connections

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL locking")
    _, docs, actor = scenario
    receipt = record(actor, "race")
    fields = dict(
        actor=actor,
        receipt_id=str(receipt.pk),
        documents=[str(docs[0].pk)],
        amounts=["10.00"],
    )
    plan = ledger.preview_allocation(**fields)
    barrier = Barrier(2, timeout=10)

    def write(action):
        try:
            barrier.wait()
            if action == "allocate":
                ledger.confirm_allocation(
                    token=plan.token, operation_id=plan.operation_id, **fields
                )
            else:
                service.change(actor, {receipt.pk: 0}, "other")
            return True
        except ledger.ReconciliationRejected, service.Rejected:
            return False
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(write, ["allocate", "other"])) == [False, True]
    assert receipt.allocations.count() + receipt.classifications.count() == 1


def test_other_income_preserves_register_and_csv(configured, scenario, settings):
    from datetime import date
    from django.utils import timezone
    from apps.billing import native_financial_register as register

    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = True
    settings.NATIVE_INVOICE_TEST_REGISTER_QUARANTINE = []
    _, _, actor = scenario
    receipt = record(actor, "unchanged")
    bounds = register.Bounds(date(2026, 5, 1), date(2026, 5, 31), timezone.now())
    before = register.csv_bytes(register.build_snapshot(bounds))
    assert b"receipt" in before and b"100.00" in before
    # The CSV includes the as-of timestamp on every balance row.
    with patch("django.utils.timezone.now", return_value=bounds.as_of):
        service.change(actor, {receipt.pk: 0}, "other")
    assert receipt.classifications.get().created_at == bounds.as_of
    assert register.csv_bytes(register.build_snapshot(bounds)) == before
