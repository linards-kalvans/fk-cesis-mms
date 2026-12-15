"""PostgreSQL race between termination confirmation and lifecycle writers."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Event
from unittest.mock import patch

import pytest
from django.db import OperationalError, connection, connections, transaction
from django.test import Client

from tests.acceptance.w2_corrections.test_corrections import (
    actor, post_preview, record_termination, termination_url,
)
from tests.acceptance.w2_corrections.test_native_boundaries import derived
from tests.acceptance.w2_native.test_native_issuance import Form, frozen

pytest_plugins = ("tests.acceptance.w2_corrections.test_corrections",)
pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("change", ["effective_date", "restore_agreement"])
def test_termination_confirmation_serializes_lifecycle_change(hub, settings, change):
    """A writer completing after eligibility was read must prevent correction.

    If the confirmation holds the lifecycle lock, the writer's PostgreSQL
    lock_timeout proves it cannot write before confirmation commits. Otherwise
    the writer commits while confirmation is paused and confirmation must reject
    the changed eligibility, never commit against the stale snapshot.
    """
    from apps.agreements.models import Agreement
    from apps.billing import native_corrections
    from apps.billing.models import NativeInvoiceCorrection
    from apps.core.models import AuditEvent
    from apps.members.models import Member

    assert connection.vendor == "postgresql" and connection.pg_version // 10000 == 18
    app, record, client, _ = derived(hub, settings)
    with frozen("2027-03-05T12:00:00"):
        client.force_login(actor())
        record_termination(record)
        endpoint = termination_url(app, record)
        page = post_preview(client, endpoint, {"covered_month": ["2027-04"], "reason": "synthetic lifecycle race"})
        assert page.status_code == 200 and page.wsgi_request.user.pk == actor().pk
        form = Form()
        form.feed(page.content.decode())
        assert form.inputs.get("preview_token") and form.inputs.get("csrfmiddlewaretoken")
        form.inputs["intent"] = "confirm"
        session_cookie = client.cookies["sessionid"].value
        csrf_cookie = client.cookies["csrftoken"].value
        checked, release = Event(), Event()
        original = native_corrections._termination_prerequisites

        def pause_after_validation(*args, **kwargs):
            result = original(*args, **kwargs)
            if kwargs.get("require_reached"):
                checked.set()
                assert release.wait(15), "test did not release confirmation"
            return result

        def confirm():
            connections.close_all()
            worker = Client(enforce_csrf_checks=True)
            worker.cookies["sessionid"] = session_cookie
            worker.cookies["csrftoken"] = csrf_cookie
            try:
                return worker.post(endpoint, form.inputs).status_code
            finally:
                connections.close_all()

        def lifecycle_write():
            connections.close_all()
            try:
                try:
                    with transaction.atomic():
                        with connections["default"].cursor() as cursor:
                            cursor.execute("SET LOCAL lock_timeout = '1500ms'")
                        if change == "effective_date":
                            assert Member.objects.filter(pk=record.member_id).update(
                                discontinued_effective_date=date(2027, 3, 10)
                            ) == 1
                        else:
                            assert Agreement.objects.filter(pk=record.agreement_id).update(state="signed") == 1
                    return "committed"
                except OperationalError as exc:
                    assert getattr(exc.__cause__, "sqlstate", None) == "55P03", str(exc)
                    return "blocked"
            finally:
                connections.close_all()

        before_audit = AuditEvent.objects.filter(action="native_invoice_correction").count()
        with patch.object(native_corrections, "_termination_prerequisites", side_effect=pause_after_validation):
            with ThreadPoolExecutor(max_workers=2) as pool:
                future_confirm = pool.submit(confirm)
                try:
                    assert checked.wait(15), "confirmation did not reach eligibility validation"
                    writer = pool.submit(lifecycle_write)
                    outcome = writer.result(timeout=10)
                finally:
                    release.set()
                status = future_confirm.result(timeout=20)
        events = NativeInvoiceCorrection.objects.filter(billing_record=record, covered_month="2027-04")
        if outcome == "committed":
            assert not events.exists(), "correction committed after a conflicting lifecycle update"
            assert status in (400, 403, 409, 422), "confirmation accepted stale lifecycle state"
            assert AuditEvent.objects.filter(action="native_invoice_correction").count() == before_audit
        else:
            assert status in (200, 302, 303)
            assert events.filter(kind="cancel").count() == 1
        assert not record.invoices.exists()
