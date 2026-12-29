from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from threading import Barrier

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection, connections
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.agreements.models import Agreement
from apps.billing.models import BillingRecord, MembershipPlan, NativeInvoiceDocument
from apps.billing.native_issuance import IneligibleInstallment, validate_record
from apps.core.models import AuditEvent
from apps.members.models import Member, TrainingGroup
from tests.support import make_guardian

PERMISSIONS = {"view_member", "add_billingrecord", "change_billingrecord"}


@pytest.fixture
def renewal_settings(settings, tmp_path):
    settings.LOCAL_BILLING_ENABLED = True
    settings.W2_FINANCIAL_PAUSED = False
    settings.W2_OPERATIONS_READY = True
    settings.AGREEMENT_DOCUMENT_MODE = "local"
    settings.NATIVE_INVOICE_SERIES = "FK-2026"
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path / "private"
    settings.MEDIA_ROOT = tmp_path / "media"
    return settings


@pytest.fixture
def renewal_clients(renewal_settings):
    def make(username, permissions=PERMISSIONS):
        user = get_user_model().objects.create_user(username=username, is_staff=True)
        user.user_permissions.add(*Permission.objects.filter(codename__in=permissions))
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)
        return client, user

    return make


@pytest.fixture
def plans():
    old_plan = MembershipPlan.objects.create(
        name="Iepriekšējā sezona",
        season="2026/2027",
        annual_amount=Decimal("300.00"),
        is_active=True,
    )
    plan = MembershipPlan.objects.create(
        name="Jaunā sezona",
        season="2027/2028",
        annual_amount=Decimal("360.00"),
        installment_count=8,
        first_installment_month=9,
        is_active=True,
    )
    return old_plan, plan


def _member(name, *, guardian=None, group=None, **fields):
    if guardian is None:
        guardian = make_guardian(email=f"{name.lower()}@example.test")
    return Member.objects.create(full_name=name, guardian=guardian, training_group=group, **fields)


def _agreement(member, plan, *, signed=True, day=1, first_month="2026-09"):
    stamp = timezone.make_aware(datetime(2026, 9, day, 9))
    return Agreement.objects.create(
        member=member,
        state=Agreement.State.SIGNED if signed else Agreement.State.SENT,
        generated_at=stamp,
        signed_at=stamp if signed else None,
        billing_plan=plan,
        first_billing_month=first_month,
    )


def _existing_record(member, plan, *, agreement=None, amount="300.00"):
    return BillingRecord.objects.create(
        member=member,
        agreement=agreement,
        plan=plan,
        season=plan.season,
        base_amount=Decimal(amount),
        final_amount=Decimal(amount),
        status=BillingRecord.Status.CONFIRMED,
    )


def _data(plan, *, groups=()):
    return {"plan": plan.pk, "first_month": "2027-09", "groups": [group.pk for group in groups]}


def _preview(client, data):
    url = reverse("admin_hub:season-renewal")
    assert client.get(url).status_code == 200
    headers = {"X-CSRFToken": client.cookies["csrftoken"].value}
    response = client.post(url, {**data, "action": "preview"}, headers=headers)
    assert response.status_code == 200
    return response, headers


def _confirm(client, data, preview, headers):
    return client.post(
        reverse("admin_hub:season-renewal"),
        {**data, "action": "confirm", "token": preview.context["preview"].token},
        headers=headers,
    )


