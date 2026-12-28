from tests.billing.test_fidavista_statement_import import context as context
from apps.billing.payer_memory import payer_identifier


def test_payer_identifier_requires_valid_account_and_key():
    iban = "GB82 WEST 1234 5698 7654 32"
    first = payer_identifier(iban, "test", "synthetic-key")
    assert first and len(first) == 64
    assert first == payer_identifier(iban.lower(), "test", "synthetic-key")
    assert first != payer_identifier(iban, "other", "synthetic-key")
    assert first != payer_identifier(iban, "test", "other-key")
    assert payer_identifier(iban, "test", "") is None
    assert (
        payer_identifier("GB82 WEST 1234 5698 7654 33", "test", "synthetic-key") is None
    )
    assert payer_identifier("1234", "test", "synthetic-key") is None


def test_remember_revoke_and_audit_rollback(db, monkeypatch):
    from datetime import date
    from decimal import Decimal
    from types import SimpleNamespace
    from unittest.mock import patch

    from django.contrib.auth import get_user_model
    from apps.billing import payer_memory
    from apps.billing.models import (
        NativePaymentAllocation,
        NativePaymentReceipt,
        NativePayerLink,
    )
    from tests.billing.test_native_statement_import import make_document

    actor = get_user_model().objects.create_user(username="payer-test")
    document = make_document()
    receipt = NativePaymentReceipt.objects.create(
        source="test",
        reference="synthetic",
        amount=Decimal("10"),
        currency="EUR",
        value_date=date(2026, 1, 1),
    )
    NativePaymentAllocation.objects.create(
        receipt=receipt, document=document, amount=Decimal("10"), actor=actor
    )
    member = document.billing_record.member_id
    monkeypatch.setattr(payer_memory, "_audit", lambda *args: None)
    with (
        patch(
            "apps.billing.native_statement_import.statement_boundary_open",
            return_value=True,
        ),
        patch(
            "apps.billing.native_statement_import.configured_accounts",
            return_value={"test": "Test"},
        ),
        patch(
            "apps.billing.native_reconciliation.reconciliation_boundary_open",
            return_value=True,
        ),
        patch(
            "apps.billing.native_reconciliation.user_can_allocate", return_value=True
        ),
        patch(
            "apps.billing.native_reconciliation.configured_sources",
            return_value={"test": "Test"},
        ),
        patch(
            "apps.billing.native_statement_import.user_can_import", return_value=True
        ),
        patch(
            "apps.billing.native_reconciliation.document_eligible_for_receipt",
            return_value=True,
        ),
        patch(
            "apps.billing.statement_details.attach",
            side_effect=lambda actor, receipts: setattr(
                receipts[0], "payer_digest", "a" * 64
            ),
        ),
    ):
        link = payer_memory.remember(actor, receipt.pk, [member])[0]
        assert payer_memory.supported_members(
            SimpleNamespace(source="test", payer_digest="a" * 64)
        ) == {member: 1}
        payer_memory.revoke(actor, link.pk)
        link.refresh_from_db()
        assert link.digest == "" and link.revoked_at
        assert not payer_memory.supported_members(
            SimpleNamespace(source="test", payer_digest="a" * 64)
        )
        monkeypatch.setattr(
            payer_memory, "_audit", lambda *args: (_ for _ in ()).throw(RuntimeError())
        )
        import pytest

        with pytest.raises(RuntimeError):
            payer_memory.remember(actor, receipt.pk, [member])
        assert NativePayerLink.objects.get(pk=link.pk).digest == ""


def test_verified_statement_digest_expires(db, context, settings):
    from datetime import timedelta
    from django.utils import timezone
    from apps.billing import native_statement_import as bank, statement_details
    from apps.billing.models import NativePaymentReceipt, NativeStatementOriginal
    from tests.billing.test_native_statement_import import (
        SOURCE,
        ACCOUNT,
        statement,
        entry,
    )

    settings.W2_PAYER_KEY = "synthetic-test-key"
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {SOURCE: ACCOUNT}
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {SOURCE: "Synthetic"}
    raw = statement(
        entry().replace(
            "<TxDtls/>",
            "<TxDtls><RltdPties><DbtrAcct><Id><IBAN>GB82WEST12345698765432</IBAN></Id></DbtrAcct></RltdPties></TxDtls>",
        )
    )
    preview = bank.preview_statement(actor=context, source=SOURCE, raw=raw)
    bank.confirm_statement(actor=context, token=preview.token, data=raw)
    receipt = NativePaymentReceipt.objects.get()
    statement_details.attach(context, [receipt])
    assert receipt.payer_digest == payer_identifier(
        "GB82WEST12345698765432", SOURCE, settings.W2_PAYER_KEY
    )
    NativeStatementOriginal.objects.update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    statement_details.attach(context, [receipt])
    assert not hasattr(receipt, "payer_digest") and not hasattr(receipt, "match_text")
    fresh = NativePaymentReceipt.objects.get(pk=receipt.pk)
    statement_details.attach(context, [fresh])
    assert getattr(fresh, "payer_digest", None) is None


def test_fidavista_verified_digest_and_reference(db, context, settings):
    from apps.billing import native_statement_import as bank, statement_details
    from apps.billing.models import NativePaymentReceipt
    from tests.billing.test_fidavista_statement_import import (
        SOURCE,
        statement,
        transaction,
    )

    settings.W2_PAYER_KEY = "synthetic-test-key"
    raw = statement(
        transaction().replace(
            "</TrxSet>",
            "<CPartySet><AccNo>GB82WEST12345698765432</AccNo></CPartySet></TrxSet>",
        )
    )
    preview = bank.preview_statement(actor=context, source=SOURCE, raw=raw)
    bank.confirm_statement(actor=context, token=preview.token, data=raw)
    receipt = NativePaymentReceipt.objects.get()
    statement_details.attach(context, [receipt])
    assert receipt.payer_digest == payer_identifier(
        "GB82WEST12345698765432", SOURCE, settings.W2_PAYER_KEY
    )
    assert receipt.match_text == ("", "TEST-W2-001")
    assert receipt.invoice_refs == ()
    receipt.reference = "mismatched"
    del receipt.payer_digest
    statement_details.attach(context, [receipt])
    assert receipt.payer_digest is None
    assert not hasattr(receipt, "match_text")
    assert receipt.invoice_refs == ()
