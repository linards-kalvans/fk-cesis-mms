"""Guardian-facing balances derived from delivered TEST invoice evidence."""

from datetime import date
from decimal import Decimal

import pytest
from django.test import Client
from django.urls import reverse

from apps.billing.models import (
    BillingRecord,
    NativeInvoiceCorrection,
    NativeInvoiceDeliveryAttempt,
    NativePaymentAllocation,
    NativePaymentAllocationReversal,
    NativePaymentReceipt,
)
from apps.members.models import Member
from tests.billing.test_native_delivery import (
    body,
    confirm,
    consume_verification_code,
    make_document,
    parent_client,
    parent_url,
    scenario as scenario,
    staff as staff,
    staff_client as staff_client,
)
from tests.support import make_guardian

pytestmark = pytest.mark.django_db(transaction=True)

PRIVATE_REFERENCE = "fixture:private-guardian-regression-reference"
PRIVATE_REASON = "synthetic staff-only financial reason"


@pytest.fixture
def portal_url(settings):
    settings.NATIVE_INVOICE_TEST_PARENT_BALANCES_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    return reverse("registrations:parent-portal")


def finance_rows(page):
    assert page.status_code == 200
    return {
        row["number_display"]: row["finance"]
        for row in page.context["native_deliveries"]
    }


def amounts(values):
    return {key: values[key] for key in ("paid", "credits", "balance")}


def new_receipt(amount):
    return NativePaymentReceipt.objects.create(
        source="fixture:private-guardian-regression-source",
        reference=PRIVATE_REFERENCE,
        amount=Decimal(amount),
        value_date=date(2026, 5, 12),
    )


def apply_correction(document, kind, amount):
    return NativeInvoiceCorrection.objects.create(
        billing_record=document.billing_record,
        document=document,
        covered_month=document.covered_month,
        kind=kind,
        amount=Decimal(amount),
        reason=PRIVATE_REASON,
    )


def deliver(client, document):
    assert confirm(client, document).status_code == 302
    assert NativeInvoiceDeliveryAttempt.objects.get(document=document).status == (
        NativeInvoiceDeliveryAttempt.Status.ACCEPTED
    )


def test_family_totals_use_effective_payments_and_credits(
    portal_url, scenario, staff_client
):
    owner = parent_client(scenario.member.guardian.parent_account)
    sibling = Member.objects.create(
        full_name="Synthetic sibling", guardian=scenario.member.guardian
    )
    sibling_record = BillingRecord.objects.create(
        member=sibling,
        plan=scenario.plan,
        season=scenario.season,
        base_amount=scenario.base_amount,
        final_amount=scenario.final_amount,
        payment_mode=scenario.payment_mode,
        status=scenario.status,
        first_billing_month=scenario.first_billing_month,
        scheduled_installment_count=scenario.scheduled_installment_count,
    )
    first = make_document(scenario)
    second = make_document(sibling_record, number=2)
    for document in (first, second):
        deliver(staff_client, document)
    apply_correction(first, NativeInvoiceCorrection.Kind.CREDIT, "10")
    receipt = new_receipt("65")
    allocation = NativePaymentAllocation.objects.create(
        receipt=receipt, document=first, amount=Decimal("15")
    )
    NativePaymentAllocation.objects.create(
        receipt=receipt, document=second, amount=Decimal("50")
    )

    page = owner.get(portal_url)
    rows = finance_rows(page)
    assert rows[first.number_display]["label"] == "Daļēji apmaksāts"
    assert rows[second.number_display]["label"] == "Apmaksāts"
    assert amounts(rows[first.number_display]) == {
        "paid": Decimal("15"),
        "credits": Decimal("10"),
        "balance": Decimal("25"),
    }
    assert amounts(page.context["native_summary"]) == {
        "paid": Decimal("65"),
        "credits": Decimal("10"),
        "balance": Decimal("25"),
    }
    rendered = page.content.decode()
    assert sibling.full_name in rendered
    assert "Daļēji apmaksāts" in rendered
    assert "Apmaksāts" in rendered
    assert "no-store" in page["Cache-Control"]
    assert PRIVATE_REFERENCE not in rendered
    assert PRIVATE_REASON not in rendered

    NativePaymentAllocationReversal.objects.create(
        allocation=allocation, reason=PRIVATE_REASON
    )
    refreshed = owner.get(portal_url)
    assert amounts(finance_rows(refreshed)[first.number_display]) == {
        "paid": Decimal("0"),
        "credits": Decimal("10"),
        "balance": Decimal("40"),
    }
    assert amounts(refreshed.context["native_summary"]) == {
        "paid": Decimal("50"),
        "credits": Decimal("10"),
        "balance": Decimal("40"),
    }
    assert PRIVATE_REASON not in refreshed.content.decode()
    assert body(owner.get(parent_url(first))) == bytes(first.pdf_bytes)


