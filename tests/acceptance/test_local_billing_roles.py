"""LB06 permission checks against real Hub routes on an isolated local ledger."""

from datetime import date

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse

from apps.billing import native_reconciliation as ledger
from apps.billing import native_statement_import as bank
from apps.billing.models import (
    NativeInvoiceDocument,
    NativePaymentAllocation,
    NativePaymentReceipt,
    NativeStatementImport,
    NativeStatementOriginal,
)
from apps.core.models import AuditEvent
from tests.billing.test_fidavista_statement_import import statement, transaction
from tests.billing.test_local_reconciliation import LOCAL_ACCOUNT, LOCAL_BANK
from tests.billing.test_native_issuance import (
    frozen,
    issue,
    native_settings as native_settings,
    scenario as scenario,
)

SERIES = "LB-QA"
VALUE_DATE = date(2026, 5, 8)
REGISTER_QUERY = {"start": "2026-05-01", "end": "2026-05-31"}


def hub(name, **kwargs):
    return reverse(f"admin_hub:{name}", kwargs=kwargs)


@pytest.fixture
def local_ledger(settings, scenario, admin_user):
    settings.LOCAL_BILLING_ENABLED = True
    settings.LOCAL_BILLING_IBAN = LOCAL_ACCOUNT
    settings.NATIVE_INVOICE_SERIES = SERIES
    settings.W2_NATIVE_ONLY = True
    settings.W2_OPERATIONS_READY = True
    settings.W2_ISSUANCE_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    settings.NATIVE_INVOICE_TEST_REGISTER_ENABLED = True
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {LOCAL_BANK: "Swedbank"}
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {LOCAL_BANK: LOCAL_ACCOUNT}
    settings.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS = {LOCAL_BANK: "3a" * 32}
    with frozen("2026-05-08T12:00:00"):
        document, created = issue(scenario, series=SERIES, actor=admin_user)
        assert created
        data = statement(transaction(), account=LOCAL_ACCOUNT)
        preview = bank.preview_statement(actor=admin_user, source=LOCAL_BANK, raw=data)
        imported = bank.confirm_statement(data=data, actor=admin_user, token=preview.token)
    receipt = NativePaymentReceipt.objects.get(source=LOCAL_BANK)
    original = NativeStatementOriginal.objects.get(statement_id=imported.import_pk)
    return document, receipt, original, data


@pytest.fixture
def staff_session(admin_client):
    # Reuse an issued CSRF cookie with each synthetic session. Per-session
    # authentication remains independent and middleware checks stay enabled.
    response = admin_client.get(hub("native-batch-preview"))
    assert response.status_code == 200
    cookie = admin_client.cookies["csrftoken"].value

    def authenticate(name, *codenames):
        user = get_user_model().objects.create_user(
            username=f"lb06-{name}", email=f"lb06-{name}@example.invalid", is_staff=True
        )
        permissions = Permission.objects.filter(
            content_type__app_label="billing", codename__in=codenames
        )
        assert set(permissions.values_list("codename", flat=True)) == set(codenames)
        user.user_permissions.set(permissions)
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)
        client.cookies["csrftoken"] = cookie
        client.defaults["HTTP_X_CSRFTOKEN"] = cookie
        return client

    return authenticate


def test_lb06_register_viewer_cannot_export(local_ledger, staff_session):
    register_url = hub("native-register")
    export_url = hub("native-register-export")
    viewer = staff_session("register-viewer", "view_native_financial_register")
    exporter = staff_session("exporter", "export_native_financial_register")
    with frozen("2026-05-08T12:00:00"):
        page = viewer.get(register_url, REGISTER_QUERY)
        assert page.status_code == 200
        assert export_url.encode() not in page.content
        assert viewer.get(export_url, REGISTER_QUERY).status_code == 404
        assert not AuditEvent.objects.filter(
            action=AuditEvent.Action.NATIVE_FINANCIAL_REGISTER_EXPORTED
        ).exists()
        export = exporter.get(export_url, REGISTER_QUERY)
        assert export.status_code == 200
        assert export.headers["Content-Type"].startswith("text/csv")
        assert exporter.get(register_url, REGISTER_QUERY).status_code == 404
        invalid = exporter.get(export_url, {"start": "invalid"}, HTTP_ACCEPT="text/html")
        assert invalid.status_code == 400
        assert register_url.encode() not in invalid.content
        assert f'href="{hub("queue")}">Atgriezties pie pieteikumiem'.encode() in invalid.content


