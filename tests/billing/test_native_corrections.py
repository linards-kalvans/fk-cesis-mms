"""Focused developer tests for W2 D4 native TEST corrections."""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from apps.billing import native_corrections, native_delivery
from apps.billing.models import (
    BillingInvoice,
    BillingRecord,
    MembershipPlan,
    NativeInvoiceCorrection,
    NativeInvoiceDocument,
    NativeInvoicePaymentEvidence,
)
from apps.core.models import AuditEvent
from tests.support import make_guardian

pytestmark = pytest.mark.django_db(transaction=True)

RIGA = ZoneInfo("Europe/Riga")
PDF = b"%PDF-1.4\nsynthetic correction unit test\n%%EOF\n"


def frozen(instant: str):
    return patch(
        "django.utils.timezone.now",
        return_value=datetime.fromisoformat(instant).replace(tzinfo=RIGA),
    )


@pytest.fixture
def configured(settings):
    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    settings.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = True
    settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED = True
    settings.SITE_URL = "https://club.example.invalid"
    settings.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES = {}
    return settings


@pytest.fixture
def staff(db):
    return get_user_model().objects.create_superuser(
        username="d4staff", password="synthetic"
    )


@pytest.fixture
def scenario(configured, staff):
    from apps.agreements.models import Agreement
    from apps.members.models import Member

    guardian = make_guardian(
        full_name="Svešs Vecāks", email="synthetic@example.invalid"
    )
    member = Member.objects.create(full_name="Svešs Bērns", guardian=guardian)
    plan = MembershipPlan.objects.create(
        name="Synthetic D4",
        season="2026/2027",
        annual_amount=Decimal("100.00"),
        installment_count=1,
        first_installment_month=5,
        payment_due_day=20,
        skip_months="7,12",
    )
    agreement = Agreement.objects.create(
        member=member,
        generated_at=datetime.now(tz=RIGA),
        billing_plan=plan,
        first_billing_month="2026-05",
    )
    record = BillingRecord.objects.create(
        member=member,
        plan=plan,
        agreement=agreement,
        season=plan.season,
        base_amount=Decimal("100.00"),
        final_amount=Decimal("100.00"),
        payment_mode=BillingRecord.PaymentMode.INSTALLMENTS,
        status=BillingRecord.Status.CONFIRMED,
        first_billing_month="2026-05",
        scheduled_installment_count=1,
    )
    doc = NativeInvoiceDocument.objects.create(
        billing_record=record,
        series="TEST-W2",
        number=1,
        covered_month="2026-05",
        issue_date=date(2026, 5, 9),
        due_date=date(2026, 5, 20),
        amount=Decimal("100.00"),
        currency="EUR",
        member_name=member.full_name,
        guardian_name=guardian.display_name,
        plan_name=plan.name,
        season=plan.season,
        pdf_bytes=PDF,
        file_size=len(PDF),
        sha256=hashlib.sha256(PDF).hexdigest(),
        issued_by=staff,
    )
    return record, doc, staff, agreement


def allow_evidence(configured, doc, **mapping):
    configured.NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES = {
        str(doc.pk): mapping
    }


def zero_evidence(configured, doc, staff, source="fixture:zero"):
    allow_evidence(configured, doc, **{source: "verified_zero"})
    return native_corrections.record_synthetic_zero_evidence(
        document=doc, actor=staff, source_id=source
    )


def test_evidence_requires_gate_actor_and_exact_allowlist(configured, scenario):
    _record, doc, staff, _agreement = scenario
    with pytest.raises(ValueError):
        native_corrections.record_synthetic_zero_evidence(
            document=doc, actor=staff, source_id="fixture:zero"
        )
    allow_evidence(configured, doc, **{"fixture:zero": "verified_zero"})
    configured.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = False
    with pytest.raises(PermissionError):
        native_corrections.record_synthetic_zero_evidence(
            document=doc, actor=staff, source_id="fixture:zero"
        )
    configured.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = True
    evidence = native_corrections.record_synthetic_zero_evidence(
        document=doc, actor=staff, source_id="fixture:zero"
    )
    assert evidence.state == "verified_zero"
    assert evidence.source_id == "fixture:zero"
    assert evidence.actor_id == staff.pk
    assert native_corrections.evidence_state(doc) == "verified"


