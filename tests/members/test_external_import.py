from dataclasses import replace
from unittest.mock import patch

import pytest

from apps.billing.models import BillingRecord, MembershipPlan
from apps.members.external_import import confirm_import, preview_import
from apps.members.import_csv import parse_import_csv
from apps.members.models import ExternalMembership, Member

pytestmark = pytest.mark.django_db


@pytest.fixture
def batch(settings, admin_user):
    settings.LOCAL_BILLING_ENABLED = True
    plan = MembershipPlan.objects.create(
        name="Plan",
        season="2027/2028",
        is_active=True,
        installment_count=10,
        annual_amount=450,
        skip_months="7,12",
    )
    rows = parse_import_csv(
        b"member_name,member_personal_id,guardian_name,guardian_email\n"
        b"Test Child,01010012341,Test Adult,one@example.invalid\n"
        b"Other Child,01010012342,Test Adult,one@example.invalid\n"
    )
    return rows, dict(plan=plan, first_month="2027-01", group=None)


def commit(rows, options, user, preview):
    return confirm_import(
        rows,
        **options,
        actor=user,
        fingerprint=preview.fingerprint,
        recipients_confirmed=True,
        agreements_confirmed=True,
    )


def test_one_family_replay(batch, admin_user, mailoutbox):
    rows, options = batch
    result = preview_import(rows, **options)
    assert result.valid and result.total == 67.5
    assert commit(rows, options, admin_user, result) == 2
    assert Member.objects.values("guardian").distinct().count() == 1
    assert (
        ExternalMembership.objects.filter(
            confirmed_by=admin_user, billing_record__isnull=False
        ).count()
        == 2
    )
    assert not mailoutbox
    with pytest.raises(ValueError):
        commit(rows, options, admin_user, result)
    assert BillingRecord.objects.count() == 2


def test_stale_and_conflicting_import(batch, admin_user):
    rows, options = batch
    assert not preview_import([rows[0], rows[0]], **options).valid
    assert not preview_import(
        [rows[0], replace(rows[1], guardian_name="Different Adult")], **options
    ).valid
    result = preview_import(rows, **options)
    MembershipPlan.objects.update(annual_amount=500)
    with pytest.raises(ValueError):
        commit(rows, options, admin_user, result)
    assert not Member.objects.exists()


def test_rollback(batch, admin_user):
    rows, options = batch
    result = preview_import(rows, **options)
    with patch(
        "apps.members.external_import.create_external_billing", side_effect=ValueError
    ):
        with pytest.raises(ValueError):
            commit(rows, options, admin_user, result)
    assert not Member.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_concurrent_replay(batch, admin_user):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connection, connections

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL transaction locks")
    rows, options = batch
    result = preview_import(rows, **options)
    ready = Barrier(2)

    def import_batch():
        try:
            ready.wait(timeout=10)
            return commit(rows, options, admin_user, result)
        except ValueError:
            return 0
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(import_batch) for _ in range(2)]
        assert sorted(f.result(timeout=20) for f in futures) == [0, 2]
    assert Member.objects.count() == BillingRecord.objects.count() == 2


def test_reuse_empty_guardian_without_replacing_existing_details(batch, admin_user):
    from apps.accounts.models import ParentAccount
    from apps.members.models import Guardian

    rows, options = batch
    rows = [replace(rows[0], guardian_phone="+37120000001")]
    account = ParentAccount.objects.create(email=rows[0].guardian_email)
    guardian = Guardian.objects.create(parent_account=account)
    preview = preview_import(rows, **options)
    assert preview.valid and preview.lines[0].existing_guardian
    commit(rows, options, admin_user, preview)
    imported = Member.objects.get()
    assert imported.guardian_id == guardian.pk
    assert imported.guardian.display_name == rows[0].guardian_name
    assert imported.guardian.phone == rows[0].guardian_phone
    conflict = replace(
        rows[0], member_personal_id="010100-12343", guardian_name="Different"
    )
    assert not preview_import([conflict], **options).valid


def test_import_status_in_member_admin(batch, admin_user, admin_client):
    from django.urls import reverse

    rows, options = batch
    commit(rows, options, admin_user, preview_import(rows, **options))
    url = reverse("admin:members_member_changelist")
    response = admin_client.get(url, {"external_agreement": "active"})
    assert response.status_code == 200
    assert response.content.decode().count("Importēts · ārējais līgums") == 2