def test_overview_excludes_hidden_and_other_family_documents(
    portal_url, scenario, staff_client
):
    owner = parent_client(scenario.member.guardian.parent_account)
    foreign_account = make_guardian(
        full_name="Synthetic other guardian", email="parent-other@example.invalid"
    ).parent_account
    consume_verification_code(foreign_account.email)
    foreign = parent_client(foreign_account)
    delivered = make_document(scenario)
    failed = make_document(scenario, number=2, month="2026-06")
    withheld = make_document(scenario, number=3, month="2026-04")
    for document in (delivered, failed):
        deliver(staff_client, document)
    NativeInvoiceDeliveryAttempt.objects.filter(document=failed).update(
        status=NativeInvoiceDeliveryAttempt.Status.FAILED
    )
    receipt = new_receipt("30")
    for document in (failed, withheld):
        NativePaymentAllocation.objects.create(
            receipt=receipt, document=document, amount=Decimal("15")
        )

    page = owner.get(portal_url)
    assert set(finance_rows(page)) == {delivered.number_display}
    assert amounts(page.context["native_summary"]) == {
        "paid": Decimal("0"),
        "credits": Decimal("0"),
        "balance": Decimal("50"),
    }
    for document in (failed, withheld):
        assert parent_url(document) not in page.content.decode()
    foreign_page = foreign.get(portal_url)
    assert finance_rows(foreign_page) == {}
    assert foreign_page.context["native_summary"] is None
    assert delivered.number_display not in foreign_page.content.decode()
    assert foreign.get(parent_url(delivered)).status_code in (403, 404)
    assert Client().get(portal_url).status_code == 302


def test_void_zero_other_currency_and_feature_gates(
    portal_url, scenario, staff_client, settings
):
    owner = parent_client(scenario.member.guardian.parent_account)
    voided = make_document(scenario)
    zero = make_document(scenario, number=2, month="2026-06")
    other_currency = make_document(scenario, number=3, month="2026-04")
    zero.amount = Decimal("0")
    zero.save(update_fields=["amount"])
    other_currency.currency = "USD"
    other_currency.save(update_fields=["currency"])
    for document in (voided, zero, other_currency):
        deliver(staff_client, document)
    # Defensive fixture only. D4 forbids voiding after a delivery attempt.
    apply_correction(voided, NativeInvoiceCorrection.Kind.VOID, "50")

    page = owner.get(portal_url)
    rows = finance_rows(page)
    assert rows[voided.number_display]["label"] == "Anulēts"
    assert rows[zero.number_display]["balance"] == Decimal("0")
    assert rows[other_currency.number_display] is None
    assert amounts(page.context["native_summary"]) == {
        "paid": Decimal("0"),
        "credits": Decimal("0"),
        "balance": Decimal("0"),
    }

    for setting in (
        "NATIVE_INVOICE_TEST_PARENT_BALANCES_ENABLED",
        "NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED",
    ):
        setattr(settings, setting, False)
        disabled = owner.get(portal_url)
        assert finance_rows(disabled) == dict.fromkeys(rows)
        assert disabled.context["native_summary"] is None
        assert parent_url(voided) in disabled.content.decode()
        assert "Maksājuma statuss nav pārbaudīts" in disabled.content.decode()
        setattr(settings, setting, True)

    NativeInvoiceDeliveryAttempt.objects.filter(document__in=[voided, zero]).update(
        status=NativeInvoiceDeliveryAttempt.Status.UNKNOWN
    )
    non_eur_only = owner.get(portal_url)
    assert finance_rows(non_eur_only) == {other_currency.number_display: None}
    assert non_eur_only.context["native_summary"] is None


def test_unavailable_balance_suppresses_family_total(
    portal_url, scenario, staff_client
):
    owner = parent_client(scenario.member.guardian.parent_account)
    valid = make_document(scenario)
    inconsistent = make_document(scenario, number=2, month="2026-06")
    for document in (valid, inconsistent):
        deliver(staff_client, document)
    # Model-ledger corruption cannot make a partial family total appear complete.
    receipt = new_receipt("55")
    NativePaymentAllocation.objects.create(
        receipt=receipt, document=inconsistent, amount=Decimal("55")
    )
    page = owner.get(portal_url)
    rows = finance_rows(page)
    assert rows[valid.number_display]["balance"] == Decimal("50")
    assert rows[inconsistent.number_display] is None
    assert page.context["native_summary"] is None
    assert parent_url(inconsistent) in page.content.decode()


def test_recovery_hides_stale_balances_but_preserves_original(
    portal_url, scenario, staff_client, settings
):
    from apps.billing.models import RecoveryHold

    owner = parent_client(scenario.member.guardian.parent_account)
    document = make_document(scenario)
    deliver(staff_client, document)
    assert owner.get(portal_url).context["native_summary"]
    for switch in ("W2_RECOVERY_REQUIRED", "W2_FINANCIAL_PAUSED"):
        setattr(settings, switch, True)
        assert owner.get(portal_url).context["native_summary"] is None
        setattr(settings, switch, False)
    RecoveryHold.objects.create()
    page = owner.get(portal_url)
    assert page.context["native_summary"] is None
    assert finance_rows(page)[document.number_display] is None
    assert body(owner.get(parent_url(document))) == bytes(document.pdf_bytes)
