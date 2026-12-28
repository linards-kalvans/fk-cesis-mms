"""Verify cross-year access and financial operations after annual numbering rolls over."""

from decimal import Decimal
from unittest.mock import patch

import pytest
from django.core import mail
from django.test import Client, override_settings
from django.urls import reverse

from apps.billing import (
    discounts,
    native_corrections,
    native_delivery,
    native_delivery_batch,
    native_financial_register,
    native_issuance,
    native_reconciliation,
    scheduled_delivery,
)
from apps.billing.models import BillingRecord, LocalDiscount, NativeInvoiceDeliveryAttempt
from apps.members.models import Member
from tests.billing.test_native_delivery import (
    body,
    consume_verification_code,
    make_document,
    parent_client,
    parent_url,
)
from tests.billing.test_native_issuance import (
    frozen,
    issue,
    native_settings as native_settings,
    scenario as scenario,
)
from tests.support import make_guardian

OLD = "FKC-2027"
CURRENT = "FKC-2028"
BEFORE = "2027-12-31T23:59:59"
AFTER = "2028-01-01T00:00:01"
OLD_MONTH = "2027-10"
LATE_MONTH = "2027-11"
ID_SENTINEL = "010100-00000"

pytestmark = pytest.mark.django_db


@pytest.fixture
def rollover(scenario, native_settings):
    native_settings.LOCAL_BILLING_ENABLED = True
    native_settings.LOCAL_BILLING_IBAN = "LV66BANK0000000000000"
    native_settings.NATIVE_INVOICE_SERIES = OLD
    native_settings.NATIVE_INVOICE_ANNUAL_ROLLOVER = True
    native_settings.W2_NATIVE_ONLY = True
    native_settings.W2_OPERATIONS_READY = True
    native_settings.W2_ISSUANCE_ENABLED = True
    native_settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    native_settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {"local:manual": "Synthetic manual receipt"}
    native_settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {}
    scenario.first_billing_month = "2027-01"
    scenario.save(update_fields=["first_billing_month"])
    scenario.member.personal_id = ID_SENTINEL
    scenario.member.save(update_fields=["personal_id"])
    return scenario


@pytest.fixture
def across_years(rollover, admin_user):
    # Produce ordinary immutable evidence in each fixed series. This isolates
    # access and ledger coverage from errors selecting the issuance series.
    with frozen(BEFORE), override_settings(NATIVE_INVOICE_ANNUAL_ROLLOVER=False):
        old, created = issue(rollover, month=OLD_MONTH, actor=admin_user, series=OLD)
        assert created
    with frozen(AFTER), override_settings(
        NATIVE_INVOICE_SERIES=CURRENT, NATIVE_INVOICE_ANNUAL_ROLLOVER=False
    ):
        # The fixed-series profile cannot issue another month on the same
        # record with earlier evidence, so use a separate confirmed obligation.
        member = Member.objects.create(
            full_name="Otra Parauga", guardian=rollover.member.guardian, personal_id="020200-00000"
        )
        record = BillingRecord.objects.create(
            member=member,
            plan=rollover.plan,
            season=rollover.season,
            base_amount=rollover.base_amount,
            final_amount=rollover.final_amount,
            payment_mode=rollover.payment_mode,
            status=rollover.status,
            first_billing_month="2027-01",
            scheduled_installment_count=rollover.scheduled_installment_count,
        )
        current, created = issue(record, month=LATE_MONTH, actor=admin_user, series=CURRENT)
        assert created
    return old, current


def test_rollover_preserves_visible_originals_and_scope(across_years, admin_user):
    old, current = across_years
    synthetic = make_document(old.billing_record, series="TEST-DEV")
    expected = {old.number_display, current.number_display}

    with frozen(AFTER):
        owner = parent_client(old.billing_record.member.guardian.parent_account)
        unrelated = parent_client(make_guardian(full_name="Otra Ģimene").parent_account)
        staff = Client()
        staff.force_login(admin_user)
        hub = staff.get(reverse("admin_hub:invoices"))
        assert hub.status_code == 200
        assert {row.number_display for row in hub.context["rows"]} == expected

        portal = owner.get(reverse("registrations:parent-portal"))
        assert portal.status_code == 200
        assert {row["number_display"] for row in portal.context["native_deliveries"]} == expected
        assert ID_SENTINEL not in portal.content.decode()
        for document in (old, current):
            staff_url = reverse("billing:native-download", args=[document.pk])
            for response in (owner.get(parent_url(document)), staff.get(staff_url)):
                assert response.status_code == 200
                assert "no-store" in response["Cache-Control"]
                assert body(response) == bytes(document.pdf_bytes)
            assert unrelated.get(parent_url(document)).status_code == 404
            assert Client().get(parent_url(document)).status_code == 302

        assert owner.get(parent_url(synthetic)).status_code == 404


