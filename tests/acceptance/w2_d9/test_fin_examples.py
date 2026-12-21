"""Frozen January batch and payment balance examples from the W2 F0 contract."""

from datetime import date
from decimal import Decimal
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.agreements.models import Agreement
from apps.billing import native_corrections, native_reconciliation as ledger
from apps.billing.models import (
    BillingInvoice,
    BillingRecord,
    MembershipPlan,
    NativeInvoiceDeliveryAttempt,
    NativeInvoiceDocument,
    NativePaymentAllocation,
    NativePaymentReceipt,
)
from apps.billing.services import compute_family_tier, materialize_installments
from apps.members.models import Member
from tests.acceptance.w2_batch.test_batch import fields
from tests.acceptance.w2_d9.scenario import _allocate
from tests.acceptance.w2_d9.test_cycle import rehearsal_settings as rehearsal_settings
from tests.acceptance.w2_native.test_native_issuance import frozen, issue
from tests.support import make_guardian

pytestmark = pytest.mark.django_db(transaction=True)


def _staff():
    actor = get_user_model().objects.create_superuser(username="w2-fin-staff")
    client = Client(enforce_csrf_checks=True)
    client.force_login(actor)
    return actor, client


def _family(amounts):
    guardian = make_guardian(
        full_name="FIN Ģimenes Paraugs", email="fin-family@example.invalid"
    )
    plan = MembershipPlan.objects.create(
        name="Synthetic FIN plan",
        season="2026/2027",
        annual_amount=Decimal("300"),
        installment_count=3,
        first_installment_month=1,
        payment_due_day=20,
        skip_months="",
    )
    records = []
    for index, total in enumerate(amounts, start=1):
        member = Member.objects.create(
            full_name=f"FIN Paraugs {index}", guardian=guardian
        )
        agreement = Agreement.objects.create(
            member=member,
            billing_plan=plan,
            first_billing_month="2027-01",
            state=Agreement.State.SIGNED,
            generated_at=timezone.now(),
            signed_at=timezone.now(),
        )
        records.append(
            BillingRecord.objects.create(
                member=member,
                agreement=agreement,
                plan=plan,
                season=plan.season,
                base_amount=plan.annual_amount,
                final_amount=total,
                discount_amount=plan.annual_amount - total,
                is_full_price=total == 300,
                sibling_discount_percent_applied=(plan.annual_amount - total) / 3,
                first_billing_month="2027-01",
                scheduled_installment_count=3,
                status=BillingRecord.Status.CONFIRMED,
            )
        )
    return guardian, plan, records


def test_fin01_january_batch(rehearsal_settings):
    with (
        frozen("2027-01-01T12:00:00"),
        patch(
            "requests.sessions.Session.request",
            side_effect=AssertionError("Unexpected provider HTTP request"),
        ) as provider,
    ):
        _, client = _staff()
        guardian, plan, records = _family([Decimal("300"), Decimal("150")])
        inactive = Member.objects.create(
            full_name="FIN Pārtraukts Paraugs",
            guardian=guardian,
            status=Member.Status.DISCONTINUED,
        )
        assert [
            compute_family_tier(r.member, plan, date(2027, 1, 20)) for r in records
        ] == [0, 1]

        for _ in range(2):
            for record, amount in zip(records, [100, 50], strict=True):
                obligations = materialize_installments(record)
                assert [(row.due_date, row.amount) for row in obligations] == [
                    (date(2027, month, 20), amount) for month in range(1, 4)
                ]
        assert BillingRecord.objects.count() == 2
        assert BillingInvoice.objects.count() == 6
        assert sum(BillingInvoice.objects.values_list("amount", flat=True)) == 450
        assert not inactive.billing_records.exists()

        chosen = [r.pk for r in records]
        for _ in range(2):
            response = client.get(
                reverse("admin_hub:native-batch-preview"),
                {"month": "2027-01", "records": chosen},
            )
            assert (
                response.status_code == 200
                and not NativeInvoiceDocument.objects.exists()
            )
            data = fields(response)
        data["records"] = chosen
        for _ in range(2):
            response = client.post(
                reverse("admin_hub:native-batch-confirm"), data, follow=True
            )
            assert response.status_code == 200
            assert list(
                NativeInvoiceDocument.objects.order_by("billing_record").values_list(
                    "billing_record_id",
                    "covered_month",
                    "amount",
                )
            ) == [(records[0].pk, "2027-01", 100), (records[1].pk, "2027-01", 50)]
        assert sorted(BillingInvoice.objects.values_list("due_date", flat=True)) == [
            date(2027, month, 20) for month in range(1, 4) for _ in range(2)
        ]
        # The frozen 20th belongs to scheduled obligations. Native TEST invoices
        # use the currently implemented 10th until legal due-date policy is approved.
        assert set(NativeInvoiceDocument.objects.values_list("due_date", flat=True)) == {
            date(2027, 1, 10)
        }
        assert not NativeInvoiceDeliveryAttempt.objects.exists()
        provider.assert_not_called()


def test_fin07_exact_payment_balances(rehearsal_settings):
    source = "fixture:fin07"
    rehearsal_settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    rehearsal_settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {
        source: "Synthetic FIN-07"
    }
    with frozen("2027-01-05T12:00:00"):
        actor, client = _staff()
        _, _, records = _family([Decimal("300"), Decimal("300"), Decimal("150")])
        for record in records:
            issue(client, record, "2027-01")
        a, b, c = [
            NativeInvoiceDocument.objects.get(
                billing_record=record, covered_month="2027-01"
            )
            for record in records
        ]
        assert [doc.amount for doc in (a, b, c)] == [100, 100, 50]

        def record(index, amount):
            return ledger.record_receipt(
                actor=actor,
                source=source,
                reference=f"fixture:fin07-{index}",
                amount=amount,
                currency="EUR",
                value_date="2027-01-05",
            )

        full = record(1, "100.00")
        _allocate(actor, full, [a], ["100.00"])
        partial = record(2, "40.00")
        _allocate(actor, partial, [b], ["40.00"])
        split = record(3, "90.00")
        _allocate(actor, split, [b, c], ["60.00", "30.00"])
        assert [native_corrections.outstanding(doc) for doc in (a, b, c)] == [0, 0, 20]
        excess = record(4, "25.00")
        selection = dict(
            actor=actor, receipt_id=excess.pk, documents=[str(c.pk)], amounts=["1.00"]
        )
        stale = ledger.preview_allocation(**selection)
        _allocate(actor, excess, [c], ["20.00"])

        before = list(NativePaymentAllocation.objects.order_by("pk").values())
        with pytest.raises(ledger.ReconciliationRejected, match="^stale_preview$"):
            ledger.confirm_allocation(
                **selection, token=stale.token, operation_id=stale.operation_id
            )
        with pytest.raises(
            ledger.ReconciliationRejected, match="^insufficient_outstanding$"
        ):
            ledger.preview_allocation(**selection)
        assert list(NativePaymentAllocation.objects.order_by("pk").values()) == before
        assert [native_corrections.outstanding(doc) for doc in (a, b, c)] == [0, 0, 0]
        assert [
            ledger.receipt_remaining(receipt)
            for receipt in (full, partial, split, excess)
        ] == [
            0,
            0,
            0,
            5,
        ]
        assert sum(NativePaymentReceipt.objects.values_list("amount", flat=True)) == 255
        assert (
            sum(NativePaymentAllocation.objects.values_list("amount", flat=True)) == 250
        )