def test_missing_and_conflicting_evidence_block_credit_and_void(configured, scenario):
    _record, doc, staff, _agreement = scenario
    with pytest.raises(native_corrections.CorrectionRejected):
        native_corrections.preview_document_correction(
            document=doc,
            actor=staff,
            kind="credit",
            amount="20.00",
            reason="synthetic",
        )
    zero_evidence(configured, doc, staff)
    allow_evidence(
        configured,
        doc,
        **{"fixture:zero": "verified_zero", "fixture:unknown": "unknown"},
    )
    native_corrections.record_synthetic_payment_evidence(
        document=doc, actor=staff, source_id="fixture:unknown", state="unknown"
    )
    assert native_corrections.evidence_state(doc) == "conflicting"
    with pytest.raises(native_corrections.CorrectionRejected):
        native_corrections.preview_document_correction(
            document=doc,
            actor=staff,
            kind="credit",
            amount="20.00",
            reason="synthetic",
        )
    with pytest.raises(native_corrections.CorrectionRejected):
        native_corrections.preview_document_correction(
            document=doc,
            actor=staff,
            kind="void",
            amount="100.00",
            reason="synthetic",
        )


def test_credit_replay_stale_and_void_boundaries(configured, scenario):
    _record, doc, staff, _agreement = scenario
    zero_evidence(configured, doc, staff)
    preview = native_corrections.preview_document_correction(
        document=doc, actor=staff, kind="credit", amount="20.00", reason="synthetic"
    )
    result = native_corrections.confirm_document_correction(
        document_id=doc.pk, actor=staff, token=preview.token
    )
    assert result.corrections[0].amount == Decimal("20.00")
    assert native_corrections.outstanding(doc) == Decimal("80.00")
    with pytest.raises(native_corrections.CorrectionRejected):
        native_corrections.confirm_document_correction(
            document_id=doc.pk, actor=staff, token=preview.token
        )
    assert NativeInvoiceCorrection.objects.filter(document=doc).count() == 1
    with pytest.raises(native_corrections.CorrectionRejected):
        native_corrections.preview_document_correction(
            document=doc, actor=staff, kind="void", amount="80.00", reason="synthetic"
        )
    with pytest.raises(native_corrections.CorrectionRejected):
        native_corrections.preview_document_correction(
            document=doc, actor=staff, kind="credit", amount="80.01", reason="synthetic"
        )


def test_void_requires_no_delivery_and_audit_rollback(configured, scenario):
    _record, doc, staff, _agreement = scenario
    zero_evidence(configured, doc, staff)
    from apps.billing.models import NativeInvoiceDeliveryAttempt

    NativeInvoiceDeliveryAttempt.objects.create(
        document=doc, status="rejected", requested_by=staff
    )
    with pytest.raises(native_corrections.CorrectionRejected):
        native_corrections.preview_document_correction(
            document=doc, actor=staff, kind="void", amount="100.00", reason="synthetic"
        )
    NativeInvoiceDeliveryAttempt.objects.filter(document=doc).delete()
    preview = native_corrections.preview_document_correction(
        document=doc, actor=staff, kind="void", amount="100.00", reason="synthetic"
    )
    before_audit = AuditEvent.objects.count()
    with patch(
        "apps.billing.native_corrections.append_correction_audit",
        side_effect=RuntimeError("precommit failure"),
    ):
        with pytest.raises(RuntimeError):
            native_corrections.confirm_document_correction(
                document_id=doc.pk, actor=staff, token=preview.token
            )
    assert not NativeInvoiceCorrection.objects.filter(document=doc).exists()
    assert AuditEvent.objects.count() == before_audit
    assert native_corrections.outstanding(doc) == Decimal("100.00")
    result = native_corrections.confirm_document_correction(
        document_id=doc.pk, actor=staff, token=preview.token
    )
    assert result.corrections[0].kind == "void"
    assert native_corrections.outstanding(doc) == Decimal("0.00")
    assert AuditEvent.objects.filter(
        action="native_invoice_correction",
        target_type="native_invoice_correction",
        target_id=str(result.corrections[0].pk),
    ).count() == 1


