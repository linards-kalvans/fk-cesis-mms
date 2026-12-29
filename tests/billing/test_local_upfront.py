"""One local charge for the confirmed season, including partial seasons."""

from datetime import date
from decimal import Decimal

import pymupdf
import pytest

from apps.billing import discounts, native_batch, native_issuance
from apps.billing.models import BillingRecord, NativeInvoiceDocument
from apps.billing.services import materialize_installments
from tests.billing.test_local_corrections import SERIES, local_profile as local_profile
from tests.billing.test_local_discounts import preview
from tests.billing.test_native_issuance import (
    frozen,
    issue,
    native_settings as native_settings,
    scenario as scenario,
    state_hash,
)

pytestmark = pytest.mark.django_db
JAN = "2026-01"


@pytest.fixture
def upfront(scenario, local_profile):
    scenario.payment_mode = BillingRecord.PaymentMode.UPFRONT
    scenario.save()
    return scenario


@pytest.mark.parametrize("stored", [False, True])
def test_one_document_for_whole_season(upfront, admin_user, stored):
    with frozen("2026-01-10T12:00:00"):
        if stored:
            materialize_installments(upfront)
        batch = native_batch.build_preview(
            month=JAN, through_month="2026-02", record_ids=[upfront.pk], series=SERIES
        )
        assert [row.month for row in batch.rows if row.eligible] == [JAN]
        digest = state_hash(upfront, JAN, SERIES)
        doc, created = issue(upfront, month=JAN, series=SERIES, actor=admin_user)
        assert created and doc.amount == Decimal("500")
        assert doc.due_date == date(2026, 2, 10)
        with pymupdf.open(stream=bytes(doc.pdf_bytes), filetype="pdf") as pdf:
            assert len(pdf) == 1
            content = pdf[0].get_text()
        assert "Vienā maksājumā" in content and "500,00" in content
        text = " ".join(content.split())
        service = "Futbola treniņu un spēļu nodrošināšana — Rūdis Paraugs"
        season = "(2026/2027. gada sezona)"
        assert text.count(f"{service} {season}") == 2
        assert f"Maksājuma mērķī norādi rēķina numuru: {doc.number_display}" in text
        personal_id = upfront.member.personal_id
        assert f"pievienot aprakstu: {service} p.k: {personal_id} {season}" in text
        assert f"Personas kods: {personal_id}" in text
        assert text.count(personal_id) == 2
        assert doc.plan_name not in text
        assert "mēneša maksājums" not in content
        assert issue(upfront, month=JAN, digest=digest, series=SERIES, actor=admin_user) == (doc, False)
        with pytest.raises(native_issuance.IneligibleInstallment):
            issue(upfront, month="2026-02", series=SERIES, actor=admin_user)
        assert NativeInvoiceDocument.objects.count() == 1


def test_partial_upfront_discount_once_and_stale_issue(upfront, admin_user):
    upfront.first_billing_month = "2026-05"
    upfront.scheduled_installment_count = 6
    upfront.base_amount = Decimal("300")
    upfront.discount_amount = Decimal("150")
    upfront.final_amount = Decimal("150")
    upfront.save()
    with frozen("2026-06-05T12:00:00"):
        digest = state_hash(upfront, "2026-05", SERIES)
        proposal = preview(admin_user, upfront, end="2026-11", value="20")
        assert len(proposal.rows) == 1
        discounts.confirm(actor=admin_user, token=proposal.token)
        with pytest.raises(native_issuance.StalePreview):
            issue(upfront, digest=digest, series=SERIES, actor=admin_user)
        doc, _ = issue(upfront, series=SERIES, actor=admin_user)
        assert doc.amount == Decimal("120")
        assert doc.due_date == date(2026, 6, 10)