def test_lb06_statement_permissions_cover_originals_and_posts(local_ledger, staff_session, admin_user):
    _, _, original, original_data = local_ledger
    import_url = hub("native-statement-import")
    original_url = hub("native-statement-original", pk=original.pk)
    plain = staff_session("no-bank")
    viewer = staff_session("statement-viewer", "view_native_statement_import")
    import_only = staff_session("import-only", "import_native_statement")
    retention_only = staff_session("retention-only", "retain_native_statement")
    importer = staff_session("importer", "import_native_statement", "retain_native_statement")

    with frozen("2026-05-08T12:00:00"):
        for session in (plain, import_only, retention_only):
            assert session.get(import_url).status_code == 404
        page = viewer.get(import_url)
        assert page.status_code == 200
        assert b'id="d7-statement"' not in page.content
        assert original_url.encode() not in page.content
        assert LOCAL_ACCOUNT.encode() not in page.content
        importer_page = importer.get(import_url)
        assert importer_page.status_code == 200
        assert b'id="d7-statement"' in importer_page.content
        assert original_url.encode() in importer_page.content

        new_data = statement(transaction(reference="1200000000000002"), account=LOCAL_ACCOUNT)
        preview = bank.preview_statement(actor=admin_user, source=LOCAL_BANK, raw=new_data)
        for session in (plain, viewer, import_only, retention_only):
            assert session.get(original_url).status_code == 404
            for intent in ("preview", "confirm"):
                reply = session.post(import_url, {
                    "source": LOCAL_BANK,
                    "intent": intent,
                    "statement": SimpleUploadedFile("synthetic.xml", new_data, "application/xml"),
                    "preview_token": preview.token,
                })
                assert reply.status_code == 403
        assert not AuditEvent.objects.filter(action=AuditEvent.Action.NATIVE_STATEMENT_DOWNLOAD).exists()
        assert importer.get(original_url).content == original_data

    assert NativeStatementImport.objects.count() == 1
    assert NativeStatementOriginal.objects.count() == 1
    assert NativePaymentReceipt.objects.count() == 1


def test_lb06_read_only_staff_cannot_issue_or_allocate(local_ledger, staff_session, admin_client, admin_user):
    document, receipt, _, _ = local_ledger
    viewer = staff_session("receipt-viewer", "view_nativepaymentreceipt")
    receipt_url = hub("native-reconciliation")
    preview_url = hub("native-batch-preview")
    confirm_url = hub("native-batch-confirm")

    with frozen("2026-05-08T12:00:00"):
        page = viewer.get(receipt_url, {"receipt": receipt.pk})
        assert page.status_code == 200
        assert page.context["receipt"] == receipt
        assert b'data-d5-form="allocate">' not in page.content
        assert b'data-d5-form="record">' not in page.content
        assert viewer.get(preview_url).status_code == 404

        issue_preview = admin_client.get(
            preview_url, {"month": "2026-06", "records": [document.billing_record_id]},
        )
        assert issue_preview.status_code == 200
        assert issue_preview.context["preview"].issuable_count == 1
        assert issue_preview.context["preview_token"]
        denied_issue = viewer.post(confirm_url, {"preview_token": issue_preview.context["preview_token"]})
        assert denied_issue.status_code == 404
        individual_args = [document.billing_record_id]
        individual_preview = reverse("billing:native-preview", args=individual_args)
        individual_confirm = reverse("billing:native-confirm", args=individual_args)
        selection = admin_client.get(individual_preview, {"month": "2026-06"})
        assert selection.status_code == 200 and selection.context["preview_token"]
        assert viewer.get(individual_preview, {"month": "2026-06"}).status_code == 404
        assert viewer.post(individual_confirm, {
            "preview_token": selection.context["preview_token"],
        }).status_code == 404

        authorized = admin_client.get(receipt_url, {"receipt": receipt.pk})
        direct_token = authorized.context["allocation_token"]
        assert direct_token
        for intent in ("allocate", "quick_allocate"):
            denied = viewer.post(receipt_url, {
                "intent": intent, "receipt": receipt.pk, "document": document.pk,
                "amount": "20", "allocation_token": direct_token,
            })
            assert denied.status_code == 404
            assert b"CSRF" not in denied.content

        allocation = ledger.preview_allocation(
            actor=admin_user, receipt_id=str(receipt.pk),
            documents=[str(document.pk)], amounts=["20"],
        )
        for intent in ("preview_allocate", "confirm_allocate"):
            denied = viewer.post(receipt_url, {
                "intent": intent, "receipt": receipt.pk, "document": document.pk,
                "amount": "20", "preview_token": allocation.token, "operation_id": allocation.operation_id,
            })
            assert denied.status_code == 403
            assert b"CSRF" not in denied.content

    assert NativeInvoiceDocument.objects.count() == 1
    assert NativePaymentReceipt.objects.filter(pk=receipt.pk, amount="20.00", value_date=VALUE_DATE).exists()
    assert not NativePaymentAllocation.objects.exists()
