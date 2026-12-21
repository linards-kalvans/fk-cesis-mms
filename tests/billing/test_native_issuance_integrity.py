"""Regression coverage for eligibility before native issuance."""

from datetime import date
from decimal import Decimal

import pytest

from apps.billing import native_issuance
from apps.billing.models import BillingInvoice, NativeInvoiceDocument, NativeInvoiceSequence
from apps.core.models import AuditEvent
from apps.members.models import Member
from tests.billing.test_native_issuance import frozen, issue, native_settings, scenario, staff_client, state_hash  # noqa: F401, F811


@pytest.mark.parametrize(
    ("month", "amount", "discontinue", "reason"),
    [
        ("2026-05", "50", True, "member_not_active"),
        ("2026-07", "50", False, "excluded_calendar_month"),
        ("2026-05", "-0.01", False, "invalid_installment_amount"),
    ],
)
@pytest.mark.django_db
def test_writer_rejects_ineligible_obligations(
    scenario, month, amount, discontinue, reason, monkeypatch,  # noqa: F811
):
    BillingInvoice.objects.create(
        billing_record=scenario,
        sequence=1,
        covered_month=date.fromisoformat(month + "-01"),
        due_date=date.fromisoformat(month + "-20"),
        amount=Decimal("50"),
    )
    monkeypatch.setattr(native_issuance, "render_pdf", lambda invoice: b"%PDF-1.4 synthetic")
    with frozen(month + "-02"):
        try:
            digest = state_hash(scenario, month)
        except native_issuance.IneligibleInstallment:
            digest = "0" * 64
        if discontinue:
            Member.objects.filter(pk=scenario.member_id).update(
                status=Member.Status.DISCONTINUED,
                discontinued_effective_date=date.fromisoformat(month + "-02"),
            )
        elif Decimal(amount) < 0:
            scenario.invoices.update(amount=Decimal(amount))
            # The baseline offered and signed the current negative amount.
            # Exercise the writer directly with that matching old preview.
            try:
                digest = state_hash(scenario, month)
            except native_issuance.IneligibleInstallment:
                pass
        with pytest.raises(native_issuance.IneligibleInstallment, match=reason):
            issue(scenario, month=month, digest=digest)
    assert not NativeInvoiceSequence.objects.exists()
    assert not NativeInvoiceDocument.objects.exists()
    assert not AuditEvent.objects.filter(action=AuditEvent.Action.NATIVE_INVOICE_ISSUED).exists()


def _signed_agreement(record):
    from django.utils import timezone

    from apps.agreements.models import Agreement

    agreement = Agreement.objects.create(
        member=record.member, billing_plan=record.plan,
        first_billing_month=record.first_billing_month,
        state=Agreement.State.SIGNED, generated_at=timezone.now(), signed_at=timezone.now(),
    )
    record.agreement = agreement
    record.save(update_fields=["agreement"])
    return agreement


@pytest.mark.django_db
def test_superseded_agreement_is_held_across_all_paths(scenario, staff_client):  # noqa: F811
    from django.urls import reverse

    from apps.agreements.services import start_material_amendment
    from apps.billing import native_batch, native_preflight

    with frozen("2026-05-02"):
        agreement = _signed_agreement(scenario)
        digest = state_hash(scenario)
        start_material_amendment(agreement, None, "Synthetic material amendment")
        preview = staff_client.get(
            reverse("billing:native-preview", args=[scenario.pk]), {"month": "2026-05"}
        )
        assert preview.status_code == 409
        assert "Saistītais līgums" in preview.content.decode()
        batch = native_batch.build_preview(
            month="2026-05", record_ids=[scenario.pk], series="TEST-W2",
        )
        assert batch.issuable_count == 0
        assert batch.rows[0].reason == "agreement_requires_review"
        report = native_preflight.preflight(
            [scenario.pk], from_month="2026-05", issue_date="2026-05-02",
        )
        assert report["exclusions"] == {"agreement_requires_review": 1}
        with pytest.raises(native_issuance.IneligibleInstallment, match="agreement_requires_review"):
            issue(scenario, digest=digest)
    assert not NativeInvoiceSequence.objects.exists()
    assert not NativeInvoiceDocument.objects.exists()


@pytest.mark.django_db
def test_same_member_month_across_records_requires_review(scenario):  # noqa: F811
    from apps.billing.models import BillingRecord, MembershipPlan

    other_plan = MembershipPlan.objects.create(name="Another synthetic plan", season="2025/2026")
    with frozen("2026-05-02"):
        digest = state_hash(scenario)
        other = BillingRecord.objects.create(
            member=scenario.member, plan=other_plan, season=other_plan.season,
            base_amount=20, final_amount=20, first_billing_month="2026-05",
            status=BillingRecord.Status.CONFIRMED,
        )
        with pytest.raises(native_issuance.IneligibleInstallment, match="member_month_requires_review"):
            issue(scenario, digest=digest)
        other.first_billing_month = "2026-06"
        other.save(update_fields=["first_billing_month"])
        assert state_hash(scenario) == digest
    assert not NativeInvoiceSequence.objects.exists()