def test_allocations_block_credit_and_void(configured, scenario):
    _record, doc, staff, _agreement = scenario
    zero_evidence(configured, doc, staff)
    with patch(
        "apps.billing.native_corrections.net_valid_allocations",
        return_value=Decimal("1.00"),
    ):
        assert native_corrections.outstanding(doc) == Decimal("99.00")
        with pytest.raises(native_corrections.CorrectionRejected):
            native_corrections.preview_document_correction(
                document=doc,
                actor=staff,
                kind="credit",
                amount="1.00",
                reason="synthetic",
            )
        with pytest.raises(native_corrections.CorrectionRejected):
            native_corrections.preview_document_correction(
                document=doc,
                kind="void",
                amount="99.00",
                actor=staff,
                reason="synthetic",
            )


def termination_record(configured, staff):
    from apps.agreements.models import Agreement, AgreementLifecycleEvent
    from apps.members.models import Member

    guardian = make_guardian(
        full_name="Termination Parent", email="termination@example.invalid"
    )
    member = Member.objects.create(full_name="Termination Child", guardian=guardian)
    plan = MembershipPlan.objects.create(
        name="Termination Plan",
        season="2026/2027",
        annual_amount=Decimal("90.00"),
        installment_count=3,
        first_installment_month=1,
        payment_due_day=20,
        skip_months="7,12",
    )
    agreement = Agreement.objects.create(
        member=member,
        generated_at=datetime(2027, 2, 20, tzinfo=RIGA),
        billing_plan=plan,
        first_billing_month="2027-02",
        state=Agreement.State.DISCONTINUED,
        is_current=True,
    )
    record = BillingRecord.objects.create(
        member=member,
        plan=plan,
        agreement=agreement,
        season=plan.season,
        base_amount=Decimal("90.00"),
        final_amount=Decimal("90.00"),
        payment_mode=BillingRecord.PaymentMode.INSTALLMENTS,
        status=BillingRecord.Status.CONFIRMED,
        first_billing_month="2027-02",
        scheduled_installment_count=3,
    )
    member.status = Member.Status.DISCONTINUED
    member.discontinued_effective_date = date(2027, 2, 28)
    member.discontinued_at = datetime(2027, 3, 5, tzinfo=RIGA)
    member.discontinuation_reason = "synthetic"
    member.save()
    AgreementLifecycleEvent.objects.create(
        agreement=agreement,
        event_type="discontinued",
        effective_date=date(2027, 2, 28),
        note="synthetic",
        actor_label="staff",
    )
    source_id = f"fixture:termination-{record.pk}"
    configured.NATIVE_INVOICE_TEST_TERMINATION_FIXTURES = {
        str(record.pk): source_id
    }
    native_corrections.record_synthetic_termination_evidence(
        record=record, actor=staff, source_id=source_id
    )
    return record, agreement


def test_derived_cancellation_excludes_obligations_without_materializing(
    configured, staff
):
    from apps.billing.native_issuance import installment_obligations

    record, _agreement = termination_record(configured, staff)
    assert installment_obligations(record) == {
        "2027-02": Decimal("30.00"),
        "2027-03": Decimal("30.00"),
        "2027-04": Decimal("30.00"),
    }
    with frozen("2027-03-05T12:00:00"):
        preview = native_corrections.preview_termination_correction(
            record=record,
            actor=staff,
            covered_months=["2027-03"],
            reason="synthetic termination",
        )
        assert [item.month for item in preview.items] == ["2027-03"]
        assert preview.items[0].kind == "cancel"
        native_corrections.confirm_termination_correction(
            record_id=record.pk, actor=staff, token=preview.token
        )
    event = NativeInvoiceCorrection.objects.get(
        billing_record=record, covered_month="2027-03", kind="cancel"
    )
    assert event.amount == Decimal("30.00")
    assert event.installment_id is None
    assert not record.invoices.exists()
    assert installment_obligations(record) == {
        "2027-02": Decimal("30.00"),
        "2027-04": Decimal("30.00"),
    }