def test_imported_payment_survives_registration_and_signature(
    batch, admin_user, settings, tmp_path
):
    from django.core.files.uploadedfile import SimpleUploadedFile
    from apps.agreements.services import (
        get_current_agreement,
        mark_agreement_signed,
        upload_signed_artifact,
    )
    from apps.billing import native_reconciliation as ledger
    from apps.billing.models import NativeInvoiceDocument
    from apps.billing.native_balances import with_balances
    from apps.registrations.models import RegistrationApplication
    from apps.registrations.services import approve_application
    from tests.agreements.test_local_lifecycle import PDF, _ready_document
    from tests.billing.test_native_delivery import consume_verification_code
    from tests.billing.test_native_issuance import frozen, issue

    settings.AGREEMENT_DOCUMENT_MODE = "local"
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path
    settings.NATIVE_INVOICE_SERIES = "FKC"
    settings.LOCAL_BILLING_IBAN = "LV66BANK0000000000000"
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED = True
    settings.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES = {"local:manual": "Manual"}
    rows, options = batch
    commit(rows, options, admin_user, preview_import(rows, **options))
    record = BillingRecord.objects.order_by("pk").last()
    member = record.member
    with frozen("2027-01-15T12:00:00"):
        invoice, created = issue(
            record, month="2027-01", series="FKC", actor=admin_user
        )
        assert created and invoice.amount == 22.5
        receipt = ledger.record_receipt(
            actor=admin_user,
            source="local:manual",
            reference="M-2027-001",
            amount="5.00",
            currency="EUR",
            value_date="2027-01-14",
        )
        allocation = dict(
            actor=admin_user,
            receipt_id=str(receipt.pk),
            documents=[str(invoice.pk)],
            amounts=["5"],
        )
        preview = ledger.preview_allocation(**allocation)
        ledger.confirm_allocation(
            **allocation, token=preview.token, operation_id=preview.operation_id
        )
        consume_verification_code(member.guardian.email)
        application = RegistrationApplication.objects.create(
            parent_account=member.guardian.parent_account,
            guardian=member.guardian,
            member_personal_id=member.personal_id,
            member_full_name=member.full_name,
            status=RegistrationApplication.Status.SUBMITTED,
        )
        approve_application(application, admin_user, existing_member_id=member.pk)
        agreement = get_current_agreement(member)
        _ready_document(agreement)
        upload_signed_artifact(
            agreement,
            SimpleUploadedFile("signed.pdf", PDF, content_type="application/pdf"),
            admin_user,
        )
        mark_agreement_signed(agreement, admin_user)
        current = with_balances(NativeInvoiceDocument.objects.all()).get(pk=invoice.pk)
        assert current.balance == 17.5
        assert bytes(current.pdf_bytes) == bytes(invoice.pdf_bytes)
        assert BillingRecord.objects.get(member=member).agreement_id == agreement.pk
        assert current.billing_record.sibling_discount_percent_applied == 50
        assert Member.objects.count() == 2


@pytest.mark.django_db(transaction=True)
def test_import_and_public_approval_share_identity_lock(batch, admin_user):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from django.db import connection, connections

    from apps.accounts.models import ParentAccount
    from apps.members.models import Guardian
    from apps.registrations.models import RegistrationApplication
    from apps.registrations.services import approve_application
    from tests.billing.test_native_delivery import consume_verification_code

    if connection.vendor != "postgresql":
        pytest.skip("PostgreSQL transaction locks")
    rows, options = batch
    rows = rows[:1]
    row = rows[0]
    account = ParentAccount.objects.create(email=row.guardian_email)
    consume_verification_code(account.email)
    guardian = Guardian.objects.create(
        parent_account=account, first_name="Test", family_name="Adult"
    )
    application = RegistrationApplication.objects.create(
        parent_account=account,
        guardian=guardian,
        status=RegistrationApplication.Status.SUBMITTED,
        member_full_name=row.member_name,
        member_personal_id=row.member_personal_id.replace("-", ""),
    )
    preview = preview_import(rows, **options)
    assert preview.valid
    ready = Barrier(2)

    def compete(action):
        try:
            ready.wait(timeout=10)
            action()
            return True
        except ValueError:
            return False
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        approval = pool.submit(
            compete, lambda: approve_application(application, admin_user)
        )
        imported = pool.submit(
            compete, lambda: commit(rows, options, admin_user, preview)
        )
        assert approval.result(timeout=30) != imported.result(timeout=30)
    assert Member.objects.count() == 1
    assert ExternalMembership.objects.exists() == imported.result()
    application.refresh_from_db()
    assert bool(application.approved_member_id) == approval.result()