@pytest.mark.parametrize("change", ["member", "agreement", "installment"])
@pytest.mark.django_db(transaction=True)
def test_issuance_waits_for_committing_eligibility_change(
    scenario, change, monkeypatch,  # noqa: F811
):
    from concurrent.futures import ThreadPoolExecutor
    from queue import Queue
    from threading import Event

    from django.db import connection, connections, transaction

    from tests.acceptance.w2_reconciliation.test_locked_scope import (
        backend_pid, configure_worker, wait_for_block_or_finish,
    )

    if connection.vendor != "postgresql":
        pytest.skip("Independently committed PostgreSQL eligibility writers required")
    with frozen("2026-05-02"):
        agreement = _signed_agreement(scenario)
        installment = BillingInvoice.objects.create(
            billing_record=scenario, sequence=1, due_date=date(2026, 5, 20),
            covered_month=date(2026, 5, 1), amount=Decimal("50"),
        )
        digest = state_hash(scenario)
        holder_pid, waiter_pid = Queue(maxsize=1), Queue(maxsize=1)
        release = Event()
        monkeypatch.setattr(native_issuance, "render_pdf", lambda invoice: b"%PDF-1.4 synthetic")

        def mutate():
            try:
                configure_worker()
                with transaction.atomic():
                    if change == "member":
                        Member.objects.filter(pk=scenario.member_id).update(status="discontinued")
                    elif change == "agreement":
                        type(agreement).objects.filter(pk=agreement.pk).update(state="superseded")
                    else:
                        BillingInvoice.objects.filter(pk=installment.pk).update(amount=Decimal("-1"))
                    holder_pid.put(backend_pid())
                    assert release.wait(15)
            finally:
                connections.close_all()

        def confirm():
            try:
                configure_worker()
                waiter_pid.put(backend_pid())
                return issue(scenario, digest=digest)
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as workers:
            mutation = workers.submit(mutate)
            try:
                holder = holder_pid.get(timeout=10)
                confirmation = workers.submit(confirm)
                waiter = waiter_pid.get(timeout=10)
                assert wait_for_block_or_finish(confirmation, waiter, holder)
            finally:
                release.set()
            mutation.result(timeout=10)
            with pytest.raises(native_issuance.IneligibleInstallment, match={
                "member": "member_not_active",
                "agreement": "agreement_requires_review",
                "installment": "invalid_installment_amount",
            }[change]):
                confirmation.result(timeout=10)
    assert not NativeInvoiceSequence.objects.exists()
    assert not NativeInvoiceDocument.objects.exists()


@pytest.mark.parametrize("materialized", [False, True])
@pytest.mark.django_db
def test_month_before_the_agreed_anchor_requires_review(scenario, materialized):  # noqa: F811
    with frozen("2026-05-02"):
        scenario.first_billing_month = "2026-08" if materialized else "2026-05"
        scenario.save(update_fields=["first_billing_month"])
        agreement = _signed_agreement(scenario)
        agreement.first_billing_month = "2026-08"
        agreement.save(update_fields=["first_billing_month"])
        if materialized:
            BillingInvoice.objects.create(
                billing_record=scenario, sequence=1, due_date=date(2026, 5, 20),
                covered_month=date(2026, 5, 1), amount=Decimal("100"),
            )
        with pytest.raises(native_issuance.IneligibleInstallment, match="month_before_billing_start"):
            state_hash(scenario)

        if not materialized:
            with frozen("2026-08-02"), pytest.raises(
                native_issuance.IneligibleInstallment, match="month_before_billing_start",
            ):
                state_hash(scenario, "2026-08")


@pytest.mark.django_db
def test_derived_schedule_crossing_an_excluded_month_requires_review(scenario):  # noqa: F811
    scenario.first_billing_month = "2026-06"
    scenario.scheduled_installment_count = 2
    scenario.save(update_fields=["first_billing_month", "scheduled_installment_count"])
    scenario.plan.skip_months = ""
    scenario.plan.save(update_fields=["skip_months"])
    with frozen("2026-06-02"), pytest.raises(
        native_issuance.IneligibleInstallment, match="schedule_calendar_requires_review",
    ):
        state_hash(scenario, "2026-06")


@pytest.mark.django_db
def test_materialized_upfront_invoice_still_overlaps_covered_months(scenario):  # noqa: F811
    from apps.billing.models import BillingRecord, MembershipPlan

    previous = MembershipPlan.objects.create(
        name="Synthetic upfront", season="2025/2026", installment_count=6,
    )
    upfront = BillingRecord.objects.create(
        member=scenario.member, plan=previous, season=previous.season,
        base_amount=500, final_amount=500, first_billing_month="2026-01",
        scheduled_installment_count=6,
        status=BillingRecord.Status.CONFIRMED, payment_mode=BillingRecord.PaymentMode.UPFRONT,
    )
    with frozen("2026-05-02"):
        with pytest.raises(native_issuance.IneligibleInstallment, match="member_month_requires_review"):
            state_hash(scenario)
        BillingInvoice.objects.create(
            billing_record=upfront, sequence=1, due_date=date(2026, 1, 20),
            covered_month=date(2026, 1, 1), amount=Decimal("500"),
            external_invoice_id="synthetic-provider-only",
        )
        with pytest.raises(native_issuance.IneligibleInstallment, match="member_month_requires_review"):
            state_hash(scenario)


