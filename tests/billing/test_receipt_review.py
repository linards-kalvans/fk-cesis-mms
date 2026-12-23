from decimal import Decimal
from tests.billing.test_fidavista_statement_import import context as context
import pytest
from django.db import connections
from concurrent.futures import ThreadPoolExecutor
from apps.billing import receipt_review as review, receipt_classification
from apps.billing.models import NativePaymentReceipt, NativeReceiptReview
from apps.core.models import AuditEvent
from tests.billing.test_native_reconciliation import (
    SOURCE,
    scenario as scenario,
    configured as configured,
    staff as staff,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def review_rules(settings):
    settings.W2_EXCESS_MIN = Decimal("10")
    settings.W2_EXCESS_RATIO = Decimal("0.25")
    settings.W2_REVIEW_DAYS = 14


@pytest.fixture
def case(scenario):
    _, docs, actor = scenario
    receipt = NativePaymentReceipt.objects.create(
        source=SOURCE, reference="fixture:review", amount=125, value_date="2026-05-01"
    )
    receipt.refresh_from_db()
    receipt_classification.save_initial(
        receipt,
        actor,
        dict(kind="invoice", reason="Precīza atsauce", document=docs[0].pk, members=[]),
    )
    return actor, receipt


def test_review(case, monkeypatch):
    actor, receipt = case
    result = review.inspect_receipt(actor, receipt)
    assert result["applicable"] == 100 and result["excess"] == 25
    assert receipt.pk in review.refresh(actor).open_ids
    with monkeypatch.context() as m:
        m.setattr(AuditEvent.objects, "create", lambda **kw: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            review.decide(actor, receipt.pk, result["token"], "advance", "advance")
    assert not NativeReceiptReview.objects.exists()
    review.decide(actor, receipt.pk, result["token"], "advance", "advance")
    assert not review.refresh(actor).open_ids
    assert not receipt.allocations.exists()
    with pytest.raises(review.Rejected):
        review.decide(actor, receipt.pk, result["token"], "advance", "advance")


@pytest.mark.django_db(transaction=True)
def test_racing_decisions(case):
    from django.db import connection

    if connection.vendor != "postgresql":
        pytest.skip("requires independent PostgreSQL locks")
    actor, receipt = case
    token = review.inspect_receipt(actor, receipt)["token"]

    def attempt(_):
        try:
            review.decide(actor, receipt.pk, token, "dismiss", "verified")
            return True
        except review.Rejected:
            return False
        finally:
            connections.close_all()

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(attempt, range(2))) == 1


def test_legacy_reassessment_and_expiry(context, client):
    from django.urls import reverse
    from django.utils import timezone
    from tests.billing.test_fidavista_statement_import import (
        statement,
        transaction,
        preview,
        importer,
    )
    from tests.billing.test_native_statement_import import make_document
    from apps.billing.models import NativeStatementOriginal, NativeStatementEntry

    raw = statement(transaction(amount="125.00").replace("TEST-W2-001", "TEST-W2-0001"))
    importer.confirm_statement(
        actor=context, token=preview(context, raw).token, data=raw
    )
    receipt = NativePaymentReceipt.objects.get()
    receipt.classifications.all().delete()  # synthetic pre-classification record
    assert not review.refresh(context).open_ids
    doc = make_document()
    client.force_login(context)
    url = reverse("admin_hub:native-reconciliation")
    data = client.get(url, {"receipt": receipt.pk}).context["insight"]
    assert (
        data["document"] == doc and data["applicable"] == 100 and data["excess"] == 25
    )
    assert "Augsta" in data["classification"]["reason"]
    assert client.get(url, {"tab": "review"}).context["review_count"] == 1
    assert not receipt.classifications.exists() and not receipt.allocations.exists()
    NativeStatementOriginal.objects.update(expires_at=timezone.now())
    assert not review.refresh(context).open_ids
    NativeStatementEntry.objects.all().delete()
    assert (
        client.get(url, {"receipt": receipt.pk}).context["insight"]["document"] is None
    )


@pytest.mark.django_db(transaction=True)
def test_denial_and_material_reopening(case, settings, client):
    from apps.billing.models import NativeInvoiceCorrection
    from django.urls import reverse
    from tests.billing.test_native_statement_import import grant

    actor, receipt = case
    result = review.inspect_receipt(actor, receipt)
    url = reverse("admin_hub:native-reconciliation")
    _, reader = grant("restricted", "record_native_payment_receipt")
    action = dict(
        intent="review_decide",
        receipt=receipt.pk,
        action="dismiss",
        reason="verified",
        token=result["token"],
    )
    for intent in ("review_decide", "review_refresh", "payer_remember", "payer_revoke"):
        response = reader.post(url, dict(action, intent=intent))
        assert response.status_code >= 400 and "no-store" in response["Cache-Control"]
    assert not NativeReceiptReview.objects.exists()
    client.force_login(actor)
    assert client.post(url, action).status_code == 302
    assert not review.worklist(actor).open_ids
    doc = result["document"]
    NativeInvoiceCorrection.objects.create(
        document=doc,
        billing_record=doc.billing_record,
        kind="credit",
        amount=10,
        actor=actor,
        reason="Synthetic",
    )
    assert receipt.pk in review.worklist(actor).open_ids
    assert client.post(url, action).status_code == 409
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = False
    with pytest.raises(review.Rejected):
        review.refresh(actor)


def test_decision_is_csv_neutral_and_paid_receipt_is_not_a_target(case, scenario):
    from django.utils import timezone
    from datetime import date
    from apps.billing import (
        native_financial_register as register,
        native_reconciliation as ledger,
    )

    actor, receipt = case
    doc = scenario[1][0]
    bounds = register.Bounds(date(2026, 1, 1), date(2026, 12, 31), timezone.now())
    before = register.csv_bytes(register.build_snapshot(bounds))
    result = review.inspect_receipt(actor, receipt)
    review.decide(actor, receipt.pk, result["token"], "dismiss", "split")
    assert before == register.csv_bytes(register.build_snapshot(bounds))
    other = ledger.record_receipt(
        actor=actor,
        source=SOURCE,
        reference="fixture:paid",
        amount="100",
        currency="EUR",
        value_date="2026-05-08",
    )
    selection = dict(
        actor=actor, receipt_id=other.pk, documents=[str(doc.pk)], amounts=["100"]
    )
    plan = ledger.preview_allocation(**selection)
    ledger.confirm_allocation(
        **selection, operation_id=plan.operation_id, token=plan.token
    )
    result = review.inspect_receipt(actor, receipt)
    assert result["applicable"] == 0 and result["outstanding"] == 0
    assert "Norādītais rēķins jau ir apmaksāts" in result["reasons"]


@pytest.mark.parametrize(("days", "flag"), [(13, False), (14, True)])
def test_age_boundary_and_small_excess(case, days, flag):
    from datetime import timedelta
    from django.utils import timezone
    from zoneinfo import ZoneInfo

    actor, receipt = case
    receipt.value_date = timezone.localdate(
        timezone=ZoneInfo("Europe/Riga")
    ) - timedelta(days=days)
    receipt.amount = 101
    assert bool(review.inspect_receipt(actor, receipt)["reasons"]) is flag


def test_wrong_child_fully_allocated_is_reviewable(case, scenario):
    from apps.billing import native_reconciliation as ledger

    actor, receipt = case
    receipt.amount = 100
    receipt.save(update_fields=["amount"])
    selection = dict(
        actor=actor,
        receipt_id=receipt.pk,
        documents=[str(scenario[1][1].pk)],
        amounts=["100"],
    )
    plan = ledger.preview_allocation(**selection)
    ledger.confirm_allocation(
        **selection, operation_id=plan.operation_id, token=plan.token
    )
    assert receipt.pk in review.refresh(actor).open_ids
    result = review.inspect_receipt(actor, receipt)
    assert result["remaining"] == 0
    assert any("citam bērnam" in reason for reason in result["reasons"])


@pytest.mark.parametrize(("amount", "flag"), [("39.99", False), ("40.00", True)])
def test_absolute_threshold(case, amount, flag):
    from decimal import Decimal
    from apps.billing.models import NativeInvoiceCorrection

    actor, receipt = case
    doc = receipt.classifications.get().document
    NativeInvoiceCorrection.objects.create(
        document=doc,
        billing_record=doc.billing_record,
        kind="credit",
        amount=70,
        actor=actor,
        reason="Synthetic",
    )
    receipt.amount = Decimal(amount)
    result = review.inspect_receipt(actor, receipt)
    assert ("Maksājums būtiski pārsniedz rēķina atlikumu" in result["reasons"]) is flag


def test_new_action_csrf_and_audit_error_are_private(case, settings, monkeypatch):
    from django.test import Client
    from django.urls import reverse

    actor, receipt = case
    url = reverse("admin_hub:native-reconciliation")
    client = Client(enforce_csrf_checks=True)
    client.force_login(actor)
    for intent in ("review_decide", "review_refresh", "payer_remember", "payer_revoke"):
        assert client.post(url, {"intent": intent}).status_code == 403
    client = Client()
    client.force_login(actor)
    settings.DEBUG = True
    token = review.inspect_receipt(actor, receipt)["token"]

    def fail(**kw):
        raise RuntimeError("PRIVATE-AUDIT-ERROR")

    monkeypatch.setattr(AuditEvent.objects, "create", fail)
    response = client.post(
        url,
        dict(
            intent="review_decide",
            token=token,
            receipt=receipt.pk,
            action="dismiss",
            reason="verified",
        ),
    )
    assert response.status_code == 503 and "no-store" in response["Cache-Control"]
    assert b"PRIVATE-AUDIT-ERROR" not in response.content
    assert not NativeReceiptReview.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_warm_index_tracks_verified_evidence_and_thresholds(context, settings):
    from django.utils import timezone
    from apps.billing.models import NativeStatementOriginal
    from tests.billing.test_fidavista_statement_import import (
        SOURCE as bank_source,
        importer,
        preview,
        statement,
        transaction,
    )
    from tests.billing.test_native_statement_import import make_document, grant

    settings.W2_REVIEW_DAYS = 10000
    raw = statement(transaction(amount="125.00").replace("TEST-W2-001", "TEST-W2-0001"))
    importer.confirm_statement(
        actor=context, token=preview(context, raw).token, data=raw
    )
    receipt = NativePaymentReceipt.objects.get()
    make_document()
    assert review.worklist(context).open_ids == {receipt.pk}
    restricted, _ = grant("no-original", "allocate_native_payment_receipt")
    assert not review.worklist(restricted).open_ids
    assert review.worklist(context).open_ids == {receipt.pk}
    settings.W2_EXCESS_MIN = 26
    assert not review.worklist(context).open_ids
    settings.W2_EXCESS_MIN = 10
    assert review.worklist(context).open_ids == {receipt.pk}

    # A different transaction key cannot authenticate this original.
    keys = settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {bank_source: "cd" * 32}
    assert not review.worklist(context).open_ids
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = keys
    assert review.worklist(context).open_ids == {receipt.pk}
    NativeStatementOriginal.objects.update(expires_at=timezone.now())
    assert not review.worklist(context).open_ids
    assert not receipt.allocations.exists()


@pytest.mark.django_db(transaction=True)
def test_warm_review_after_split_consent_revocation_and_reversal(
    scenario, context, settings
):
    from apps.billing import native_reconciliation as ledger, payer_memory
    from tests.billing.test_fidavista_statement_import import (
        importer,
        preview,
        statement,
        transaction,
    )

    _, docs, _ = scenario
    settings.W2_REVIEW_DAYS = 10000
    settings.W2_PAYER_KEY = "synthetic-payer"
    raw = statement(
        transaction(amount="125.00")
        .replace("TEST-W2-001", docs[0].number_display)
        .replace(
            "</TrxSet>",
            "<CPartySet><AccNo>GB82WEST12345698765432</AccNo></CPartySet></TrxSet>",
        )
    )
    importer.confirm_statement(
        actor=context, token=preview(context, raw).token, data=raw, reviewed=True
    )
    receipt = NativePaymentReceipt.objects.get()
    assert review.worklist(context).open_ids == {receipt.pk}
    selection = dict(
        actor=context,
        receipt_id=receipt.pk,
        documents=[str(doc.pk) for doc in docs],
        amounts=["50", "50"],
    )
    plan = ledger.preview_allocation(**selection)
    allocations = ledger.confirm_allocation(
        **selection, token=plan.token, operation_id=plan.operation_id
    )
    assert not review.worklist(context).open_ids
    assert ledger.receipt_remaining(receipt) == 25
    # Consent for only the sibling creates a conflict with the exact reference.
    (link,) = payer_memory.remember(
        context, receipt.pk, [docs[1].billing_record.member_id]
    )
    assert review.worklist(context).open_ids == {receipt.pk}
    payer_memory.revoke(context, link.pk)
    assert not review.worklist(context).open_ids
    sibling = next(a for a in allocations if a.document_id == docs[1].pk)
    undo = dict(
        actor=context,
        receipt_id=receipt.pk,
        allocation_id=sibling.pk,
        reason="Synthetic reversal",
    )
    reversal = ledger.preview_reversal(**undo)
    ledger.confirm_reversal(
        **undo, token=reversal.token, operation_id=reversal.operation_id
    )
    assert review.worklist(context).open_ids == {receipt.pk}
    assert ledger.receipt_remaining(receipt) == 75


@pytest.mark.django_db(transaction=True)
def test_manual_exclusion_survives_late_invoice_and_rolled_back_undo(context):
    from django.db import transaction as db_transaction
    from tests.billing.test_fidavista_statement_import import (
        importer,
        preview,
        statement,
        transaction,
    )
    from tests.billing.test_native_statement_import import make_document

    raw = statement(transaction(amount="125.00").replace("TEST-W2-001", "TEST-W2-0001"))
    importer.confirm_statement(
        actor=context, token=preview(context, raw).token, data=raw
    )
    receipt = NativePaymentReceipt.objects.get()
    initial = receipt.classifications.get()
    receipt_classification.change(context, {receipt.pk: initial.pk}, "other")
    excluded = receipt.classifications.first()
    assert not review.worklist(context).invoice_ids
    make_document()
    index = review.worklist(context)
    assert not index.invoice_ids and not index.open_ids
    with db_transaction.atomic():
        receipt_classification.change(context, {receipt.pk: excluded.pk}, "undo")
        assert review.worklist(context).open_ids == {receipt.pk}
        db_transaction.set_rollback(True)
    assert review.worklist(context) is index
    assert list(receipt.classifications.all()) == [excluded, initial]
    assert not receipt.allocations.exists()
