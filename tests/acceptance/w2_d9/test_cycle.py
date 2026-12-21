import hashlib
import os
from email import policy
from email.parser import BytesParser

import pytest
from django.db import connection

from apps.billing.models import (
    NativeInvoiceDocument,
    NativePaymentAllocation,
    NativePaymentReceipt,
)
from tests.acceptance.w2_d9.scenario import post_backup, seed_cycle, seed_fin15


@pytest.fixture
def rehearsal_settings(settings, tmp_path):
    if connection.vendor != "postgresql" or connection.pg_version // 10000 != 18:
        if os.environ.get("W2_STRICT_ACCEPTANCE") == "1":
            pytest.fail("D9 rehearsal requires PostgreSQL 18")
        pytest.skip("D9 rehearsal requires PostgreSQL 18")
    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path / "private"
    settings.MEDIA_ROOT = tmp_path / "media"
    settings.W2_TEST_MAIL_DIRECTORY = ""
    return settings


@pytest.mark.django_db(transaction=True)
def test_complete_synthetic_cycle(rehearsal_settings, tmp_path):
    samples = tmp_path / "samples"
    result = seed_cycle(output_dir=samples)
    assert len(result["document_ids"]) == len(list(samples.glob("*.pdf"))) == 4
    assert (samples / "financial-register.csv").is_file()
    sink = tmp_path / "sink"
    sink.mkdir(mode=0o700)
    rehearsal_settings.W2_TEST_MAIL_DIRECTORY = str(sink)
    late = post_backup(result)
    (message_path,) = sink.glob("*.eml")
    message = BytesParser(policy=policy.default).parsebytes(message_path.read_bytes())
    (attachment,) = message.iter_attachments()
    content = attachment.get_payload(decode=True)
    assert isinstance(content, bytes)
    assert (
        hashlib.sha256(content).hexdigest()
        == late["pdf_hashes"][late["document_ids"][0]]
    )
    assert message["To"] == "d9-family@example.invalid"
    assert set(late["document_ids"]).isdisjoint(result["document_ids"])
    assert late["receipt_id"] not in result["receipt_ids"]
    assert set(late["attempts"].values()) == {"accepted", "unknown"}
    assert NativeInvoiceDocument.objects.count() == 6
    assert NativePaymentReceipt.objects.count() == 4
    assert NativePaymentAllocation.objects.count() == 4


@pytest.mark.django_db(transaction=True)
def test_fin15_proposed_recovery_seed(rehearsal_settings):
    evidence = seed_fin15()
    assert NativeInvoiceDocument.objects.get().pk == evidence["document_id"]
    assert NativePaymentReceipt.objects.get().pk == evidence["receipt_id"]
    assert NativePaymentAllocation.objects.get().pk == evidence["allocation_id"]
    assert evidence["outstanding"] == "60.00"
