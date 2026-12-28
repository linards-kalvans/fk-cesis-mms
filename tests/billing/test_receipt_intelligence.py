from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.test import override_settings

from apps.billing import receipt_intelligence as intelligence
from apps.billing import native_reconciliation
from tests.billing.test_native_reconciliation import (
    SOURCE,
    configured as configured,
    scenario as scenario,
    staff as staff,
)


@pytest.mark.django_db
@override_settings(W2_EXCESS_MIN=Decimal("10"), W2_EXCESS_RATIO=Decimal("0.25"))
def test_exact_reference_uses_current_balance_and_both_excess_thresholds(monkeypatch):
    doc = SimpleNamespace(pk=1, number_display="TEST-W2-0001", billing_record=SimpleNamespace(member_id=4))
    receipt = SimpleNamespace(amount=Decimal("125"), value_date=date.today())
    receipt.allocations = Mock()
    receipt.allocations.filter.return_value.select_related.return_value = []
    monkeypatch.setattr(
        intelligence.native_statement_import, "_referenced_document", lambda purpose, refs: (doc, False)
    )
    monkeypatch.setattr(
        intelligence, "classify", lambda *_: {"kind": "unknown", "members": []}
    )
    monkeypatch.setattr(
        intelligence.native_reconciliation,
        "receipt_remaining",
        lambda _: Decimal("125"),
    )
    monkeypatch.setattr(
        intelligence.native_reconciliation,
        "document_eligible_for_receipt",
        lambda *_: True,
    )
    monkeypatch.setattr(
        intelligence.native_corrections, "presented_balance", lambda _: (Decimal("100"), Decimal("0"))
    )
    from apps.billing import payer_memory

    monkeypatch.setattr(payer_memory, "supported_members", lambda _: {})
    result = intelligence.evaluate(receipt, "", "TEST-W2-0001")
    assert result["classification"]["kind"] == "invoice"
    assert result["applicable"] == Decimal("100")
    assert result["excess"] == Decimal("25")
    assert "Maksājums būtiski pārsniedz rēķina atlikumu" in result["reasons"]


@pytest.mark.django_db
def test_real_receipt_exact_invoice_and_sibling_alternative(configured, scenario):
    _, documents, actor = scenario
    receipt = native_reconciliation.record_receipt(
        actor=actor,
        source=SOURCE,
        reference="fixture:intelligence-example",
        amount="125",
        currency="EUR",
        value_date="2026-05-08",
    )
    result = intelligence.evaluate(receipt, "", documents[0].number_display)
    assert result["document"].pk == documents[0].pk
    assert result["applicable"] == Decimal("100")
    assert result["excess"] == Decimal("25")
    assert documents[1] in result["alternatives"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("amount", "expected"), [("124.99", False), ("125.00", True), ("109.99", False)]
)
def test_excess_boundaries(configured, scenario, amount, expected):
    _, documents, actor = scenario
    receipt = native_reconciliation.record_receipt(
        actor=actor,
        source=SOURCE,
        reference="fixture:boundary",
        amount=amount,
        currency="EUR",
        value_date="2026-05-08",
    )
    result = intelligence.evaluate(receipt, "", documents[0].number_display)
    assert (
        "Maksājums būtiski pārsniedz rēķina atlikumu" in result["reasons"]
    ) is expected


@pytest.mark.django_db
def test_split_and_reversal_reconsider_remaining(configured, scenario):
    _, docs, actor = scenario
    receipt = native_reconciliation.record_receipt(
        actor=actor,
        source=SOURCE,
        reference="fixture:split",
        amount="120",
        currency="EUR",
        value_date="2026-05-08",
    )
    preview = native_reconciliation.preview_allocation(
        actor=actor,
        receipt_id=str(receipt.pk),
        documents=[str(d.pk) for d in docs],
        amounts=["50", "50"],
    )
    allocations = native_reconciliation.confirm_allocation(
        actor=actor,
        token=preview.token,
        receipt_id=str(receipt.pk),
        documents=[str(d.pk) for d in docs],
        amounts=["50", "50"],
        operation_id=preview.operation_id,
    )
    result = intelligence.evaluate(receipt, "", docs[0].number_display)
    assert result["remaining"] == Decimal("20")
    assert result["outstanding"] == Decimal("50")
    assert "Maksājums būtiski pārsniedz rēķina atlikumu" not in result["reasons"]
    allocation = allocations[0]
    reversal = native_reconciliation.preview_reversal(
        actor=actor,
        receipt_id=receipt.pk,
        allocation_id=allocation.pk,
        reason="Kļūdas labojums",
    )
    native_reconciliation.confirm_reversal(
        actor=actor,
        token=reversal.token,
        receipt_id=str(receipt.pk),
        allocation_id=str(allocation.pk),
        reason="Kļūdas labojums",
        operation_id=reversal.operation_id,
    )
    assert intelligence.evaluate(receipt, "", docs[0].number_display)[
        "remaining"
    ] == Decimal("70")


@pytest.mark.django_db
def test_remembered_payer_requires_invoice_evidence(configured, scenario, monkeypatch):
    from apps.billing import payer_memory

    _, docs, actor = scenario
    receipt = native_reconciliation.record_receipt(
        actor=actor,
        source=SOURCE,
        reference="fixture:payer",
        amount="100",
        currency="EUR",
        value_date="2026-05-08",
    )
    member = docs[0].billing_record.member_id
    monkeypatch.setattr(payer_memory, "supported_members", lambda _: {member: 2})
    invoice = intelligence.evaluate(receipt, "", "Treniņu maksa")
    assert invoice["classification"]["members"] == [member]
    assert "2 apstiprināti" in invoice["classification"]["reason"]
    assert invoice["alternatives"][0].outstanding == Decimal("100")
    donation = intelligence.evaluate(receipt, "", "Ziedojums")
    assert donation["classification"]["kind"] == "other"
    assert donation["reasons"] == []


@pytest.mark.django_db
def test_exact_reference_conflicting_named_payer_is_reviewed(configured, scenario):
    from apps.members.models import Member
    from tests.support import make_guardian

    _, docs, actor = scenario
    other = make_guardian(full_name="Otra Persona", email="other@example.invalid")
    Member.objects.create(guardian=other, full_name="Cits Berns")
    receipt = native_reconciliation.record_receipt(
        actor=actor,
        source=SOURCE,
        reference="fixture:conflict",
        amount="100",
        currency="EUR",
        value_date="2026-05-08",
    )
    result = intelligence.evaluate(receipt, "Otra Persona", docs[0].number_display)
    assert result["classification"]["kind"] == "unknown"
    assert result["document"] == docs[0]
    assert result["reasons"]
    assert result["applicable"] == 0


@pytest.mark.django_db
def test_conflicting_remembered_payer_prevents_applying_exact_reference(configured, scenario, monkeypatch):
    from apps.billing import payer_memory

    _, docs, actor = scenario
    receipt = native_reconciliation.record_receipt(
        actor=actor,
        source=SOURCE,
        reference="fixture:remembered-conflict",
        amount="100",
        currency="EUR",
        value_date="2026-05-08",
    )
    other_member = docs[1].billing_record.member_id
    monkeypatch.setattr(payer_memory, "supported_members", lambda _: {other_member: 1})
    result = intelligence.evaluate(receipt, "", docs[0].number_display)
    assert result["classification"]["kind"] == "unknown"
    assert result["document"] == docs[0]
    assert result["applicable"] == 0
    assert result["alternatives"] == []
    assert not receipt.allocations.exists()
