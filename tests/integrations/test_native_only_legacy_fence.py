from unittest.mock import patch

import pytest

from apps.integrations import invoice_ninja, invoice_platform, tasks


@pytest.mark.parametrize(
    ("job", "args"),
    [
        (tasks.enqueue_push_billing_record, (1,)),
        (tasks.push_billing_record, (1,)),
        (tasks.enqueue_archive_invoice, (1,)),
        (tasks.archive_invoice_job, (1,)),
        (tasks.enqueue_cancel_invoice, (1,)),
        (tasks.cancel_invoice_job, (1,)),
        (tasks.sync_billing_payments, ()),
        (tasks.send_due_invoices, ()),
        (tasks.enqueue_sync_billing_record_payments, (1,)),
        (tasks.sync_billing_record_payments, (1,)),
        (tasks.enqueue_create_credit_note, (1,)),
        (tasks.create_credit_note_job, (1,)),
    ],
)
def test_legacy_job_fences_before_any_database_queue_or_provider_work(
    settings, job, args,
):
    settings.W2_NATIVE_ONLY = True
    settings.BILLING_AUTOSEND_ENABLED = True

    # Database access is deliberately disallowed in this test. A task may
    # already be queued when the fence closes, even if its record is gone.
    with patch.object(tasks, "async_task") as enqueue:
        job(*args)
    enqueue.assert_not_called()


@pytest.mark.parametrize("mode", ["stub", "invoiceninja"])
def test_adapter_fences_even_with_provider_settings_present(settings, mode):
    settings.W2_NATIVE_ONLY = True
    settings.INVOICE_PROVIDER_MODE = mode
    settings.INVOICE_NINJA_API_URL = "https://ninja.example.test/api/v1"
    settings.INVOICE_NINJA_API_KEY = "test-provider-key"

    with (
        patch.object(invoice_ninja, "email_invoice") as provider,
        pytest.raises(invoice_platform.InvoicePlatformConfigError),
    ):
        invoice_platform.email_invoice("legacy")
    provider.assert_not_called()


def test_direct_transport_fences_before_http(settings):
    settings.W2_NATIVE_ONLY = True

    with (
        patch.object(invoice_ninja.requests, "request") as http,
        pytest.raises(invoice_platform.InvoicePlatformConfigError),
    ):
        invoice_ninja._request("POST", "https://ninja.example.test", "test-provider-key")
    http.assert_not_called()


@pytest.mark.django_db
def test_recovery_hold_blocks_legacy_worker_and_direct_http(settings, django_assert_num_queries):
    from apps.billing.models import RecoveryHold

    settings.W2_NATIVE_ONLY = False
    RecoveryHold.objects.create()

    with (
        patch.object(tasks, "async_task") as enqueue,
        django_assert_num_queries(2),
    ):
        tasks.enqueue_push_billing_record(1)
        tasks.push_billing_record(1)
    enqueue.assert_not_called()

    with (
        patch.object(invoice_ninja.requests, "request") as http,
        pytest.raises(invoice_platform.InvoicePlatformConfigError),
    ):
        invoice_ninja._request("POST", "https://ninja.example.test", "test-provider-key")
    http.assert_not_called()