def test_prior_year_discount_can_be_revised_and_used_after_rollover(rollover, admin_user):
    with frozen("2027-11-15T12:00:00"), override_settings(NATIVE_INVOICE_ANNUAL_ROLLOVER=False):
        proposal = discounts.preview(
            actor=admin_user, record_ids=[rollover.pk], start=LATE_MONTH, end=LATE_MONTH,
            kind="percent", value=Decimal("25"), reason="Synthetic initial rate",
        )
        discounts.confirm(actor=admin_user, token=proposal.token)
        original = LocalDiscount.objects.get(billing_record=rollover, month=LATE_MONTH)
        assert original.series == OLD
        assert original.amount == Decimal("37.50")

    with frozen(AFTER):
        url = reverse("admin_hub:local-discounts")
        staff = Client()
        staff.force_login(admin_user)
        response = staff.get(url, {"revise": original.pk})
        assert response.status_code == 200
        assert list(response.context["history"]) == [original]
        revision = discounts.preview_revision(
            actor=admin_user, discount_id=original.pk, value=Decimal("50"),
            reason="Synthetic revised rate",
        )
        discounts.confirm_revision(actor=admin_user, token=revision.token)
        replacement = LocalDiscount.objects.get(replaces=original)
        assert replacement.amount == Decimal("25.00")
        assert native_issuance.installment_obligations(rollover)[LATE_MONTH] == Decimal("25.00")

        revised, created = issue(rollover, month=LATE_MONTH, actor=admin_user, series=CURRENT)
        assert created
        assert revised.number_display == "FKC-2028-0001"
        assert revised.amount == Decimal("25.00")

    original.refresh_from_db()
    assert original.revoked_at is not None
    assert original.amount == Decimal("37.50")