@pytest.mark.django_db
def test_group_preview_prices_and_confirms_only_missing_records(renewal_clients, plans):
    client, user = renewal_clients("renewer")
    old_plan, plan = plans
    target = TrainingGroup.objects.create(name="U10")
    other = TrainingGroup.objects.create(name="U12")
    older = _member("Ārija", guardian=make_guardian(email="siblings@example.test"), group=target)
    younger = _member("Agris", guardian=older.guardian, group=target)
    old_agreement = _agreement(older, old_plan)
    sibling_agreement = _agreement(younger, old_plan, day=2)
    old_record = _existing_record(older, old_plan, agreement=old_agreement)
    excluded = _member("Dana", group=other)
    _agreement(excluded, old_plan)
    stopped = _member("Kārlis", group=target, status=Member.Status.DISCONTINUED)
    _agreement(stopped, old_plan)
    existing = _member("Līga", group=target)
    _agreement(existing, old_plan)
    existing_record = _existing_record(existing, plan, amount="225.00")

    data = _data(plan, groups=[target])
    preview, headers = _preview(client, data)
    body = preview.content.decode()
    assert all(value in body for value in ("Ārija", "Agris", "135", "67"))
    assert "Dana" not in body
    assert BillingRecord.objects.count() == 2

    response = _confirm(client, data, preview, headers)
    assert response.status_code == 302
    assert not NativeInvoiceDocument.objects.exists()
    renewed = {
        record.member_id: record
        for record in BillingRecord.objects.filter(plan=plan).exclude(pk=existing_record.pk)
    }
    assert set(renewed) == {older.pk, younger.pk}
    assert [renewed[member.pk].final_amount for member in [older, younger]] == [
        Decimal("135.00"), Decimal("67.50"),
    ]
    assert renewed[younger.pk].sibling_discount_percent_applied == Decimal("50.00")
    for member, evidence in [(older, old_agreement), (younger, sibling_agreement)]:
        record = renewed[member.pk]
        assert record.status == BillingRecord.Status.CONFIRMED
        assert record.agreement_id == evidence.pk
        assert record.first_billing_month == "2027-09"
        assert record.scheduled_installment_count == 3
        assert validate_record(record).pk == evidence.pk

    old_record.refresh_from_db()
    old_agreement.refresh_from_db()
    existing_record.refresh_from_db()
    assert old_record.final_amount == Decimal("300.00")
    assert old_agreement.billing_plan_id == old_plan.pk
    assert existing_record.final_amount == Decimal("225.00")
    assert AuditEvent.objects.filter(
        actor=user, action=AuditEvent.Action.BILLING_RECORD_CONFIRMED
    ).count() == 2

    assert _confirm(client, data, preview, headers).status_code in {302, 409}
    assert BillingRecord.objects.count() == 4
    assert AuditEvent.objects.filter(
        actor=user, action=AuditEvent.Action.BILLING_RECORD_CONFIRMED
    ).count() == 2


@pytest.mark.django_db
def test_unsigned_agreement_renewal_requires_separate_approval_to_issue(renewal_clients, plans):
    client, _ = renewal_clients("renewer")
    _, plan = plans
    member = _member("Gunta")
    agreement = _agreement(member, plan, signed=False, first_month="2027-09")
    data = _data(plan)

    preview, headers = _preview(client, data)
    assert _confirm(client, data, preview, headers).status_code == 302
    record = BillingRecord.objects.get(member=member, plan=plan)
    assert record.status == BillingRecord.Status.CONFIRMED
    agreement.refresh_from_db()
    assert agreement.state == Agreement.State.SENT
    assert agreement.signed_at is None
    with pytest.raises(IneligibleInstallment):
        validate_record(record)
    assert not NativeInvoiceDocument.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("change", ["price", "roster", "existing_record"])
def test_stale_preview_refuses_entire_batch(renewal_clients, plans, change):
    client, _ = renewal_clients("renewer")
    old_plan, plan = plans
    group = TrainingGroup.objects.create(name="U10")
    first = _member("Dace", group=group)
    second = _member("Elza", group=group)
    for member in [first, second]:
        _agreement(member, old_plan)
    data = _data(plan, groups=[group])

    preview, headers = _preview(client, data)
    if change == "price":
        MembershipPlan.objects.filter(pk=plan.pk).update(annual_amount=Decimal("580.00"))
    elif change == "roster":
        Member.objects.filter(pk=second.pk).update(training_group=None)
    else:
        _existing_record(second, plan)
    before = list(BillingRecord.objects.values_list("pk", "final_amount", "status"))
    assert _confirm(client, data, preview, headers).status_code == 409
    assert list(BillingRecord.objects.values_list("pk", "final_amount", "status")) == before


@pytest.mark.django_db
def test_confirm_requires_current_permissions_even_with_valid_csrf(renewal_clients, plans):
    client, user = renewal_clients("renewer")
    old_plan, plan = plans
    member = _member("Dace")
    _agreement(member, old_plan)
    data = _data(plan)
    preview, headers = _preview(client, data)
    user.user_permissions.remove(Permission.objects.get(codename="change_billingrecord"))

    assert _confirm(client, data, preview, headers).status_code == 403
    assert not BillingRecord.objects.exists()