def test_termination_issued_document_receives_one_full_credit(configured, staff):
    record, _agreement = termination_record(configured, staff)
    doc = NativeInvoiceDocument.objects.create(
        billing_record=record,
        series="TEST-W2",
        number=7,
        covered_month="2027-03",
        issue_date=date(2027, 2, 20),
        due_date=date(2027, 3, 10),
        amount=Decimal("30.00"),
        currency="EUR",
        member_name=record.member.full_name,
        guardian_name=record.member.guardian.display_name,
        plan_name=record.plan.name,
        season=record.plan.season,
        pdf_bytes=PDF,
        file_size=len(PDF),
        sha256=hashlib.sha256(PDF).hexdigest(),
        issued_by=staff,
    )
    zero_evidence(configured, doc, staff)
    with frozen("2027-03-05T12:00:00"):
        preview = native_corrections.preview_termination_correction(
            record=record,
            actor=staff,
            covered_months=["2027-03"],
            reason="synthetic termination",
        )
        assert preview.items[0].kind == "credit"
        assert preview.items[0].amount == Decimal("30.00")
        result = native_corrections.confirm_termination_correction(
            record_id=record.pk, actor=staff, token=preview.token
        )
    assert result.corrections[0].kind == "credit"
    assert result.corrections[0].amount == Decimal("30.00")
    assert native_corrections.outstanding(doc) == Decimal("0.00")
    doc.refresh_from_db()
    assert bytes(doc.pdf_bytes) == PDF
    assert not record.invoices.exists()


def test_termination_stale_selection_and_foreign_installment_rejected(
    configured, staff
):
    from apps.billing.services import materialize_installments

    record, _agreement = termination_record(configured, staff)
    rows = list(materialize_installments(record))
    other_guardian = make_guardian(
        full_name="Other Parent", email="other-d4@example.invalid"
    )
    from apps.members.models import Member

    other_member = Member.objects.create(
        full_name="Other Child", guardian=other_guardian
    )
    other_record = BillingRecord.objects.create(
        member=other_member,
        plan=record.plan,
        season=record.season,
        base_amount=Decimal("30.00"),
        final_amount=Decimal("30.00"),
        payment_mode=BillingRecord.PaymentMode.INSTALLMENTS,
        status=BillingRecord.Status.CONFIRMED,
    )
    foreign = BillingInvoice.objects.create(
        billing_record=other_record,
        sequence=1,
        due_date=date(2027, 3, 20),
        covered_month=date(2027, 3, 1),
        amount=Decimal("30.00"),
    )
    with frozen("2027-03-05T12:00:00"):
        with pytest.raises(native_corrections.CorrectionRejected):
            native_corrections.preview_termination_correction(
                record=record,
                actor=staff,
                installment_ids=[foreign.pk],
                reason="synthetic termination",
            )
        preview = native_corrections.preview_termination_correction(
            record=record,
            actor=staff,
            installment_ids=[rows[1].pk],
            reason="synthetic termination",
        )
        rows[1].amount = Decimal("29.00")
        rows[1].save(update_fields=["amount"])
        with pytest.raises(native_corrections.CorrectionRejected):
            native_corrections.confirm_termination_correction(
                record_id=record.pk, actor=staff, token=preview.token
            )
    rows[1].refresh_from_db()
    assert rows[1].cancelled_at is None


def test_legacy_discontinuation_refuses_native_issued_installment(
    configured, staff
):
    from apps.billing.services import (
        create_discontinuation_adjustments,
        materialize_installments,
    )

    record, _agreement = termination_record(configured, staff)
    rows = list(materialize_installments(record))
    NativeInvoiceDocument.objects.create(
        billing_record=record,
        series="TEST-W2",
        number=9,
        covered_month="2027-04",
        issue_date=date(2027, 3, 5),
        due_date=date(2027, 4, 10),
        amount=Decimal("30.00"),
        member_name=record.member.full_name,
        guardian_name=record.member.guardian.display_name,
        plan_name=record.plan.name,
        season=record.plan.season,
        pdf_bytes=PDF,
        file_size=len(PDF),
        sha256=hashlib.sha256(PDF).hexdigest(),
    )
    with pytest.raises(ValueError):
        create_discontinuation_adjustments(
            record.member, None, [rows[2].pk], "synthetic"
        )
    rows[2].refresh_from_db()
    assert rows[2].cancelled_at is None
    assert create_discontinuation_adjustments(record.member, None, [], "synthetic") == (
        [],
        [],
    )
    create_discontinuation_adjustments(record.member, None, [rows[0].pk], "synthetic")
    rows[0].refresh_from_db()
    assert rows[0].cancelled_at is not None


