"""Persistent TEST startup detects unsafe restored data without exposing it."""

import pytest
from django.utils import timezone

from apps.accounts.models import EmailVerificationCode
from apps.agreements.models import Agreement
from apps.billing import native_corrections, quarantine_review, w2_history
from apps.billing.models import (
    NativeInvoiceSequence,
    NativeReceiptSource,
    NativeStatementEntry,
    NativeStatementOriginal,
    NativeStatementQuarantine,
)
from tests.billing.test_fidavista_statement_import import (
    SOURCE,
    context,  # noqa: F401
    importer,
    preview,
    statement,
    transaction,
)
from tests.billing.test_native_corrections import (
    configured,  # noqa: F401
    scenario,  # noqa: F401
    staff,  # noqa: F401
)

pytestmark = pytest.mark.django_db


def test_history_checks_persistent_bindings_and_encrypted_originals(context, settings):  # noqa: F811
    raw = statement(transaction())
    token = preview(context, raw).token
    importer.confirm_statement(data=raw, actor=context, token=token)
    w2_history.verify_history()
    w2_history.verify_history()
    original_key = settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {SOURCE: "cd" * 32}
    with pytest.raises(w2_history.W2HistoryError, match="source binding") as rejected:
        w2_history.verify_history()
    assert SOURCE not in str(rejected.value)
    assert "cd" * 32 not in str(rejected.value)

    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = original_key
    settings.SECRET_KEY = "different-synthetic-django-secret"
    with pytest.raises(w2_history.W2HistoryError, match="source binding") as rejected:
        w2_history.verify_history()
    assert raw.decode() not in str(rejected.value)
    assert NativeStatementOriginal.objects.count() == 1


def test_history_rejects_removed_source_even_without_receipts(context):  # noqa: F811
    source = "removed-synthetic-source"
    NativeReceiptSource.objects.create(source=source)
    with pytest.raises(
        w2_history.W2HistoryError, match="financial history"
    ) as rejected:
        w2_history.verify_history()
    assert source not in str(rejected.value)


def test_fixture_ownership_must_exist_and_remain_verified(scenario, configured):  # noqa: F811
    record, document, actor, agreement = scenario
    configured.W2_TEST_CONFIG_FILE = "/synthetic/config"
    configured.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES = {
        str(document.pk + 1): {"specimen": "verified_zero"}
    }
    with pytest.raises(w2_history.W2HistoryError, match="fixture ownership"):
        w2_history.verify_history()

    configured.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES = {
        str(document.pk): {"specimen": "verified_zero"}
    }
    configured.NATIVE_INVOICE_TEST_TERMINATION_FIXTURES = {
        str(record.pk): "termination"
    }
    agreement.state = Agreement.State.SIGNED
    agreement.signed_at = timezone.now()
    agreement.save(update_fields=["state", "signed_at"])
    NativeInvoiceSequence.objects.create(
        series=document.series, last_number=document.number
    )
    with pytest.raises(w2_history.W2HistoryError, match="fixture ownership"):
        w2_history.verify_history()

    account = record.member.guardian.parent_account
    EmailVerificationCode.objects.create(
        email=account.email,
        code_hash="synthetic",
        expires_at=timezone.now(),
        used_at=timezone.now(),
    )
    w2_history.verify_history()
    native_corrections.record_synthetic_zero_evidence(
        document=document, actor=actor, source_id="specimen"
    )
    native_corrections.record_synthetic_termination_evidence(
        record=record, actor=actor, source_id="termination"
    )
    configured.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES[str(document.pk)]["specimen"] = (
        "unknown"
    )
    with pytest.raises(w2_history.W2HistoryError, match="stored evidence"):
        w2_history.verify_history()
    configured.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES[str(document.pk)]["specimen"] = (
        "verified_zero"
    )
    configured.NATIVE_INVOICE_TEST_TERMINATION_FIXTURES = {
        str(record.pk): "wrong-source"
    }
    with pytest.raises(w2_history.W2HistoryError, match="stored evidence"):
        w2_history.verify_history()

    account.email = "unverified@example.invalid"
    account.save(update_fields=["email"])
    document.refresh_from_db()
    assert native_corrections.evidence_state(document) == "stale"
    with pytest.raises(ValueError, match="source_id_not_allowlisted"):
        native_corrections.record_synthetic_zero_evidence(
            document=document, actor=actor, source_id="specimen"
        )


def test_stored_invoice_integrity(scenario):  # noqa: F811
    _, document, _, _ = scenario
    with pytest.raises(w2_history.W2HistoryError, match="sequence"):
        w2_history.verify_history()
    NativeInvoiceSequence.objects.create(
        series=document.series, last_number=document.number
    )
    w2_history.verify_history()
    document.pdf_bytes = bytes(document.pdf_bytes) + b"corrupted"
    document.save(update_fields=["pdf_bytes"])
    with pytest.raises(w2_history.W2HistoryError, match="PDF"):
        w2_history.verify_history()


@pytest.fixture
def mail(settings, tmp_path):
    settings.W2_TEST_MAIL_DIRECTORY = str(tmp_path / "mail")
    directory = tmp_path / "mail"
    directory.mkdir(mode=0o700)
    return directory


