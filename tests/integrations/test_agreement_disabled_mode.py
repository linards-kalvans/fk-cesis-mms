"""Task 1 red contract: explicit agreement-provider fence (disabled mode).

Pins Slice C of the WeasyPrint/offline rollout:

* ``AGREEMENT_PROVIDER_MODE=disabled`` is explicit and fail-closed. It is not
  stub mode, never performs transport, never queues work and never reports
  simulated success.
* Every adapter operation (create / sync / archive / list / stream / template)
  and every direct provider entry point raises
  ``AgreementPlatformDisabledError`` (a subclass of
  ``AgreementPlatformError``) before any HTTP request.
* Webhook signature verification refuses in disabled mode even for an
  otherwise valid signature, so the endpoint cannot process an event.
* Queue helpers and worker bodies raise the same recognizable non-transient
  error instead of queueing, mutating legacy state, mailing, auditing or
  billing.
* The existing default mode stays stub; enabled modes keep their behaviour.

All transport is a tripwire (``AssertionError``), so a stray outbound call
fails the test loudly. No provider is contacted and no real credentials are
used.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from contextlib import contextmanager
from unittest.mock import patch

import pytest
from django.core import mail
from django.utils import timezone

from apps.agreements.models import Agreement
from apps.billing.models import BillingRecord
from apps.core.models import AuditEvent
from apps.integrations import agreement_platform, docuseal, tasks

pytestmark = pytest.mark.django_db


def _disabled_error():
    """Return the required disabled exception, failing red when absent.

    Resolved at call time so the missing symbol produces a readable test
    failure instead of an import-time collection error.
    """
    error = getattr(agreement_platform, "AgreementPlatformDisabledError", None)
    if error is None:
        pytest.fail("AgreementPlatformDisabledError is not defined")
    return error


@contextmanager
def _no_transport():
    """Tripwire: any outbound HTTP request fails the test."""
    with patch(
        "requests.request", side_effect=AssertionError("no outbound HTTP")
    ) as request, patch(
        "requests.get", side_effect=AssertionError("no outbound HTTP")
    ) as get:
        yield request, get


@pytest.fixture
def disabled(settings):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    # Keep the legacy creation cutoff open: only the disabled mode may block.
    settings.AGREEMENT_DOCUSEAL_CREATE_ENABLED = True
    return settings


@pytest.fixture
def docuseal_configured(settings):
    settings.DOCUSEAL_API_URL = "https://docuseal.invalid"
    settings.DOCUSEAL_API_KEY = "test-key"
    settings.DOCUSEAL_TEMPLATE_ID = "1"
    settings.DOCUSEAL_WEBHOOK_SECRET = "test-webhook-secret"
    return settings


@pytest.fixture
def legacy_agreement(agreement_member, active_plan):
    return Agreement.objects.create(
        member=agreement_member,
        state=Agreement.State.GENERATED,
        signing_path=Agreement.SigningPath.ELECTRONIC,
        document_backend=Agreement.DocumentBackend.DOCUSEAL,
        generated_at=timezone.now(),
        agreement_number="FKC-2026-701",
        billing_plan=active_plan,
        first_billing_month="2026-09",
    )


_FIELDS = (
    "state",
    "sent_at",
    "signed_at",
    "voided_at",
    "void_reason",
    "external_provider",
    "external_id",
    "external_state",
    "external_url",
    "external_error_code",
)


def _snapshot(agreement):
    """Observe durable side effects that disabled mode must not create."""
    return {
        "agreement": Agreement.objects.filter(pk=agreement.pk)
        .values(*_FIELDS)
        .get(),
        "mail": len(mail.outbox),
        "audit": AuditEvent.objects.count(),
        "billing": BillingRecord.objects.count(),
    }


# ---------------------------------------------------------------------------
# Mode selection and exception contract
# ---------------------------------------------------------------------------


def test_provider_disabled_flag_tracks_explicit_mode(settings):
    settings.AGREEMENT_PROVIDER_MODE = "disabled"
    assert agreement_platform.provider_disabled() is True


@pytest.mark.parametrize("mode", ["stub", "docuseal"])
def test_provider_disabled_flag_is_false_for_enabled_modes(settings, mode):
    settings.AGREEMENT_PROVIDER_MODE = mode
    assert agreement_platform.provider_disabled() is False


def test_provider_mode_default_remains_stub(settings):
    assert settings.AGREEMENT_PROVIDER_MODE == "stub"


def test_disabled_error_is_an_agreement_platform_error():
    assert issubclass(
        _disabled_error(), agreement_platform.AgreementPlatformError
    )


# ---------------------------------------------------------------------------
# Adapter surface refuses every operation in disabled mode
# ---------------------------------------------------------------------------


def _call_adapter(operation: str, agreement) -> object:
    if operation == "create":
        return agreement_platform.create_submission(agreement)
    if operation == "sync":
        return agreement_platform.sync_submission("legacy-ext-1")
    if operation == "archive":
        agreement_platform.archive_submission("legacy-ext-1")
        return None
    if operation == "list":
        return agreement_platform.list_submission_documents("legacy-ext-1")
    if operation == "stream":
        return agreement_platform.stream_submission_document("legacy-ext-1")
    if operation == "template":
        return agreement_platform.fetch_template_documents()
    raise AssertionError(f"unknown adapter operation {operation}")


@pytest.mark.parametrize(
    "operation", ["create", "sync", "archive", "list", "stream", "template"]
)
def test_every_adapter_operation_refuses_without_transport(
    disabled, legacy_agreement, operation
):
    with _no_transport():
        with pytest.raises(_disabled_error()):
            _call_adapter(operation, legacy_agreement)


# ---------------------------------------------------------------------------
# Webhook verification refuses without processing
# ---------------------------------------------------------------------------


def _valid_webhook_header(secret: str, body: bytes) -> str:
    timestamp = str(int(time.time()))
    digest = hmac.new(
        secret.encode(), timestamp.encode() + b"." + body, hashlib.sha256
    ).hexdigest()
    return f"{timestamp}.{digest}"


def test_webhook_signature_refuses_even_a_valid_signature(
    disabled, docuseal_configured
):
    body = b'{"event_type":"submission.completed","data":{"id":"legacy-ext-1"}}'
    header = _valid_webhook_header("test-webhook-secret", body)
    assert agreement_platform.verify_webhook_signature(body, header) is False


def test_unknown_provider_mode_refuses_webhook_without_concrete_verification(
    settings, docuseal_configured
):
    settings.AGREEMENT_PROVIDER_MODE = "unknown-mode"
    body = b'{"event_type":"submission.completed","data":{"id":"legacy-ext-1"}}'
    header = _valid_webhook_header("test-webhook-secret", body)

    with patch(
        "apps.integrations.docuseal.verify_webhook_signature"
    ) as concrete:
        assert agreement_platform.verify_webhook_signature(body, header) is False

    concrete.assert_not_called()


# ---------------------------------------------------------------------------
# Direct provider entry points are fenced before any transport
# ---------------------------------------------------------------------------


def _call_provider(operation: str, agreement):
    if operation == "create":
        return docuseal.create_submission(agreement)
    if operation == "sync":
        return docuseal.sync_submission("legacy-ext-1")
    if operation == "archive":
        return docuseal.archive_submission("legacy-ext-1")
    if operation == "list":
        return docuseal.list_submission_documents("legacy-ext-1")
    if operation == "stream":
        return docuseal.stream_submission_document("legacy-ext-1")
    if operation == "template":
        return docuseal.fetch_template_documents()
    raise AssertionError(f"unknown provider operation {operation}")


@pytest.mark.parametrize(
    "operation", ["create", "sync", "archive", "list", "stream", "template"]
)
def test_direct_provider_entry_refuses_before_transport(
    disabled, docuseal_configured, legacy_agreement, operation
):
    with _no_transport() as (request, get):
        with pytest.raises(_disabled_error()):
            _call_provider(operation, legacy_agreement)
    request.assert_not_called()
    get.assert_not_called()


def test_provider_http_sink_refuses_before_transport(disabled, docuseal_configured):
    """Defense in depth: the shared HTTP helper cannot bypass the fence."""
    with _no_transport() as (request, get):
        with pytest.raises(_disabled_error()):
            docuseal._request(
                "GET", "https://docuseal.invalid/submissions/1", "test-key"
            )
    request.assert_not_called()
    get.assert_not_called()


# ---------------------------------------------------------------------------
# Queue helpers refuse without queuing work
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "enqueue_name",
    [
        "enqueue_create_agreement_submission",
        "enqueue_sync_agreement_submission",
    ],
)
def test_enqueue_helpers_refuse_without_queueing(
    disabled, legacy_agreement, enqueue_name
):
    with patch("apps.integrations.tasks.async_task") as enqueue:
        with pytest.raises(_disabled_error()):
            getattr(tasks, enqueue_name)(legacy_agreement.id)
    enqueue.assert_not_called()


def test_archive_enqueue_refuses_without_queueing(disabled):
    with patch("apps.integrations.tasks.async_task") as enqueue:
        with pytest.raises(_disabled_error()):
            tasks.enqueue_archive_agreement_submission("legacy-ext-1")
    enqueue.assert_not_called()


# ---------------------------------------------------------------------------
# Workers refuse and leave no legacy failure state behind
# ---------------------------------------------------------------------------


def test_worker_create_refuses_and_leaves_legacy_state_untouched(
    disabled, legacy_agreement
):
    before = _snapshot(legacy_agreement)
    with _no_transport(), patch(
        "apps.integrations.tasks.async_task"
    ) as enqueue:
        with pytest.raises(_disabled_error()):
            tasks.create_agreement_submission(legacy_agreement.id)
    enqueue.assert_not_called()
    assert _snapshot(legacy_agreement) == before
    legacy_agreement.refresh_from_db()
    assert legacy_agreement.external_state != "failed"


def test_worker_sync_refuses_and_leaves_legacy_state_untouched(
    disabled, legacy_agreement
):
    legacy_agreement.state = Agreement.State.SENT
    legacy_agreement.sent_at = timezone.now()
    legacy_agreement.external_id = "legacy-ext-issued"
    legacy_agreement.external_state = "pending"
    legacy_agreement.save(
        update_fields=["state", "sent_at", "external_id", "external_state"]
    )
    before = _snapshot(legacy_agreement)
    with _no_transport():
        with pytest.raises(_disabled_error()):
            tasks.sync_agreement_submission(legacy_agreement.id)
    assert _snapshot(legacy_agreement) == before
    legacy_agreement.refresh_from_db()
    assert legacy_agreement.state == Agreement.State.SENT
    assert legacy_agreement.external_state == "pending"


def test_worker_archive_refuses_instead_of_reporting_success(disabled):
    with _no_transport():
        with pytest.raises(_disabled_error()):
            tasks.archive_agreement_submission("legacy-ext-1")