@pytest.mark.django_db
def test_existing_invoice_holds_a_changed_derived_schedule(scenario, monkeypatch):  # noqa: F811
    scenario.first_billing_month = ""
    scenario.scheduled_installment_count = None
    scenario.base_amount = scenario.final_amount = Decimal("100")
    scenario.save()
    scenario.plan.first_installment_month = 5
    scenario.plan.installment_count = 2
    scenario.plan.save()
    monkeypatch.setattr(native_issuance, "render_pdf", lambda invoice: b"%PDF-1.4 synthetic")
    with frozen("2026-06-02"):
        digest = state_hash(scenario)
        document, created = issue(scenario, digest=digest)
        assert created and document.amount == Decimal("50.00")
        scenario.plan.first_installment_month = 6
        scenario.plan.installment_count = 1
        scenario.plan.save()
        with pytest.raises(native_issuance.IneligibleInstallment, match="issued_schedule_requires_review"):
            issue(scenario, month="2026-06")
        replay, created = issue(scenario, digest=digest)
        assert not created and replay.pk == document.pk
    assert NativeInvoiceDocument.objects.count() == 1
    assert NativeInvoiceSequence.objects.get().last_number == 1


@pytest.mark.parametrize("change", ["amount", "month", "total"])
@pytest.mark.django_db
def test_materialized_drift_holds_further_issuance(scenario, monkeypatch, change):  # noqa: F811
    scenario.base_amount = scenario.final_amount = Decimal("100")
    scenario.save()
    original = BillingInvoice.objects.create(
        billing_record=scenario, sequence=1, due_date=date(2026, 5, 20),
        covered_month=date(2026, 5, 1), amount=Decimal("50"),
    )
    pending = BillingInvoice.objects.create(
        billing_record=scenario, sequence=2, due_date=date(2026, 6, 20),
        covered_month=date(2026, 6, 1), amount=Decimal("50"),
    )
    monkeypatch.setattr(native_issuance, "render_pdf", lambda invoice: b"%PDF-1.4 synthetic")
    with frozen("2026-06-02"):
        digest = state_hash(scenario)
        document, created = issue(scenario, digest=digest)
        assert created and document.amount == Decimal("50.00")
        if change == "amount":
            scenario.invoices.filter(pk=original.pk).update(amount=Decimal("49"))
        elif change == "month":
            scenario.invoices.filter(pk=original.pk).update(covered_month=date(2026, 4, 1))
        else:
            scenario.invoices.filter(pk=pending.pk).update(amount=Decimal("51"))
        reason = "obligation_total_requires_review" if change == "total" else "issued_schedule_requires_review"
        with pytest.raises(native_issuance.IneligibleInstallment, match=reason):
            issue(scenario, month="2026-06")
        replay, created = issue(scenario, digest=digest)
        assert not created and replay.pk == document.pk
    assert NativeInvoiceDocument.objects.count() == 1
    assert NativeInvoiceSequence.objects.get().last_number == 1


@pytest.mark.django_db
def test_same_plan_anchors_must_agree_even_when_the_record_starts_later(scenario):  # noqa: F811
    with frozen("2026-08-02"):
        scenario.first_billing_month = "2026-05"
        scenario.scheduled_installment_count = 2
        scenario.save()
        _signed_agreement(scenario)
        scenario.first_billing_month = "2026-06"
        scenario.save(update_fields=["first_billing_month"])
        with pytest.raises(native_issuance.IneligibleInstallment, match="record_billing_start_mismatch"):
            state_hash(scenario, "2026-08")


@pytest.mark.django_db
def test_legacy_upfront_with_unproven_coverage_requires_review(scenario):  # noqa: F811
    from apps.billing.models import BillingRecord, MembershipPlan

    previous = MembershipPlan.objects.create(name="Legacy upfront", season="2025/2026")
    upfront = BillingRecord.objects.create(
        member=scenario.member, plan=previous, season=previous.season,
        base_amount=500, final_amount=500, first_billing_month="2025-01",
        status=BillingRecord.Status.CONFIRMED, payment_mode=BillingRecord.PaymentMode.UPFRONT,
    )
    BillingInvoice.objects.create(
        billing_record=upfront, sequence=1, due_date=date(2025, 1, 20),
        covered_month=date(2025, 1, 1), amount=Decimal("500"),
        external_invoice_id="synthetic-provider-only",
    )
    with frozen("2026-05-02"), pytest.raises(
        native_issuance.IneligibleInstallment, match="member_month_requires_review",
    ):
        state_hash(scenario)
