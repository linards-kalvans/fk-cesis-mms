"""Private statement retention through the actual staff endpoints."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import DatabaseError
from django.test import Client
from django.urls import reverse

from apps.billing.models import (
    NativePaymentReceipt,
    NativeStatementImport,
    NativeStatementOriginal,
)
from apps.billing.statement_retention import expiry
from apps.core.models import AuditEvent
from tests.billing.test_fidavista_statement_import import (
    SOURCE,
    context as context,
    statement,
    transaction,
)
from tests.billing.test_native_statement_import import grant, make_document

pytestmark = pytest.mark.django_db


def upload(client, raw, token=None, **extra):
    return client.post(
        reverse("admin_hub:native-statement-import"),
        {
            "intent": "confirm" if token else "preview",
            "source": SOURCE,
            "statement": SimpleUploadedFile("synthetic.xml", raw),
            "preview_token": token or "",
            **extra,
        },
    )


def test_role_and_retention(context, settings, caplog):
    actor, client = grant("bank")
    group, _ = Group.objects.get_or_create(name="TEST Bank Importers")
    # Transaction-based test runs may have flushed migration seed data.
    if not group.permissions.exists():
        from django.contrib.auth.models import Permission

        group.permissions.set(
            Permission.objects.filter(
                codename__in=["import_native_statement", "retain_native_statement"]
            )
        )
    actor.groups.add(group)
    _, legacy = grant("old", "import_native_statement", "view_native_statement_import")
    _, retention_only = grant("retain", "retain_native_statement")
    raw = statement(transaction(), encoding="WINDOWS-1257")
    preview = upload(client, raw)
    assert preview.status_code == 200 and not NativeStatementOriginal.objects.exists()
    token = preview.context["preview"].token
    assert upload(client, raw + b" ", token).status_code == 409
    assert not NativeStatementImport.objects.exists()
    for other in (Client(), legacy, retention_only):
        assert upload(other, raw).status_code in (302, 403)
        assert upload(other, raw, token).status_code in (302, 403)
    assert upload(client, raw, token).status_code == 302
    assert upload(client, raw, token).status_code == 302
    fresh = upload(client, raw).context["preview"].token
    assert upload(client, raw, fresh).status_code == 302
    original = NativeStatementOriginal.objects.get()
    assert raw not in bytes(original.ciphertext)
    path = reverse("admin_hub:native-statement-original", args=[original.pk])
    for other in (Client(), legacy, retention_only):
        assert other.get(path).status_code in (302, 404)
    assert (
        path
        not in legacy.get(reverse("admin_hub:native-statement-import")).content.decode()
    )
    with patch(
        "apps.admin_hub.statement_import_views.AuditEvent.objects.create",
        side_effect=DatabaseError("secret"),
    ):
        failed = client.get(path)
        assert failed.status_code == 500 and b"secret" not in failed.content
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = False
    assert client.get(path).status_code == 404
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    with patch(
        "django.utils.timezone.now",
        return_value=original.expires_at - timedelta(microseconds=1),
    ):
        # Keep login valid without extending statement retention.
        client.force_login(actor)
        response = client.get(path)
        assert response.content == raw
        assert response["Cache-Control"] == "no-store"
        assert response["Content-Disposition"].startswith("attachment")
        call_command("purge_statement_originals")
        assert NativeStatementOriginal.objects.exists()
    audit = AuditEvent.objects.get(action=AuditEvent.Action.NATIVE_STATEMENT_DOWNLOAD)
    assert audit.actor == actor and not audit.metadata
    assert "1200000000000001" not in caplog.text
    with patch("django.utils.timezone.now", return_value=original.expires_at):
        assert client.get(path).status_code == 404
        with (
            patch("django.db.models.query.QuerySet.delete", side_effect=DatabaseError),
            pytest.raises(DatabaseError),
        ):
            call_command("purge_statement_originals")
        assert NativeStatementOriginal.objects.exists()
        call_command("purge_statement_originals")
        call_command("purge_statement_originals")
        assert not NativeStatementOriginal.objects.exists()
        assert (
            NativeStatementImport.objects.count()
            == NativePaymentReceipt.objects.count()
            == 1
        )


def test_expiry_clamps():
    assert expiry(datetime(2026, 8, 31, 23, tzinfo=UTC)) == datetime(
        2027, 2, 28, 23, tzinfo=UTC
    )


def test_storage_failure_and_combined_overpayment(context):
    client = Client()
    client.force_login(context)
    number = make_document().number_display
    raw = statement(
        *(transaction(str(n), "60.00").replace("TEST-W2-001", number) for n in (41, 42))
    )
    preview = upload(client, raw)
    assert preview.content.count(b'name="reviewed"') == 1
    assert all(row.overpayment for row in preview.context["preview"].receipts)
    token = preview.context["preview"].token
    assert upload(client, raw, token).status_code == 422
    with patch(
        "apps.billing.statement_retention.retain", side_effect=OSError("private")
    ):
        failed = upload(client, raw, token, reviewed="yes")
        assert failed.status_code == 500 and b"private" not in failed.content
    assert not NativeStatementImport.objects.exists()
    assert not NativeStatementOriginal.objects.exists()
    assert not NativePaymentReceipt.objects.exists()
    assert upload(client, raw, token, reviewed="yes").status_code == 302
    assert NativeStatementOriginal.objects.count() == 1
    assert NativePaymentReceipt.objects.count() == 2