def test_delivery_reservation_blocked_by_prior_void(configured, scenario):
    _record, doc, staff, _agreement = scenario
    zero_evidence(configured, doc, staff)
    preview = native_corrections.preview_document_correction(
        document=doc, actor=staff, kind="void", amount="100.00", reason="synthetic"
    )
    native_corrections.confirm_document_correction(
        document_id=doc.pk, actor=staff, token=preview.token
    )
    with pytest.raises(native_delivery.DeliveryRejected) as excinfo:
        native_delivery.reserve_intent(doc.pk, actor=staff)
    assert excinfo.value.code == "invoice_voided"


def test_route_requires_correction_permission_and_csrf(configured, scenario):
    from django.contrib.auth.models import Permission
    from django.urls import reverse
    from apps.registrations.models import RegistrationApplication

    record, doc, staff, agreement = scenario
    application = RegistrationApplication.objects.create(
        approved_member=record.member,
        status="approved",
    )
    url = reverse("admin_hub:native-correction", args=[application.pk, doc.pk])
    unprivileged = get_user_model().objects.create_user(
        username="d4-unprivileged", is_staff=True
    )
    unprivileged.user_permissions.add(
        Permission.objects.get(codename="issue_native_invoice")
    )
    client = Client(enforce_csrf_checks=True)
    client.force_login(unprivileged)
    assert client.get(url).status_code in (403, 404)
    assert client.post(url, {}).status_code in (403, 404)
    staff_client = Client(enforce_csrf_checks=True)
    staff_client.force_login(staff)
    assert staff_client.post(url, {"intent": "confirm"}).status_code == 403


def test_termination_evidence_boundary_and_removed_mapping(configured, scenario):
    from apps.agreements.models import Agreement
    from apps.members.models import Member
    from apps.registrations.models import RegistrationApplication
    from django.urls import reverse

    record, _doc, staff, agreement = scenario
    record.member.status = Member.Status.DISCONTINUED
    record.member.discontinued_effective_date = date(2027, 2, 28)
    record.member.save()
    agreement.state = Agreement.State.DISCONTINUED
    agreement.save(update_fields=["state"])
    record.save(update_fields=["agreement"])
    source_id = f"fixture:termination-{record.pk}"
    configured.NATIVE_INVOICE_TEST_TERMINATION_FIXTURES = {}
    with pytest.raises((native_corrections.CorrectionRejected, ValueError, PermissionError)):
        native_corrections.record_synthetic_termination_evidence(
            record=record, actor=staff, source_id=source_id
        )
    configured.NATIVE_INVOICE_TEST_TERMINATION_FIXTURES = {
        str(record.pk): source_id
    }
    configured.NATIVE_INVOICE_SERIES = "LIVE"
    with pytest.raises((native_corrections.CorrectionRejected, ValueError, PermissionError)):
        native_corrections.record_synthetic_termination_evidence(
            record=record, actor=staff, source_id=source_id
        )
    configured.NATIVE_INVOICE_SERIES = "TEST-W2"
    evidence = native_corrections.record_synthetic_termination_evidence(
        record=record, actor=staff, source_id=source_id
    )
    assert evidence.record_id == record.pk and evidence.actor_id == staff.pk

    term_record, _agreement = termination_record(configured, staff)
    application = RegistrationApplication.objects.create(
        approved_member=term_record.member, status="approved"
    )
    endpoint = reverse(
        "admin_hub:native-termination-correction",
        args=[application.pk, term_record.pk],
    )
    client = Client(enforce_csrf_checks=True)
    with frozen("2027-03-05T12:00:00"):
        client.force_login(staff)
        entry = client.get(endpoint)
        assert entry.status_code == 200
        from tests.acceptance.w2_native.test_native_issuance import Form

        form = Form()
        form.feed(entry.content.decode())
        page = client.post(
            endpoint,
            {
                "csrfmiddlewaretoken": form.inputs["csrfmiddlewaretoken"],
                "intent": "preview",
                "covered_month": ["2027-03"],
                "reason": "synthetic termination",
            },
        )
        assert page.status_code == 200 and "no-store" in page.get("Cache-Control", "")
        confirm_form = Form()
        confirm_form.feed(page.content.decode())
        assert confirm_form.inputs.get("preview_token")
        confirm_form.inputs["intent"] = "confirm"
        configured.NATIVE_INVOICE_TEST_TERMINATION_FIXTURES = {}
        denied = client.post(endpoint, confirm_form.inputs)
        assert denied.status_code in (403, 409, 422)


