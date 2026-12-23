"""DocuSeal webhook: HMAC-verified submission.completed drives signed."""

from __future__ import annotations

import hashlib
import hmac
import json
import time

import pytest
from django.urls import reverse
from django.utils import timezone

from apps.agreements.models import Agreement


pytestmark = pytest.mark.django_db


@pytest.fixture
def webhook_settings(settings):
    settings.AGREEMENT_PROVIDER_MODE = "docuseal"
    settings.DOCUSEAL_WEBHOOK_SECRET = "whsecret"
    return settings


@pytest.fixture
def sent_electronic(agreement_member, default_plan):
    return Agreement.objects.create(
        member=agreement_member,
        signing_path=Agreement.SigningPath.ELECTRONIC,
        state=Agreement.State.SENT,
        external_id="ds-100",
        generated_at=timezone.now(),
        billing_plan=default_plan,
        first_billing_month="2026-09",
    )


def _sign(body: bytes, secret: str = "whsecret", ts: int | None = None) -> str:
    """Build an ``X-Docuseal-Signature`` header: ``timestamp.hexdigest`` where
    the digest is HMAC-SHA256 over ``timestamp.raw_body`` (DocuSeal's scheme)."""
    if ts is None:
        ts = int(time.time())
    signed = f"{ts}".encode() + b"." + body
    digest = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return f"{ts}.{digest}"


def _post(client, payload: dict, signature: str | None):
    body = json.dumps(payload).encode()
    headers = {}
    if signature is not None:
        headers["HTTP_X_DOCUSEAL_SIGNATURE"] = signature
    return client.post(
        reverse("agreements:docuseal-webhook"),
        data=body,
        content_type="application/json",
        **headers,
    )


def test_valid_completed_drives_signed(client, webhook_settings, sent_electronic):
    payload = {"event_type": "submission.completed", "data": {"id": "ds-100"}}
    body = json.dumps(payload).encode()
    resp = _post(client, payload, _sign(body))
    assert resp.status_code == 200
    sent_electronic.refresh_from_db()
    assert sent_electronic.state == Agreement.State.SIGNED


def test_bad_signature_rejected(client, webhook_settings, sent_electronic):
    payload = {"event_type": "submission.completed", "data": {"id": "ds-100"}}
    resp = _post(client, payload, "deadbeef")
    assert resp.status_code == 403
    sent_electronic.refresh_from_db()
    assert sent_electronic.state == Agreement.State.SENT


def test_stale_timestamp_rejected(client, webhook_settings, sent_electronic):
    payload = {"event_type": "submission.completed", "data": {"id": "ds-100"}}
    body = json.dumps(payload).encode()
    stale = int(time.time()) - 400  # outside the 5-minute tolerance
    resp = _post(client, payload, _sign(body, ts=stale))
    assert resp.status_code == 403
    sent_electronic.refresh_from_db()
    assert sent_electronic.state == Agreement.State.SENT


def test_wrong_event_is_noop_200(client, webhook_settings, sent_electronic):
    payload = {"event_type": "submission.viewed", "data": {"id": "ds-100"}}
    body = json.dumps(payload).encode()
    resp = _post(client, payload, _sign(body))
    assert resp.status_code == 200
    sent_electronic.refresh_from_db()
    assert sent_electronic.state == Agreement.State.SENT


def test_unknown_external_id_is_noop_200(client, webhook_settings):
    payload = {"event_type": "submission.completed", "data": {"id": "ghost"}}
    body = json.dumps(payload).encode()
    resp = _post(client, payload, _sign(body))
    assert resp.status_code == 200


def test_already_signed_is_idempotent_200(client, webhook_settings, sent_electronic):
    sent_electronic.state = Agreement.State.SIGNED
    sent_electronic.signed_at = timezone.now()
    sent_electronic.save(update_fields=["state", "signed_at"])
    payload = {"event_type": "submission.completed", "data": {"id": "ds-100"}}
    body = json.dumps(payload).encode()
    resp = _post(client, payload, _sign(body))
    assert resp.status_code == 200


def test_get_not_allowed(client, webhook_settings):
    resp = client.get(reverse("agreements:docuseal-webhook"))
    assert resp.status_code == 405


def test_paused_signing_requests_retry_and_can_later_complete(
    client, webhook_settings, sent_electronic,
):
    from apps.billing.models import BillingRecord
    from apps.core.models import AuditEvent

    payload = {"event_type": "submission.completed", "data": {"id": "ds-100"}}
    signature = _sign(json.dumps(payload).encode())
    webhook_settings.W2_FINANCIAL_PAUSED = True
    assert _post(client, payload, signature).status_code == 503
    sent_electronic.refresh_from_db()
    assert sent_electronic.state == Agreement.State.SENT
    assert not BillingRecord.objects.filter(agreement=sent_electronic).exists()
    assert not AuditEvent.objects.filter(action=AuditEvent.Action.AGREEMENT_SIGNED).exists()

    webhook_settings.W2_FINANCIAL_PAUSED = False
    assert _post(client, payload, signature).status_code == 200
    assert _post(client, payload, signature).status_code == 200
    assert BillingRecord.objects.filter(agreement=sent_electronic).count() == 1
    assert AuditEvent.objects.filter(action=AuditEvent.Action.AGREEMENT_SIGNED).count() == 1


def test_late_hold_rolls_back_signing_draft_and_audit(
    client, webhook_settings, sent_electronic, monkeypatch,
):
    from unittest.mock import Mock

    from apps.agreements import services as agreement_services
    from apps.billing import services as billing_services
    from apps.billing.models import BillingRecord, RecoveryHold
    from apps.core.models import AuditEvent

    original = billing_services.require_planning_open

    def hold_during_draft():
        # Simulate the draft observing a newly installed database hold after
        # the signing service passed its own gate and saved the signed state.
        RecoveryHold.objects.create()
        original()

    send = Mock()
    monkeypatch.setattr(agreement_services, "_render_and_send_agreement_email", send)
    monkeypatch.setattr(billing_services, "require_planning_open", hold_during_draft)
    payload = {"event_type": "submission.completed", "data": {"id": "ds-100"}}
    assert _post(client, payload, _sign(json.dumps(payload).encode())).status_code == 503

    sent_electronic.refresh_from_db()
    assert sent_electronic.state == Agreement.State.SENT
    assert sent_electronic.signed_at is None
    assert not BillingRecord.objects.filter(agreement=sent_electronic).exists()
    assert not AuditEvent.objects.filter(action=AuditEvent.Action.AGREEMENT_SIGNED).exists()
    send.assert_not_called()