def test_cross_year_correction_and_allocation_keep_register_balanced(across_years, admin_user):
    old, current = across_years
    original = bytes(old.pdf_bytes)

    with frozen(AFTER):
        correction = native_corrections.preview_document_correction(
            document=old, actor=admin_user, kind="credit", amount="20.00",
            reason="Synthetic correction", unpaid_confirmed=True,
        )
        result = native_corrections.confirm_document_correction(
            document_id=old.pk, actor=admin_user, token=correction.token,
        )
        assert result.corrections[0].document_id == old.pk

        receipt = native_reconciliation.record_receipt(
            actor=admin_user, source="local:manual", reference="synthetic-rollover",
            amount="40.00", currency="EUR", value_date="2028-01-01",
        )
        fields = {
            "actor": admin_user,
            "receipt_id": str(receipt.pk),
            "documents": [str(old.pk), str(current.pk)],
            "amounts": ["15.00", "25.00"],
        }
        allocation = native_reconciliation.preview_allocation(**fields)
        native_reconciliation.confirm_allocation(
            **fields, token=allocation.token, operation_id=allocation.operation_id,
        )
        register = native_financial_register.build_snapshot(
            native_financial_register.parse_bounds("2027-12-31", "2028-01-01")
        )
        numbers = {str(doc.pk): doc.number_display for doc in (old, current)}
        assert {numbers[row.evidence_id] for row in register.movements if row.type == "invoice"} == {
            "FKC-2027-0001", "FKC-2028-0001",
        }
        assert [numbers[row.linked_id] for row in register.movements if row.type == "credit"] == [
            "FKC-2027-0001",
        ]
        assert register.totals["outstanding"] == Decimal("40.00")
        assert register.totals["allocations"] == Decimal("40.00")
        assert register.totals["unallocated"] == Decimal("0.00")
        assert native_corrections.outstanding(old) == Decimal("15.00")
        assert native_corrections.outstanding(current) == Decimal("25.00")

    old.refresh_from_db()
    assert old.number_display == "FKC-2027-0001"
    assert bytes(old.pdf_bytes) == original


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("after_reservation", [False, True])
def test_rollover_scheduled_delivery_holds_prior_year_but_manual_delivery_can_send(
    across_years, admin_user, native_settings, monkeypatch, after_reservation,
):
    old, current = across_years
    account = old.billing_record.member.guardian.parent_account
    account.email = "synthetic-rollover@example.org"
    account.save(update_fields=["email"])
    native_settings.W2_DELIVERY_ENABLED = True
    native_settings.LOCAL_INVOICE_AUTO_ENABLED = True
    native_settings.LOCAL_INVOICE_AUTO_USER_ID = admin_user.pk
    native_settings.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    native_settings.EMAIL_USE_TLS = True
    native_settings.EMAIL_USE_SSL = False
    native_settings.DEBUG = False
    native_settings.SITE_URL = "https://club.example.invalid"
    native_settings.W2_DEV_SMTP_VERIFIED_FROM = None
    sent = []
    queued = []
    monkeypatch.setattr(mail.EmailMessage, "send", lambda self: sent.append(self) or 1)
    monkeypatch.setattr(scheduled_delivery, "async_task", lambda func, *args: queued.append(args))
    with frozen(BEFORE):
        consume_verification_code(account.email)
        assert scheduled_delivery.dispatch() == 1
        old_job, = queued
        assert old_job[0] == old.pk
        if after_reservation:
            send = native_delivery._send_and_record

            def delayed(*args, **kwargs):
                with frozen(AFTER):
                    return send(*args, **kwargs)

            monkeypatch.setattr(native_delivery, "_send_and_record", delayed)
            assert scheduled_delivery.send_one(*old_job) == "held"
            attempt = NativeInvoiceDeliveryAttempt.objects.get()
            assert attempt.status == "rejected" and attempt.outcome_code == "year_changed_before_send"
            with frozen(AFTER):
                staff = Client()
                staff.force_login(admin_user)
                response = staff.get(reverse("billing:native-delivery", args=[old.pk]))
                assert response.status_code == 200
                assert not response.context["can_retry"] and response.context["can_close"]
                assert "Gadu mijā" in response.content.decode()
                assert "Sinks" not in response.content.decode()
                assert "Nezināmu iznākumu" not in response.content.decode()
                assert attempt.events.last().token == "year_changed_before_send"
            assert not sent
            return
        # A queued job may acquire its reservation lock only after midnight.
        lock = native_delivery._locked_document

        def lock_after_midnight(pk):
            doc = lock(pk)
            clock.start()
            return doc

        clock = frozen(AFTER)
        try:
            with patch.object(native_delivery, "_locked_document", lock_after_midnight):
                assert scheduled_delivery.send_one(*old_job) == "held"
        finally:
            clock.stop()

    with frozen(AFTER):
        assert scheduled_delivery.send_one(*old_job) == "held"
        assert not NativeInvoiceDeliveryAttempt.objects.exists()
        queued.clear()
        assert scheduled_delivery.dispatch() == 1
        current_job, = queued
        assert current_job[0] == current.pk
        assert scheduled_delivery.send_one(*current_job) == "accepted"
        assert list(native_delivery_batch.documents("unsent")) == [old]
        prepared = native_delivery.prepare(old, allow_smtp=True)
        attempt, created = native_delivery.deliver(
            old, actor=admin_user, expected_fingerprint=prepared.fingerprint()
        )
        assert created and attempt.status == "accepted"
        assert scheduled_delivery.dispatch() == 0

    assert len(sent) == 2
    for message, document in zip(sent, (current, old), strict=True):
        assert document.number_display in message.subject
        assert message.to == [account.email]
        assert message.attachments[0].content == bytes(document.pdf_bytes)
        assert ID_SENTINEL not in message.subject + message.body


def test_rollover_only_allows_the_authorised_local_years(rollover):
    with frozen(AFTER):
        assert native_issuance.configured_series() == CURRENT
        assert native_issuance.series_allowed(OLD)
        assert native_issuance.series_allowed(CURRENT)
        for series in ("FKC-2026", "FKC-2029", "FKC-2028A", "OTHER-2028", "TEST-DEV", ""):
            assert not native_issuance.series_allowed(series)
        with override_settings(LOCAL_BILLING_ENABLED=False):
            assert not native_issuance.series_allowed(OLD)
            assert not native_issuance.series_allowed(CURRENT)