def test_provider_mirror_conflicts_and_balance_hidden(configured, scenario):
    from apps.billing.models import BillingInvoice

    record, doc, staff, _agreement = scenario
    zero_evidence(configured, doc, staff)
    # Missing evidence never presents a numeric balance.
    assert native_corrections.document_balance_context(doc)["verified"] is True
    evidence = native_corrections.evidence_state(doc)
    assert evidence == "verified"
    NativeInvoicePaymentEvidence.objects.all().delete()
    balance = native_corrections.document_balance_context(doc)
    assert balance["verified"] is False and balance["outstanding_text"] == ""
    zero_evidence(configured, doc, staff)
    # A paid/partially paid provider mirror blocks corrections.
    record.payment_status = "paid"
    record.save(update_fields=["payment_status"])
    with pytest.raises(native_corrections.CorrectionRejected):
        native_corrections.preview_document_correction(
            document=doc, actor=staff, kind="credit", amount="10.00", reason="synthetic"
        )
    record.payment_status = ""
    record.save(update_fields=["payment_status"])
    # Matching installment mirror state also blocks, never proving zero.
    BillingInvoice.objects.create(
        billing_record=record,
        sequence=1,
        due_date=date(2026, 5, 20),
        covered_month=date(2026, 5, 1),
        amount=Decimal("100.00"),
        payment_status="partial",
    )
    with pytest.raises(native_corrections.CorrectionRejected):
        native_corrections.preview_document_correction(
            document=doc, actor=staff, kind="credit", amount="10.00", reason="synthetic"
        )


def test_allocation_hook_unknown_and_negative_balance_unclamped(configured, scenario):
    _record, doc, staff, _agreement = scenario
    zero_evidence(configured, doc, staff)
    with patch(
        "apps.billing.native_corrections.net_valid_allocations", return_value=None
    ):
        with pytest.raises(native_corrections.CorrectionRejected):
            native_corrections.outstanding(doc)
        with pytest.raises(native_corrections.CorrectionRejected):
            native_corrections.preview_document_correction(
                document=doc, actor=staff, kind="credit", amount="10.00", reason="synthetic"
            )
    with patch(
        "apps.billing.native_corrections.net_valid_allocations",
        return_value=Decimal("150.00"),
    ):
        assert native_corrections.outstanding(doc) == Decimal("-50.00")
        with pytest.raises(native_corrections.CorrectionRejected):
            native_corrections.preview_document_correction(
                document=doc, actor=staff, kind="credit", amount="10.00", reason="synthetic"
            )


def test_raw_amount_and_reason_are_bounded_before_signing(configured, scenario):
    _record, doc, staff, _agreement = scenario
    zero_evidence(configured, doc, staff)
    with pytest.raises(native_corrections.CorrectionRejected):
        native_corrections.preview_document_correction(
            document=doc, actor=staff, kind="credit", amount="9" * 10000, reason="synthetic"
        )
    with pytest.raises(native_corrections.CorrectionRejected):
        native_corrections.preview_document_correction(
            document=doc,
            actor=staff,
            kind="credit",
            amount="10.00",
            reason="x" * 100000,
        )


def test_materialized_cancel_rejects_payment_mirror_without_external_fields(
    configured, staff
):
    from apps.billing.services import materialize_installments

    record, _agreement = termination_record(configured, staff)
    rows = list(materialize_installments(record))
    rows[1].payment_status = "partial"
    rows[1].save(update_fields=["payment_status"])
    with frozen("2027-03-05T12:00:00"):
        with pytest.raises(native_corrections.CorrectionRejected):
            native_corrections.preview_termination_correction(
                record=record,
                actor=staff,
                installment_ids=[rows[1].pk],
                reason="synthetic termination",
            )
    rows[1].payment_status = ""
    rows[1].paid_to_date = Decimal("1.00")
    rows[1].save(update_fields=["payment_status", "paid_to_date"])
    with frozen("2027-03-05T12:00:00"):
        with pytest.raises(native_corrections.CorrectionRejected):
            native_corrections.preview_termination_correction(
                record=record,
                actor=staff,
                installment_ids=[rows[1].pk],
                reason="synthetic termination",
            )


