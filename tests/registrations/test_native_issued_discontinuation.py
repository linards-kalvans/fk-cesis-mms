"""Focused regression: native-issued installment targets in legacy discontinuation."""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse
from django.utils import timezone

from tests.support import make_guardian

pytestmark = pytest.mark.django_db


@pytest.fixture
def native_target(db):
    from apps.agreements.models import Agreement
    from apps.billing.models import (
        BillingInvoice,
        BillingRecord,
        MembershipPlan,
        NativeInvoiceDocument,
    )
    from apps.members.models import Member
    from apps.registrations.models import RegistrationApplication

    guardian = make_guardian(
        full_name="Native Test Parent", email="native-target@example.invalid"
    )
    member = Member.objects.create(full_name="Native Test Child", guardian=guardian)
    plan = MembershipPlan.objects.create(
        name="Native Target Plan",
        season="2026/2027",
        annual_amount=Decimal("300.00"),
        installment_count=1,
        is_active=True,
    )
    agreement = Agreement.objects.create(
        member=member,
        state=Agreement.State.SIGNED,
        signed_at=timezone.now(),
        is_current=True,
        billing_plan=plan,
        first_billing_month="2026-09",
        generated_at=timezone.now(),
        agreement_number="FKC-2026-991",
    )
    record = BillingRecord.objects.create(
        member=member,
        plan=plan,
        agreement=agreement,
        season=plan.season,
        base_amount=Decimal("300.00"),
        final_amount=Decimal("300.00"),
        payment_mode=BillingRecord.PaymentMode.INSTALLMENTS,
        status=BillingRecord.Status.CONFIRMED,
        first_billing_month="2026-09",
        scheduled_installment_count=1,
    )
    invoice = BillingInvoice.objects.create(
        billing_record=record,
        sequence=1,
        due_date=date(2026, 9, 20),
        covered_month=date(2026, 9, 1),
        amount=Decimal("300.00"),
    )
    pdf = b"%PDF-1.4\nsynthetic native target\n%%EOF\n"
    NativeInvoiceDocument.objects.create(
        billing_record=record,
        series="TEST-W2",
        number=1,
        covered_month="2026-09",
        issue_date=date(2026, 9, 1),
        due_date=date(2026, 9, 20),
        amount=Decimal("300.00"),
        currency="EUR",
        member_name=member.full_name,
        guardian_name=guardian.display_name,
        plan_name=plan.name,
        season=plan.season,
        pdf_bytes=pdf,
        file_size=len(pdf),
        sha256=hashlib.sha256(pdf).hexdigest(),
    )
    application = RegistrationApplication.objects.create(
        approved_member=member,
        status=RegistrationApplication.Status.APPROVED,
    )
    return {
        "guardian": guardian,
        "member": member,
        "agreement": agreement,
        "record": record,
        "invoice": invoice,
        "application": application,
    }


def _assert_no_side_effects(target):
    from apps.agreements.models import Agreement, AgreementLifecycleEvent
    from apps.billing.models import BillingAdjustment, NativeInvoiceCorrection
    from apps.members.models import Member

    target["invoice"].refresh_from_db()
    target["agreement"].refresh_from_db()
    target["member"].refresh_from_db()
    assert target["invoice"].cancelled_at is None
    assert target["agreement"].state == Agreement.State.SIGNED
    assert target["member"].status == Member.Status.ACTIVE
    assert not AgreementLifecycleEvent.objects.filter(
        agreement=target["agreement"], event_type="discontinued"
    ).exists()
    assert not BillingAdjustment.objects.filter(
        billing_record__member=target["member"]
    ).exists()
    assert not NativeInvoiceCorrection.objects.filter(
        billing_record=target["record"]
    ).exists()


def test_native_issued_candidate_is_unselectable_with_latvian_reason(native_target):
    from apps.registrations.admin_panels import discontinuation_candidates

    candidates = discontinuation_candidates(native_target["member"])
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.native_issued is True
    assert candidate.selectable is False
    assert "TEST rēķins" in candidate.selectable_reason
    assert "korekcij" in candidate.selectable_reason
    assert "TEST rēķins" in candidate.proposed_action


def test_choosers_disable_native_issued_installment(
    native_target, staff_client
):
    application = native_target["application"]
    invoice = native_target["invoice"]
    pages = [
        reverse(
            "admin:registrations_registrationapplication_change",
            args=[application.pk],
        ),
        reverse("admin_hub:agreement", args=[application.pk]),
        reverse(
            "admin:members_guardian_family_hub",
            args=[native_target["guardian"].pk],
        ),
    ]
    for url in pages:
        response = staff_client.get(url)
        assert response.status_code == 200
        html = response.content.decode()
        assert "Nevar atlasīt" in html
        assert "TEST rēķins" in html and "korekcij" in html
        assert f'name="selected_invoices" value="{invoice.pk}"' not in html


def test_registration_admin_post_with_native_target_refuses_without_500(
    native_target, staff_client
):
    from apps.core.models import AuditEvent

    before_audit = AuditEvent.objects.count()
    url = reverse(
        "admin:registrations_registrationapplication_review-action",
        args=[native_target["application"].pk],
    )
    response = staff_client.post(
        url,
        {
            "action": "discontinue_member",
            "effective_date": "2026-10-01",
            "reason": "Synthetic discontinuation",
            "selected_invoices": [str(native_target["invoice"].pk)],
        },
        follow=True,
    )
    assert response.status_code == 200
    assert "TEST rēķins" in response.content.decode()
    assert "korekcij" in response.content.decode()
    _assert_no_side_effects(native_target)
    assert AuditEvent.objects.count() == before_audit


def test_member_admin_post_with_native_target_refuses_without_500(
    native_target, staff_client
):
    from apps.core.models import AuditEvent

    before_audit = AuditEvent.objects.count()
    url = reverse(
        "admin:members_guardian_family_hub_action",
        args=[native_target["guardian"].pk],
    )
    response = staff_client.post(
        url,
        {
            "action": "discontinue_member",
            "agreement_id": native_target["agreement"].pk,
            "effective_date": "2026-10-01",
            "reason": "Synthetic discontinuation",
            "selected_invoices": [str(native_target["invoice"].pk)],
        },
        follow=True,
    )
    assert response.status_code == 200
    assert "TEST rēķins" in response.content.decode()
    assert "korekcij" in response.content.decode()
    _assert_no_side_effects(native_target)
    assert AuditEvent.objects.count() == before_audit


def test_local_termination_hides_legacy_choosers(native_target, staff_client, settings):
    settings.LOCAL_BILLING_ENABLED = True
    settings.NATIVE_INVOICE_SERIES = "FKC"
    app_pk = native_target["application"].pk
    for page in (
        reverse("admin:registrations_registrationapplication_change", args=[app_pk]),
        reverse("admin_hub:agreement", args=[app_pk]),
        reverse("admin:members_guardian_family_hub", args=[native_target["guardian"].pk]),
    ):
        response = staff_client.get(page)
        assert response.status_code == 200
        assert '“Pārtraukšanas korekcija”' in response.content.decode()
        assert b'name="selected_invoices"' not in response.content
