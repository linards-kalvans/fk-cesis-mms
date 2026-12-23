from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse


@pytest.fixture
def staff(settings, db):
    settings.W2_NATIVE_ONLY = True
    settings.NATIVE_INVOICE_SERIES = "TEST-DEV"
    return get_user_model().objects.create_user(
        username="w2-issuer", email="issuer@mms.invalid", is_staff=True
    )


def provision(user, *codes, apply=False):
    stdout = StringIO()
    args = [user.username, *codes]
    if apply:
        args.append("--apply")
    call_command("provision_w2_dev_staff", *args, stdout=stdout)
    return stdout.getvalue()


def test_dry_run_and_explicit_additive_grants(staff):
    code = "issue_native_invoice"
    other = get_user_model().objects.create_user(
        username="w2-observer", email="observer@mms.invalid", is_staff=True
    )
    assert "Dry run" in provision(staff, code)
    assert not staff.user_permissions.exists()
    assert "Applied 1" in provision(staff, code, apply=True)
    assert "Applied 0" in provision(staff, code, apply=True)
    assert "Applied 1" in provision(staff, "correct_native_invoice", apply=True)
    assert set(staff.user_permissions.values_list("codename", flat=True)) == {
        code,
        "correct_native_invoice",
    }
    assert not staff.groups.exists()
    assert not other.user_permissions.exists()
    assert not Group.objects.get(name="TEST Bank Importers").user_set.exists()
    assert not get_user_model().objects.get(pk=staff.pk).is_superuser


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("email", "person@example.com"),
        ("email", "person@mms..invalid"),
        ("is_active", False),
        ("is_staff", False),
        ("is_superuser", True),
    ],
)
def test_refuses_ineligible_users(staff, field, value):
    setattr(staff, field, value)
    staff.save(update_fields=[field])
    with pytest.raises(CommandError, match="active synthetic staff"):
        provision(staff, "issue_native_invoice", apply=True)
    assert not staff.user_permissions.exists()


def test_refuses_legacy_mode_and_permissions_outside_matrix(staff, settings):
    with pytest.raises(CommandError, match="permission"):
        provision(staff, "issue_native_invoice", "change_billingrecord", apply=True)
    assert not staff.user_permissions.exists()
    settings.W2_NATIVE_ONLY = False
    with pytest.raises(CommandError, match="native-only"):
        provision(staff, "issue_native_invoice", apply=True)
    assert not staff.user_permissions.exists()


def test_missing_permissions_leave_all_requested_grants_unapplied(staff):
    Permission.objects.get(content_type__app_label="billing", codename="correct_native_invoice").delete()
    with pytest.raises(CommandError, match="missing or ambiguous"):
        provision(staff, "issue_native_invoice", "correct_native_invoice", apply=True)
    assert not staff.user_permissions.exists()


def test_issuance_surface_uses_grant_and_staff_status(staff, client):
    list_url = reverse("admin_hub:invoices")
    batch_url = reverse("admin_hub:native-batch-preview")
    client.force_login(staff)
    assert client.get(list_url).status_code == 403
    assert client.get(batch_url).status_code == 404
    assert batch_url.encode() not in client.get(reverse("admin_hub:queue")).content

    provision(staff, "issue_native_invoice", apply=True)
    response = client.get(list_url)
    assert response.status_code == 200
    assert batch_url.encode() in response.content
    assert client.get(batch_url).status_code == 200

    staff.is_staff = False
    staff.save(update_fields=["is_staff"])
    assert client.get(list_url).status_code == 302
    assert client.get(batch_url).status_code == 302


def test_statement_import_requires_both_grants(staff, client, settings):
    settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {"bank": "Synthetic bank"}
    settings.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS = {"bank": "TEST-ACCOUNT"}
    client.force_login(staff)
    url = reverse("admin_hub:native-statement-import")
    hub = reverse("admin_hub:queue")
    assert client.get(url).status_code == 404
    assert client.post(url).status_code == 403
    provision(staff, "import_native_statement", apply=True)
    assert client.get(url).status_code == 404
    assert client.post(url).status_code == 403
    assert url.encode() not in client.get(hub).content
    provision(staff, "retain_native_statement", apply=True)
    assert client.get(url).status_code == 200
    assert url.encode() in client.get(hub).content


def test_provisioned_permissions_match_service_boundaries(staff):
    from apps.billing import (
        native_corrections,
        native_delivery,
        native_financial_register,
        native_issuance,
        native_reconciliation,
        native_statement_import,
    )

    checks = {
        "issue": native_issuance.user_can_issue,
        "correct": native_corrections.user_can_correct,
        "deliver": native_delivery.user_can_deliver,
        "recover": native_delivery.user_can_recover,
        "reconcile": native_reconciliation.user_can_read,
        "record": native_reconciliation.user_can_record,
        "allocate": native_reconciliation.user_can_allocate,
        "reverse": native_reconciliation.user_can_reverse,
        "register": native_financial_register.user_can_view,
        "export": native_financial_register.user_can_export,
        "statements": native_statement_import.user_can_view,
        "details": native_statement_import.user_can_view_bank_details,
        "import": native_statement_import.user_can_import,
    }
    for grants, expected in (
        (("issue_native_invoice",), {"issue"}),
        (("correct_native_invoice",), {"correct"}),
        (("deliver_native_invoice",), {"deliver"}),
        (("recover_native_invoice_delivery",), {"recover"}),
        (("view_nativepaymentreceipt",), {"reconcile"}),
        (("record_native_payment_receipt",), {"record", "reconcile"}),
        (("allocate_native_payment_receipt",), {"allocate", "reconcile"}),
        (("reverse_native_payment_allocation",), {"reverse", "reconcile"}),
        (("view_native_financial_register",), {"register"}),
        (("export_native_financial_register",), {"export"}),
        (("view_native_statement_import",), {"statements"}),
        (("view_native_statement_bank_details",), {"details"}),
        (("import_native_statement",), set()),
        (("retain_native_statement",), set()),
        (("import_native_statement", "retain_native_statement"), {"import"}),
    ):
        staff.user_permissions.clear()
        provision(staff, *grants, apply=True)
        actor = get_user_model().objects.get(pk=staff.pk)
        assert {operation for operation, can in checks.items() if can(actor)} == expected
        actor.is_staff = False
        assert not any(can(actor) for can in checks.values())
        actor.is_staff = True
        actor.is_active = False
        assert not any(can(actor) for can in checks.values())