def test_credit_preserves_annual_pdf_without_monthly_termination(upfront, admin_user):
    from apps.billing import native_corrections
    from tests.billing.test_local_corrections import confirm, preview as credit_preview

    with frozen("2026-01-05T12:00:00"):
        doc, _ = issue(upfront, month=JAN, series=SERIES, actor=admin_user)
        original = bytes(doc.pdf_bytes)
        proposal = credit_preview(doc, admin_user)
        confirm(doc, admin_user, proposal.token)
        doc.refresh_from_db()
        assert bytes(doc.pdf_bytes) == original
        assert native_corrections.outstanding(doc) == Decimal("480")
        assert not native_corrections.is_correction_record(upfront)


def test_later_competing_month_blocks_annual_and_snapshot_blocks_reverse(upfront, admin_user):
    from apps.billing.models import MembershipPlan

    plan = MembershipPlan.objects.create(name="Alternate", season="2026", installment_count=1)
    other = BillingRecord.objects.create(
        member=upfront.member, plan=plan, season=plan.season, base_amount=Decimal("50"),
        final_amount=Decimal("50"), first_billing_month="2026-05", scheduled_installment_count=1,
        status=BillingRecord.Status.CONFIRMED,
    )
    with frozen("2026-05-05T12:00:00"):
        with pytest.raises(native_issuance.IneligibleInstallment, match="member_month_requires_review"):
            issue(upfront, month=JAN, series=SERIES, actor=admin_user)
        other.status = BillingRecord.Status.DRAFT
        other.save()
        doc, _ = issue(upfront, month=JAN, series=SERIES, actor=admin_user)
        assert "2026-05" in doc.upfront_months and "2026-07" not in doc.upfront_months
        upfront.plan.skip_months = "5,7,12"
        upfront.plan.save()
        other.status = BillingRecord.Status.CONFIRMED
        other.save()
        with pytest.raises(native_issuance.IneligibleInstallment, match="member_month_requires_review"):
            issue(other, series=SERIES, actor=admin_user)


def test_changed_annual_coverage_invalidates_discount_preview(upfront, admin_user):
    with frozen("2026-01-05T12:00:00"):
        proposal = preview(admin_user, upfront, start=JAN, end=JAN)
        upfront.plan.skip_months = "7,11,12"
        upfront.plan.save()
        with pytest.raises(discounts.DiscountError):
            discounts.confirm(actor=admin_user, token=proposal.token)
        assert not upfront.local_discounts.exists()


def test_revoking_last_discount_releases_calendar_and_expires_old_invoice_preview(
    upfront, admin_user, admin_client
):
    from django.forms.models import model_to_dict
    from django.urls import reverse

    with frozen("2026-01-05T12:00:00"):
        digest = state_hash(upfront, JAN, SERIES)
        proposal = preview(admin_user, upfront, start=JAN, end=JAN)
        discounts.confirm(actor=admin_user, token=proposal.token)
        revoke = discounts.preview_revision(
            actor=admin_user, discount_id=upfront.local_discounts.get().pk, value=None, reason="Withdrawn"
        )
        discounts.confirm_revision(actor=admin_user, token=revoke.token)
        with pytest.raises(native_issuance.StalePreview):
            issue(upfront, month=JAN, digest=digest, series=SERIES, actor=admin_user)
        url = reverse("admin:billing_membershipplan_change", args=[upfront.plan.pk])
        response = admin_client.post(url, {**model_to_dict(upfront.plan), "skip_months": "7,11,12"})
        assert response.status_code == 302
        upfront.plan.refresh_from_db()
        assert upfront.plan.skip_months == "7,11,12"