def test_hub_billing_links_for_correction_only_staff(configured, scenario):
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission
    from django.urls import reverse
    from apps.registrations.models import RegistrationApplication

    record, doc, _staff, _agreement = scenario
    application = RegistrationApplication.objects.create(
        approved_member=record.member, status="approved"
    )
    user = get_user_model().objects.create_user(
        username="correction-only-links", is_staff=True
    )
    user.user_permissions.add(Permission.objects.get(codename="correct_native_invoice"))
    client = Client()
    billing_url = reverse("admin_hub:billing", args=[application.pk])
    with frozen("2027-03-05T12:00:00"):
        client.force_login(user)
        response = client.get(billing_url)
    html = response.content.decode()
    assert reverse("admin_hub:native-correction", args=[application.pk, doc.pk]) in html
    assert (
        reverse("admin_hub:native-termination-correction", args=[application.pk, record.pk])
        in html
    )
    assert reverse("admin_hub:native-preview", args=[application.pk, record.pk]) not in html
    assert reverse("admin_hub:native-confirm", args=[application.pk, record.pk]) not in html
    configured.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED = False
    with frozen("2027-03-05T12:00:00"):
        hidden = client.get(billing_url).content.decode()
    assert reverse("admin_hub:native-correction", args=[application.pk, doc.pk]) not in hidden
    assert (
        reverse("admin_hub:native-termination-correction", args=[application.pk, record.pk])
        not in hidden
    )


def test_termination_form_lists_repeated_derived_month_controls(configured, staff):
    from django.urls import reverse
    from apps.registrations.models import RegistrationApplication

    record, _agreement = termination_record(configured, staff)
    application = RegistrationApplication.objects.create(
        approved_member=record.member, status="approved"
    )
    url = reverse("admin_hub:native-termination-correction", args=[application.pk, record.pk])
    client = Client()
    with frozen("2027-03-05T12:00:00"):
        client.force_login(staff)
        response = client.get(url)
    html = response.content.decode()
    assert html.count('name="covered_month"') >= 2
    assert 'value="2027-03"' in html and 'value="2027-04"' in html
    assert "Kredīts" not in html or "EUR" in html


@pytest.mark.parametrize("change", ["effective_date", "restore_agreement"])
def test_termination_confirm_rejects_lifecycle_changed_after_preview(
    configured, staff, change
):
    from apps.agreements.models import Agreement
    from apps.billing.models import NativeInvoiceCorrection
    from apps.members.models import Member
    from apps.registrations.models import RegistrationApplication
    from django.urls import reverse
    from tests.acceptance.w2_native.test_native_issuance import Form

    record, _agreement = termination_record(configured, staff)
    application = RegistrationApplication.objects.create(
        approved_member=record.member, status="approved"
    )
    endpoint = reverse(
        "admin_hub:native-termination-correction",
        args=[application.pk, record.pk],
    )
    client = Client(enforce_csrf_checks=True)
    with frozen("2027-03-05T12:00:00"):
        client.force_login(staff)
        entry = client.get(endpoint)
        form = Form()
        form.feed(entry.content.decode())
        page = client.post(
            endpoint,
            {
                "csrfmiddlewaretoken": form.inputs["csrfmiddlewaretoken"],
                "intent": "preview",
                "covered_month": ["2027-04"],
                "reason": "synthetic lifecycle stale",
            },
        )
        assert page.status_code == 200
        confirm = Form()
        confirm.feed(page.content.decode())
        confirm.inputs["intent"] = "confirm"
        if change == "effective_date":
            Member.objects.filter(pk=record.member_id).update(
                discontinued_effective_date=date(2027, 3, 10)
            )
        else:
            Agreement.objects.filter(pk=record.agreement_id).update(state="signed")
        response = client.post(endpoint, confirm.inputs)
        assert response.status_code in (400, 403, 409, 422)
    assert not NativeInvoiceCorrection.objects.filter(
        billing_record=record, covered_month="2027-04"
    ).exists()
