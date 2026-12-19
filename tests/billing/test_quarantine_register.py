from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone

from apps.billing.models import NativeQuarantineDecision, NativeStatementQuarantine
from apps.billing.native_financial_register import _durable_quarantine_rows


@pytest.mark.django_db
def test_quarantine_resolution_respects_as_of_and_deferral():
    actor = get_user_model().objects.create_user(username="reviewer")
    row = NativeStatementQuarantine.objects.create(
        source="bank",
        identifier="q-synthetic",
        dedup_key="a" * 64,
        amount=Decimal("12.00"),
        currency="EUR",
        reason="review",
    )
    deferred = NativeQuarantineDecision.objects.create(
        quarantine=row, actor=actor, action="defer", reason="review later"
    )
    deferred_at = deferred.created_at
    assert [
        r.id for r in _durable_quarantine_rows(as_of=deferred_at, sources=["bank"])
    ] == [row.identifier]
    final = NativeQuarantineDecision.objects.create(
        quarantine=row, actor=actor, action="ignore", reason="reviewed"
    )
    assert [
        r.id for r in _durable_quarantine_rows(as_of=deferred_at, sources=["bank"])
    ] == [row.identifier]
    assert _durable_quarantine_rows(as_of=final.created_at, sources=["bank"]) == []
    assert (
        _durable_quarantine_rows(
            as_of=timezone.now() + timedelta(days=1), sources=["other"]
        )
        == []
    )