def test_registration_choice_through_signed_agreement_and_staff_confirmation(
    guardian, active_plan, local_profile, admin_client, admin_user
):
    from django.urls import reverse
    from django.utils import timezone

    from apps.agreements.models import Agreement
    from apps.agreements.services import mark_agreement_signed
    from apps.billing.native_preflight import preflight
    from tests.billing.test_billing_trigger import _member_with_app

    with frozen("2026-01-03T12:00:00"):
        member = _member_with_app(guardian, "Sintētisks Paraugs", payment_mode="upfront")
        member.personal_id = "010100-00000"
        member.save(update_fields=["personal_id"])
        agreement = Agreement.objects.create(
            member=member, generated_at=timezone.now(), billing_plan=active_plan, first_billing_month=JAN
        )
        mark_agreement_signed(agreement, actor=admin_user)
        record = BillingRecord.objects.get(member=member)
        assert record.payment_mode == "upfront"
        assert not NativeInvoiceDocument.objects.exists()
        response = admin_client.post(reverse("admin:billing_billingrecord_confirm", args=[record.pk]))
        assert response.status_code == 302
        record.refresh_from_db()
        report = preflight([record.pk], from_month=JAN, issue_date="2026-01-03")
        assert report["installments"] == []
        assert report["upfront_advisory"] == [
            {"currency": "EUR", "count": 1, "total": "300.00", "due_date": "2026-01-10"}
        ]
        doc, _ = issue(record, month=JAN, series=SERIES, actor=admin_user)
        assert doc.amount == active_plan.annual_amount


def test_annual_payment_and_private_portal(upfront, admin_user, guardian, settings):
    from django.urls import reverse

    from apps.billing import native_delivery, native_reconciliation as ledger
    from apps.billing.models import NativePaymentReceipt
    from tests.billing.test_native_delivery import body, parent_client, parent_url

    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True

    with frozen("2026-01-05T12:00:00"):
        doc, _ = issue(upfront, month=JAN, series=SERIES, actor=admin_user)
        receipt = NativePaymentReceipt.objects.create(
            source="local:manual", reference="synthetic", amount=Decimal("125"), value_date=date(2026, 1, 5)
        )
        allocation = dict(actor=admin_user, receipt_id=str(receipt.pk), documents=[str(doc.pk)], amounts=["125"])
        token = ledger.preview_allocation(**allocation)
        ledger.confirm_allocation(**allocation, token=token.token, operation_id=token.operation_id)
        owner = parent_client(upfront.member.guardian.parent_account)
        page = owner.get(reverse("registrations:parent-portal"))
        assert doc.period_label in page.content.decode()
        assert page.context["native_summary"]["balance"] == Decimal("375")
        assert body(owner.get(parent_url(doc))) == bytes(doc.pdf_bytes)
        assert parent_client(guardian.parent_account).get(parent_url(doc)).status_code == 404
        message = native_delivery.build_message(doc, recipient="synthetic@example.invalid", link="https://example.invalid/")
        assert doc.period_label in message.body


@pytest.mark.django_db(transaction=True)
def test_annual_issue_and_revoke_cannot_both_commit(upfront, admin_user):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connection, connections

    if connection.vendor != "postgresql":
        pytest.skip("Concurrent record locking requires PostgreSQL.")
    barrier = Barrier(2)

    def revoke(token):
        try:
            barrier.wait(timeout=10)
            try:
                discounts.confirm_revision(actor=admin_user, token=token)
                return True
            except discounts.DiscountError:
                return False
        finally:
            connections.close_all()

    with frozen("2026-01-05T12:00:00"):
        discounts.confirm(actor=admin_user, token=preview(admin_user, upfront, start=JAN, end=JAN).token)
        discount = upfront.local_discounts.get()
        proposal = discounts.preview_revision(
            actor=admin_user, discount_id=discount.pk, value=None, reason="Withdrawn"
        )
        digest = state_hash(upfront, JAN, SERIES)
        with ThreadPoolExecutor(max_workers=1) as worker:
            revoked = worker.submit(revoke, proposal.token)
            barrier.wait(timeout=10)
            try:
                doc, _ = issue(upfront, month=JAN, digest=digest, series=SERIES, actor=admin_user)
            except native_issuance.StalePreview:
                assert revoked.result()
                assert not NativeInvoiceDocument.objects.exists()
            else:
                assert not revoked.result()
                assert doc.amount == Decimal("375")
        discount.refresh_from_db()
        assert bool(discount.revoked_at) == revoked.result()