@pytest.mark.django_db
def test_financial_pause_after_preview_blocks_confirmation(renewal_clients, renewal_settings, plans):
    client, _ = renewal_clients("renewer")
    old_plan, plan = plans
    member = _member("Dace")
    _agreement(member, old_plan)
    data = _data(plan)
    preview, headers = _preview(client, data)
    renewal_settings.W2_FINANCIAL_PAUSED = True

    assert _confirm(client, data, preview, headers).status_code in {403, 409}
    assert not BillingRecord.objects.exists()


@pytest.mark.django_db(transaction=True)
def test_simultaneous_confirmations_create_only_one_batch(renewal_clients, plans):
    if connection.vendor != "postgresql":
        pytest.skip("Concurrent renewal confirmation requires PostgreSQL row locks.")

    old_plan, plan = plans
    member = _member("Astra")
    _agreement(member, old_plan)
    data = _data(plan)
    first, _ = renewal_clients("first")
    second, _ = renewal_clients("second")
    first_preview, first_headers = _preview(first, data)
    second_preview, second_headers = _preview(second, data)
    start = Barrier(2)

    def confirm(client, preview, headers):
        try:
            start.wait(timeout=10)
            return _confirm(client, data, preview, headers).status_code
        finally:
            connections.close_all()

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(confirm, first, first_preview, first_headers)
        b = pool.submit(confirm, second, second_preview, second_headers)
        assert sorted([a.result(timeout=30), b.result(timeout=30)]) == [302, 409]

    assert BillingRecord.objects.filter(plan=plan, status=BillingRecord.Status.CONFIRMED).count() == 1
    assert not NativeInvoiceDocument.objects.exists()


@pytest.mark.django_db
def test_missing_confirmation_audit_rolls_back_whole_batch(renewal_clients, plans, monkeypatch):
    from apps.billing import renewal

    client, _ = renewal_clients("audited")
    old, plan = plans
    for name in ("First", "Second"):
        _agreement(_member(name), old)
    data = _data(plan)
    preview, headers = _preview(client, data)
    original = renewal.record_audit_event
    calls = []

    def fail_second(**kwargs):
        calls.append(kwargs["action"])
        return original(**kwargs) if len(calls) == 1 else None

    monkeypatch.setattr(renewal, "record_audit_event", fail_second)
    assert _confirm(client, data, preview, headers).status_code == 409
    assert len(calls) == 2
    assert not BillingRecord.objects.exists()
    assert not AuditEvent.objects.filter(action=AuditEvent.Action.BILLING_RECORD_RENEWED).exists()


@pytest.mark.django_db
def test_legacy_schedule_crossing_year_stays_billable(renewal_clients, plans):
    from datetime import date

    from apps.billing.native_issuance import InstallmentEligibility

    client, _ = renewal_clients("overlap")
    old, plan = plans
    old.installment_count = 10
    old.save()
    member = _member("Legacy")
    agreement = _agreement(member, old)
    prior = _existing_record(member, old, agreement=agreement)
    prior.first_billing_month = "2026-09"
    prior.save()
    other = _member("Other")
    _agreement(other, old)
    data = {**_data(plan), "first_month": "2027-01"}

    def january_price():
        return InstallmentEligibility(prior, date(2027, 1, 1)).eligible_amount("2027-01")

    assert january_price() == Decimal("30.00")
    preview, headers = _preview(client, data)
    assert preview.context["preview"].count == 1
    assert _confirm(client, data, preview, headers).status_code == 302
    assert list(plan.billing_records.values_list("member_id", flat=True)) == [other.pk]
    assert january_price() == Decimal("30.00")


@pytest.mark.django_db
def test_malformed_prior_terms_skip_only_affected_member(renewal_clients, plans):
    client, _ = renewal_clients("malformed")
    old, plan = plans
    _agreement(_member("Damaged"), old, first_month="invalid")
    valid = _member("Valid")
    _agreement(valid, old)
    data = _data(plan)
    preview, headers = _preview(client, data)
    assert preview.context["preview"].count == 1
    assert _confirm(client, data, preview, headers).status_code == 302
    assert list(plan.billing_records.values_list("member_id", flat=True)) == [valid.pk]