def test_spool_checks_recipient_and_refuses_symlink(mail):
    path = mail / "test.eml"
    path.write_bytes(b"To: synthetic@example.invalid\r\n\r\nprivate contents")
    path.chmod(0o600)
    w2_history.verify_history()
    sensitive = "synthetic@example.test"
    path.write_bytes(f"To: {sensitive}\r\n\r\nprivate contents".encode())
    with pytest.raises(w2_history.W2HistoryError, match="recipient") as rejected:
        w2_history.verify_history()
    assert sensitive not in str(rejected.value)
    assert "private contents" not in str(rejected.value)

    path.unlink()
    path.symlink_to(mail / "missing.eml")
    with pytest.raises(w2_history.W2HistoryError, match="unsafe"):
        w2_history.verify_history()


def test_missing_original_during_retention(context):  # noqa: F811
    raw = statement(transaction())
    importer.confirm_statement(
        data=raw, actor=context, token=preview(context, raw).token
    )
    NativeStatementOriginal.objects.all().delete()
    with pytest.raises(w2_history.W2HistoryError, match="missing"):
        w2_history.verify_history()


def _confirm(actor, *rows):
    raw = statement(*rows)
    return importer.confirm_statement(
        data=raw, actor=actor, token=preview(actor, raw).token
    )


def test_same_source_receipt_pointer_and_values_must_match(context):  # noqa: F811
    _confirm(context, transaction(), transaction("1200000000000002"))
    w2_history.verify_history()
    first, second = NativeStatementEntry.objects.order_by("row_index")
    receipt = first.receipt
    assert receipt is not None
    amount = receipt.amount
    receipt.amount += 1
    receipt.save(update_fields=["amount"])
    with pytest.raises(w2_history.W2HistoryError, match="receipt row") as failure:
        w2_history.verify_history()
    assert receipt.reference not in str(failure.value)
    receipt.amount = amount
    receipt.save(update_fields=["amount"])

    NativeStatementEntry.objects.filter(pk=first.pk).update(row_index=2)
    NativeStatementEntry.objects.filter(pk=second.pk).update(row_index=0)
    NativeStatementEntry.objects.filter(pk=first.pk).update(row_index=1)
    with pytest.raises(w2_history.W2HistoryError, match="receipt row"):
        w2_history.verify_history()


def test_resolved_quarantine_verifies_original_association(context, settings):  # noqa: F811
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES["fixture:manual"] = "Manual"
    _confirm(context, transaction("invalid reference"), transaction("another invalid"))
    first, second = NativeStatementEntry.objects.order_by("row_index")
    first_case = first.quarantine
    assert first_case is not None
    _, token = quarantine_review.preview(
        context,
        first_case.pk,
        dict(
            action="record",
            reason="Synthetic",
            source="fixture:manual",
            reference="fixture:confirmed",
            value_date="2026-05-08",
        ),
    )
    decision = quarantine_review.confirm(context, first_case.pk, token, verified=True)
    assert decision.receipt.source == "fixture:manual"
    w2_history.verify_history()
    NativeStatementEntry.objects.filter(pk=first.pk).update(
        quarantine=second.quarantine
    )
    with pytest.raises(w2_history.W2HistoryError, match="quarantine row"):
        w2_history.verify_history()
    NativeStatementEntry.objects.filter(pk=first.pk).update(quarantine=first_case)
    first_case.statements.clear()
    with pytest.raises(w2_history.W2HistoryError, match="quarantine association"):
        w2_history.verify_history()


def test_known_and_duplicate_conflicts_verify_case_deduplication(context):  # noqa: F811
    _confirm(context, transaction())
    _confirm(context, transaction(amount="21.00"))
    _confirm(context, transaction(amount="22.00"), transaction(amount="23.00"))
    w2_history.verify_history()
    NativeStatementQuarantine.objects.filter(
        reason=importer.REASON_CONFLICT_DUPLICATE
    ).update(value_date=timezone.localdate())
    with pytest.raises(w2_history.W2HistoryError, match="quarantine value date"):
        w2_history.verify_history()


def test_spool_tolerates_concurrent_publication(mail, monkeypatch):
    temp = mail / "delivery.tmp"
    temp.write_bytes(b"To: synthetic@example.invalid\r\n\r\nprivate contents")
    temp.chmod(0o600)
    lstat = type(temp).lstat

    def publish(path):
        if path == temp:
            path.rename(mail / "delivery.eml")
        return lstat(path)

    monkeypatch.setattr(type(temp), "lstat", publish)
    w2_history.verify_history()
    assert (mail / "delivery.eml").is_file()
    w2_history.verify_history()


def test_active_payer_link_detects_key_drift(context, settings):  # noqa: F811
    import secrets

    from apps.billing import statement_details
    from apps.billing.models import NativePayerLink, NativePaymentReceipt
    from apps.members.models import Member
    from tests.support import make_guardian

    settings.W2_PAYER_KEY = secrets.token_hex()
    raw = statement(
        transaction().replace(
            "</TrxSet>",
            "<CPartySet><AccNo>GB82WEST12345698765432</AccNo></CPartySet></TrxSet>",
        )
    )
    importer.confirm_statement(
        data=raw, actor=context, token=preview(context, raw).token
    )
    receipt = NativePaymentReceipt.objects.get()
    statement_details.attach(context, [receipt])
    NativePayerLink.objects.create(
        receipt=receipt,
        source=SOURCE,
        digest=receipt.payer_digest,
        member=Member.objects.create(full_name="TEST child", guardian=make_guardian()),
    )
    w2_history.verify_history()
    settings.W2_PAYER_KEY = secrets.token_hex()
    with pytest.raises(w2_history.W2HistoryError, match="payer"):
        w2_history.verify_history()
