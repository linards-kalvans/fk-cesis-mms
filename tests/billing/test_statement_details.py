from datetime import timedelta
from unittest.mock import patch

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from apps.billing.models import (
    NativeStatementOriginal,
    NativePaymentReceipt,
    NativeStatementQuarantine,
)
from apps.core.models import AuditEvent
from tests.billing.test_dec6_retention import upload
from tests.billing.test_fidavista_statement_import import (
    context as context,
    statement,
    transaction,
)
from tests.billing.test_native_statement_import import grant

pytestmark = pytest.mark.django_db


def test_details_access_quarantine_expiry_and_audit(context):
    client = Client()
    client.force_login(context)
    raw = statement(
        *[
            transaction(ref)
            .replace("TEST-W2-001", f"Purpose &amp; &lt;{i}&gt;")
            .replace(
                "</TrxSet>",
                f"<CPartySet><AccNo>LV00HABA0000001234567</AccNo><AccHolder><Name>Payer {i}</Name></AccHolder></CPartySet></TrxSet>",
            )
            for i, ref in enumerate(("invalid reference", "1234567890123456"))
        ]
    )
    page = upload(client, raw)
    assert "Payer 1" in page.content.decode()
    assert "Payer" not in repr(page.context["preview"])
    assert upload(client, raw, page.context["preview"].token).status_code == 302
    receipt = NativePaymentReceipt.objects.get()
    url = reverse("admin_hub:native-reconciliation")
    for query in ({}, {"receipt": receipt.pk}):
        response = client.get(url, query)
        html = response.content.decode()
        assert "Payer 1" in html and "Payer 0" not in html
        assert "Purpose &amp; &lt;1&gt;" in html and "LV00HABA0000001234567" in html
        assert response["Cache-Control"] == "no-store"
    quarantine = NativeStatementQuarantine.objects.get()
    html = client.get(
        reverse("admin_hub:quarantine-review", args=[quarantine.pk])
    ).content.decode()
    assert "Payer 0" in html and "Payer 1" not in html
    _, reader = grant("read", "record_native_payment_receipt")
    assert "Payer" not in reader.get(url).content.decode()
    _, importer = grant(
        "read_import",
        "record_native_payment_receipt",
        "import_native_statement",
        "retain_native_statement",
    )
    html = importer.get(url).content.decode()
    assert "Payer 1" in html and "LV00HABA0000001234567" not in html
    assert "Payer" not in repr(list(AuditEvent.objects.values()))
    with patch("apps.billing.statement_details.audit", side_effect=RuntimeError):
        assert "Payer" not in client.get(url).content.decode()
    NativeStatementOriginal.objects.update(
        expires_at=timezone.now() - timedelta(seconds=1)
    )
    assert "Payer" not in client.get(url).content.decode()


def test_low_confidence_camt_can_allocate_with_payer_visible(context, settings):
    from apps.billing import native_statement_import as bank
    from tests.billing.test_native_statement_import import (
        SOURCE,
        ACCOUNT,
        statement as camt,
        entry,
        make_document,
    )

    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {SOURCE: ACCOUNT}
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {SOURCE: "Synthetic"}
    document = make_document()
    raw = camt(
        entry().replace(
            "<TxDtls/>",
            "<TxDtls><RltdPties><Dbtr><Nm>Alternate Payer</Nm></Dbtr><DbtrAcct><Id><IBAN>LV00HABA0000001234567</IBAN></Id></DbtrAcct></RltdPties><RmtInf><Ustrd>Generic transfer</Ustrd></RmtInf></TxDtls>",
        )
    )
    preview = bank.preview_statement(actor=context, source=SOURCE, raw=raw)
    bank.confirm_statement(actor=context, token=preview.token, data=raw)
    receipt = NativePaymentReceipt.objects.get()
    assert receipt.classifications.get().kind == "unknown"
    client = Client()
    client.force_login(context)
    url = reverse("admin_hub:native-reconciliation")
    data = dict(receipt=receipt.pk, document=document.pk, amount="20.00")
    response = client.post(url, dict(intent="preview_allocate", **data))
    assert response.status_code == 200
    html = response.content.decode()
    assert all(
        text in html
        for text in ("Alternate Payer", "Generic transfer", "LV00HABA0000001234567")
    )
    plan = response.context["preview_allocate"]
    confirmed = client.post(
        url,
        dict(
            intent="confirm_allocate",
            preview_token=plan.token,
            operation_id=plan.operation_id,
            **data,
        ),
    )
    assert confirmed.status_code == 302
    assert receipt.allocations.get().document_id == document.pk
    assert "Alternate Payer" not in client.get(url).content.decode()
    assert "Alternate Payer" in client.get(url, {"tab": "all"}).content.decode()
