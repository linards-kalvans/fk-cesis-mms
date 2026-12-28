"""Developer tests for the native invoice issuance slice (W2).

The frozen black-box suite lives in ``tests/acceptance/w2_native``. These
tests cover the same behaviour at the service/unit level plus the pieces the
acceptance suite deliberately leaves to independent review: number allocation,
materialized (stored) obligations, far-future and excluded months, genuine zero
amounts, hashed preview state, atomic rollback (including the issuance audit),
private in-database PDF bytes, child-ID snapshot privacy and audited access.
"""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import signing
from django.db import IntegrityError, transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.billing import native_issuance
from apps.billing.models import (
    BillingInvoice,
    BillingRecord,
    MembershipPlan,
    NativeInvoiceDocument,
    NativeInvoiceSequence,
)
from tests.support import make_guardian

RIGA = ZoneInfo("Europe/Riga")


def frozen(instant: str):
    return patch(
        "django.utils.timezone.now",
        return_value=datetime.fromisoformat(instant).replace(tzinfo=RIGA),
    )


def body(response):
    return (
        b"".join(response.streaming_content)
        if response.streaming
        else response.content
    )


def state_hash(record, month="2026-05", series="TEST-W2"):
    return native_issuance.state_fingerprint(
        native_issuance.build_state(record, month=month, series=series)
    )


def issue(record, *, month="2026-05", digest=None, series="TEST-W2", actor=None):
    return native_issuance.issue_native_invoice(
        record_id=record.pk,
        month=month,
        expected_state_hash=digest or state_hash(record, month, series),
        series=series,
        actor=actor,
    )


@pytest.fixture
def native_settings(settings, tmp_path):
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path / "private"
    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    settings.TIME_ZONE = "Europe/Riga"
    return settings


@pytest.fixture
def scenario(native_settings, db):
    from apps.members.models import Member

    guardian = make_guardian(full_name="Līga Parauga", email="synthetic@example.invalid")
    member = Member.objects.create(full_name="Rūdis Paraugs", guardian=guardian, personal_id="010100-00000")
    plan = MembershipPlan.objects.create(
        name="Synthetic",
        season="2026/2027",
        annual_amount=Decimal("500"),
        installment_count=10,
        first_installment_month=1,
        payment_due_day=20,
        skip_months="7,12",
    )
    record = BillingRecord.objects.create(
        member=member,
        plan=plan,
        season=plan.season,
        base_amount=Decimal("500"),
        discount_amount=Decimal("0"),
        final_amount=Decimal("500"),
        payment_mode=BillingRecord.PaymentMode.INSTALLMENTS,
        status=BillingRecord.Status.CONFIRMED,
        first_billing_month="2026-01",
        scheduled_installment_count=10,
    )
    return record


@pytest.fixture
def staff_client(db):
    staff = get_user_model().objects.create_superuser(
        username="native-staff", email="staff@example.invalid"
    )
    client = Client()
    client.force_login(staff)
    return client


@pytest.fixture
def csrf_client(db):
    staff = get_user_model().objects.create_superuser(
        username="native-csrf", email="csrf@example.invalid"
    )
    client = Client(enforce_csrf_checks=True)
    client.force_login(staff)
    return client


# ---------------------------------------------------------------------------
# Date rule and configuration
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("issue_day", "month", "expected"),
    [
        ("2026-05-09", "2026-05", date(2026, 5, 10)),
        ("2026-05-09", "2026-06", date(2026, 6, 10)),
        ("2026-05-10", "2026-05", date(2026, 6, 10)),
        ("2026-06-11", "2026-05", date(2026, 7, 10)),
        ("2026-11-10", "2026-11", date(2026, 12, 10)),
        ("2026-12-20", "2026-11", date(2027, 1, 10)),
        ("2026-12-09", "2027-01", date(2027, 1, 10)),
    ],
)
def test_due_date_is_the_covered_tenth_or_the_next_tenth(issue_day, month, expected):
    assert (
        native_issuance.due_date_for(date.fromisoformat(issue_day), month) == expected
    )


def test_parse_month_rejects_malformed_values():
    assert native_issuance.parse_month("2026-05") == "2026-05"
    for bad in ("", "2026-5", "2026-13", "2026-00", "202605", None, 202605):
        with pytest.raises(native_issuance.InvalidMonth):
            native_issuance.parse_month(bad)


def test_configured_series_requires_an_explicit_test_series(settings):
    settings.NATIVE_INVOICE_SERIES = ""
    assert native_issuance.configured_series() == ""
    settings.NATIVE_INVOICE_SERIES = "MMS-2026"
    assert native_issuance.configured_series() == ""
    settings.NATIVE_INVOICE_SERIES = "FKC"
    assert native_issuance.configured_series() == ""
    settings.NATIVE_INVOICE_SERIES = "test series"
    assert native_issuance.configured_series() == ""
    settings.NATIVE_INVOICE_SERIES = " TEST-W2 "
    assert native_issuance.configured_series() == "TEST-W2"


def test_user_can_issue_requires_active_staff_with_permission(db):
    user_model = get_user_model()
    perm = Permission.objects.get(
        codename="issue_native_invoice", content_type__app_label="billing"
    )

    nonstaff = user_model.objects.create_user(username="native-nonstaff")
    nonstaff.user_permissions.add(perm)
    nonstaff = user_model.objects.get(pk=nonstaff.pk)
    assert native_issuance.user_can_issue(nonstaff) is False

    inactive = user_model.objects.create_user(
        username="native-inactive", is_staff=True, is_active=False
    )
    inactive.user_permissions.add(perm)
    inactive = user_model.objects.get(pk=inactive.pk)
    assert native_issuance.user_can_issue(inactive) is False

    staff = user_model.objects.create_user(username="native-perm", is_staff=True)
    staff.user_permissions.add(perm)
    staff = user_model.objects.get(pk=staff.pk)
    assert native_issuance.user_can_issue(staff) is True


# ---------------------------------------------------------------------------
# Selection: schedule derivation, materialized obligations, limits
# ---------------------------------------------------------------------------


def test_schedule_obligations_skip_excluded_months(scenario):
    obligations = native_issuance.installment_obligations(scenario)
    assert list(obligations) == [
        "2026-01",
        "2026-02",
        "2026-03",
        "2026-04",
        "2026-05",
        "2026-06",
        "2026-08",
        "2026-09",
        "2026-10",
        "2026-11",
    ]
    assert set(obligations.values()) == {Decimal("50.00")}


def test_select_installment_uses_the_confirmed_snapshot(scenario):
    selection = native_issuance.select_installment(
        scenario, "2026-06", issue_date=date(2026, 5, 9)
    )
    assert selection.amount == Decimal("50.00")
    assert selection.due_date == date(2026, 6, 10)


def test_select_installment_rejects_an_excluded_month(scenario):
    with pytest.raises(native_issuance.IneligibleInstallment):
        native_issuance.select_installment(scenario, "2026-07")


def test_select_installment_rejects_a_far_future_month(scenario):
    with pytest.raises(native_issuance.IneligibleInstallment):
        native_issuance.select_installment(
            scenario, "2026-09", issue_date=date(2026, 5, 9)
        )
    # The next Riga calendar month is still allowed.
    assert native_issuance.select_installment(
        scenario, "2026-06", issue_date=date(2026, 5, 9)
    ).amount == Decimal("50.00")
    # A delayed (previous) covered month stays allowed.
    assert native_issuance.select_installment(
        scenario, "2026-05", issue_date=date(2026, 6, 11)
    ).amount == Decimal("50.00")


def test_select_installment_rejects_draft_and_upfront_records(scenario):
    scenario.status = BillingRecord.Status.DRAFT
    with pytest.raises(native_issuance.IneligibleInstallment):
        native_issuance.select_installment(scenario, "2026-05")

    scenario.status = BillingRecord.Status.CONFIRMED
    scenario.payment_mode = BillingRecord.PaymentMode.UPFRONT
    with pytest.raises(native_issuance.IneligibleInstallment):
        native_issuance.select_installment(scenario, "2026-05")


def test_zero_amount_installment_stays_eligible(scenario):
    scenario.final_amount = Decimal("0")
    scenario.discount_amount = Decimal("500")
    scenario.save()
    selection = native_issuance.select_installment(scenario, "2026-06")
    assert selection.amount == Decimal("0.00")


def test_materialized_obligations_use_stored_amount_and_due_month(scenario):
    BillingInvoice.objects.create(
        billing_record=scenario,
        sequence=1,
        due_date=date(2026, 5, 20),
        amount=Decimal("60.00"),
    )
    # Remotely issued: never a pending native obligation.
    BillingInvoice.objects.create(
        billing_record=scenario,
        sequence=2,
        due_date=date(2026, 6, 20),
        amount=Decimal("40.00"),
        external_invoice_id="IN-1",
        external_status="synced",
    )
    # Locally cancelled.
    BillingInvoice.objects.create(
        billing_record=scenario,
        sequence=3,
        due_date=date(2026, 8, 20),
        amount=Decimal("30.00"),
        cancelled_at=timezone.now(),
        cancellation_reason="synthetic",
    )

    obligations = native_issuance.installment_obligations(scenario)
    assert obligations == {"2026-05": Decimal("60.00")}
    selection = native_issuance.select_installment(
        scenario, "2026-05", issue_date=date(2026, 5, 9)
    )
    assert selection.amount == Decimal("60.00")
    for month in ("2026-06", "2026-08"):
        with pytest.raises(native_issuance.IneligibleInstallment):
            native_issuance.select_installment(
                scenario, month, issue_date=date(2026, 5, 9)
            )


def test_materialized_zero_amount_installment_is_eligible(scenario):
    BillingInvoice.objects.create(
        billing_record=scenario,
        sequence=1,
        due_date=date(2026, 5, 20),
        amount=Decimal("0.00"),
    )
    assert native_issuance.installment_obligations(scenario) == {
        "2026-05": Decimal("0.00")
    }
    assert native_issuance.select_installment(
        scenario, "2026-05", issue_date=date(2026, 5, 9)
    ).amount == Decimal("0.00")


# ---------------------------------------------------------------------------
# Preview state and rendering
# ---------------------------------------------------------------------------


def test_build_state_tracks_relevant_inputs(scenario):
    with frozen("2026-05-09T12:00:00"):
        state = native_issuance.build_state(scenario, month="2026-05", series="TEST-W2")
        assert state["amount"] == "50.00"
        assert state["issue_date"] == "2026-05-09"
        assert state["due_date"] == "2026-05-10"
        assert state["member_name"] == "Rūdis Paraugs"

        scenario.final_amount = Decimal("400")
        scenario.save(update_fields=["final_amount"])
        changed = native_issuance.build_state(
            scenario, month="2026-05", series="TEST-W2"
        )
        assert changed != state
        assert changed["amount"] == "40.00"


def test_state_covers_the_child_id_but_never_the_guardian_id(scenario):
    scenario.member.personal_id = "020202-88888"
    scenario.member.save(update_fields=["personal_id"])
    scenario.member.guardian.personal_id = "010101-99999"
    scenario.member.guardian.save(update_fields=["personal_id"])

    with frozen("2026-05-09T12:00:00"):
        state = native_issuance.build_state(scenario, month="2026-05", series="TEST-W2")
    assert state["member_personal_id"] == "020202-88888"
    assert "010101-99999" not in repr(state)
    # The hash carries no readable personal data at all.
    assert "020202-88888" not in native_issuance.state_fingerprint(state)


def test_render_pdf_contains_native_facts_and_non_issued_marking():
    import pymupdf

    data = native_issuance.NativeInvoiceData(
        series="TEST-W2",
        number=7,
        covered_month="2026-05",
        issue_date=date(2026, 5, 9),
        due_date=date(2026, 6, 10),
        amount=Decimal("50.00"),
        currency="EUR",
        member_name="Rūdis Paraugs",
        guardian_name="Līga Parauga",
        plan_name="Synthetic",
        season="2026/2027",
        member_personal_id="020202-88888",
    )
    pdf = native_issuance.render_pdf(data)
    assert pdf.startswith(b"%PDF-")
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        text = " ".join(page.get_text() for page in document)
    assert "ar PVN neapl. summa 50,00 € Kopā 50,00 €" in " ".join(text.split())
    for marker in (
        "TEST-W2-0007",
        "2026-05",
        "09.05.2026",
        "10.06.2026",
        "50,00",
        "Rūdis Paraugs",
        "020202-88888",
        "Futbola Klubs CĒSIS",
        "NAV IZRAKSTĪTS RĒĶINS",
    ):
        assert marker in text, marker


def test_render_pdf_omits_blank_child_id():
    import pymupdf

    data = native_issuance.NativeInvoiceData(
        series="TEST-W2",
        number=8,
        covered_month="2026-05",
        issue_date=date(2026, 5, 9),
        due_date=date(2026, 6, 10),
        amount=Decimal("50.00"),
        currency="EUR",
        member_name="Rūdis Paraugs",
        guardian_name="Līga Parauga",
        plan_name="Synthetic",
        season="2026/2027",
        member_personal_id="",
    )
    with pymupdf.open(
        stream=native_issuance.render_pdf(data), filetype="pdf"
    ) as document:
        text = " ".join(page.get_text() for page in document)
    assert "Personas kods" not in text


# ---------------------------------------------------------------------------
# Issuance service — numbering, immutability, atomicity, audit
# ---------------------------------------------------------------------------


def test_issue_creates_numbered_in_database_pdf(scenario, native_settings):
    document, created = issue(scenario)
    assert created is True
    assert document.number_display == "TEST-W2-0001"
    assert bytes(document.pdf_bytes).startswith(b"%PDF-")
    assert document.sha256 == hashlib.sha256(bytes(document.pdf_bytes)).hexdigest()
    assert document.file_size == len(bytes(document.pdf_bytes))
    # Nothing is written outside the database.
    assert not list(native_settings.PRIVATE_DOCUMENTS_ROOT.rglob("*.pdf"))


def test_replay_returns_the_same_document_without_a_new_number(scenario):
    digest = state_hash(scenario)
    first, created = issue(scenario, digest=digest)
    assert created is True
    second, created_again = issue(scenario, digest=digest)
    assert created_again is False
    assert second.pk == first.pk
    assert NativeInvoiceDocument.objects.count() == 1
    assert NativeInvoiceSequence.objects.get(series="TEST-W2").last_number == 1


def test_numbers_increment_across_installments(scenario):
    first, _ = issue(scenario, month="2026-05")
    second, _ = issue(scenario, month="2026-06")
    assert (first.number, second.number) == (1, 2)


def test_stale_state_is_rejected_without_writing(scenario):
    with frozen("2026-05-09T12:00:00"):
        digest = state_hash(scenario)
        scenario.final_amount = Decimal("400")
        scenario.save(update_fields=["final_amount"])
        with pytest.raises(native_issuance.StalePreview):
            issue(scenario, digest=digest)
    assert NativeInvoiceDocument.objects.count() == 0
    assert not NativeInvoiceSequence.objects.exists()


def test_render_failure_leaves_no_document_or_number(scenario):
    with frozen("2026-05-09T12:00:00"):
        digest = state_hash(scenario, "2026-05")
        with patch(
            "apps.billing.native_issuance.render_pdf",
            side_effect=RuntimeError("synthetic render failure"),
        ):
            with pytest.raises(native_issuance.InvoiceRenderFailed, match="issuance_failed"):
                issue(scenario, digest=digest)
        assert NativeInvoiceDocument.objects.count() == 0
        assert not NativeInvoiceSequence.objects.exists()

        document, created = issue(scenario, digest=digest)
        assert created is True
        assert document.number == 1


def test_outer_rollback_leaves_no_evidence_number_or_audit(scenario):
    from apps.core.models import AuditEvent

    with frozen("2026-05-09T12:00:00"):
        digest = state_hash(scenario)
        with pytest.raises(RuntimeError):
            with transaction.atomic():
                issue(scenario, digest=digest)
                raise RuntimeError("outer rollback")

    assert NativeInvoiceDocument.objects.count() == 0
    assert not NativeInvoiceSequence.objects.exists()
    assert not AuditEvent.objects.filter(
        action=str(AuditEvent.Action.NATIVE_INVOICE_ISSUED)
    ).exists()


def test_failed_issuance_audit_aborts_the_document(scenario):
    with frozen("2026-05-09T12:00:00"):
        digest = state_hash(scenario)
    with patch(
        "apps.billing.native_issuance.record_audit_event", return_value=None
    ):
        with pytest.raises(native_issuance.NativeIssuanceError):
            issue(scenario, digest=digest)
    assert NativeInvoiceDocument.objects.count() == 0
    assert not NativeInvoiceSequence.objects.exists()


def test_issuance_audit_commits_with_the_evidence(scenario):
    from apps.core.models import AuditEvent

    document, _ = issue(scenario)
    event = AuditEvent.objects.get(
        action=str(AuditEvent.Action.NATIVE_INVOICE_ISSUED),
        target_type="nativeinvoicedocument",
        target_id=str(document.pk),
    )
    assert event.metadata == {
        "series": "TEST-W2",
        "number": 1,
        "covered_month": "2026-05",
    }


def test_issued_facts_do_not_follow_later_edits(scenario):
    document, _ = issue(scenario)
    scenario.member.full_name = "Changed Synthetic"
    scenario.member.personal_id = "999999-00000"
    scenario.member.save(update_fields=["full_name", "personal_id"])
    document.refresh_from_db()
    assert document.member_name == "Rūdis Paraugs"
    assert document.member_personal_id == "010100-00000"


# ---------------------------------------------------------------------------
# Views — permissions, CSRF, POST-only, stale, no-store, audit
# ---------------------------------------------------------------------------


def preview_inputs(response):
    html = response.content.decode()
    token = re.search(r'name="preview_token" value="([^"]+)"', html)
    csrf = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', html)
    assert token and csrf
    return {"preview_token": token.group(1), "csrfmiddlewaretoken": csrf.group(1)}


def test_preview_is_read_only_and_signs_only_a_state_hash(scenario, staff_client):
    with frozen("2026-05-09T12:00:00"):
        response = staff_client.get(
            reverse("billing:native-preview", args=[scenario.pk]), {"month": "2026-05"}
        )
    assert response.status_code == 200
    inputs = preview_inputs(response)
    payload = signing.loads(
        inputs["preview_token"], salt=native_issuance.PREVIEW_SALT
    )
    assert payload["record"] == scenario.pk
    assert payload["month"] == "2026-05"
    assert set(payload) == {"record", "month", "state_hash"}
    assert len(payload["state_hash"]) == 64
    assert "Rūdis" not in inputs["preview_token"]
    assert NativeInvoiceDocument.objects.count() == 0
    assert "Rūdis Paraugs" in response.content.decode()
    assert "2026-05" in response.content.decode()


def test_preview_rejects_excluded_malformed_and_far_future_months(
    scenario, staff_client
):
    with frozen("2026-05-09T12:00:00"):
        for month in ("2026-07", "2026-09"):
            response = staff_client.get(
                reverse("billing:native-preview", args=[scenario.pk]),
                {"month": month},
            )
            assert response.status_code in (400, 404, 409, 422), month
        malformed = staff_client.get(
            reverse("billing:native-preview", args=[scenario.pk]), {"month": "nope"}
        )
    assert malformed.status_code == 400


def test_preview_fails_closed_when_disabled_or_non_test_series(
    scenario, staff_client, settings
):
    url = reverse("billing:native-preview", args=[scenario.pk])
    settings.NATIVE_INVOICE_SERIES = ""
    assert staff_client.get(url, {"month": "2026-05"}).status_code == 404
    settings.NATIVE_INVOICE_SERIES = "MMS-2026"
    assert staff_client.get(url, {"month": "2026-05"}).status_code == 404


def test_confirmation_is_post_only(scenario, staff_client):
    url = reverse("billing:native-confirm", args=[scenario.pk])
    assert staff_client.get(url).status_code == 405


def test_confirmation_requires_csrf(scenario, csrf_client):
    with frozen("2026-05-09T12:00:00"):
        preview = csrf_client.get(
            reverse("billing:native-preview", args=[scenario.pk]), {"month": "2026-05"}
        )
    token = preview_inputs(preview)["preview_token"]
    response = csrf_client.post(
        reverse("billing:native-confirm", args=[scenario.pk]),
        {"preview_token": token},
    )
    assert response.status_code == 403


def test_confirmation_redirects_to_the_private_download(scenario, staff_client):
    with frozen("2026-05-09T12:00:00"):
        preview = staff_client.get(
            reverse("billing:native-preview", args=[scenario.pk]), {"month": "2026-05"}
        )
        inputs = preview_inputs(preview)
        response = staff_client.post(
            reverse("billing:native-confirm", args=[scenario.pk]), inputs
        )
    assert response.status_code in (302, 303)
    document = NativeInvoiceDocument.objects.get()
    assert response["Location"] == reverse(
        "billing:native-download", args=[document.pk]
    )

    download = staff_client.get(response["Location"])
    assert download.status_code == 200
    assert "no-store" in download["Cache-Control"]
    assert body(download).startswith(b"%PDF-")
    assert body(download) == bytes(document.pdf_bytes)


def test_replayed_confirmation_returns_the_same_bytes(scenario, staff_client):
    with frozen("2026-05-09T12:00:00"):
        preview = staff_client.get(
            reverse("billing:native-preview", args=[scenario.pk]), {"month": "2026-05"}
        )
        inputs = preview_inputs(preview)
        first = staff_client.post(
            reverse("billing:native-confirm", args=[scenario.pk]), inputs
        )
        second = staff_client.post(
            reverse("billing:native-confirm", args=[scenario.pk]), inputs
        )
    assert first["Location"] == second["Location"]
    assert body(staff_client.get(first["Location"])) == body(
        staff_client.get(second["Location"])
    )
    assert NativeInvoiceDocument.objects.count() == 1


def test_stale_confirmation_is_rejected(scenario, staff_client):
    with frozen("2026-05-09T12:00:00"):
        preview = staff_client.get(
            reverse("billing:native-preview", args=[scenario.pk]), {"month": "2026-05"}
        )
        inputs = preview_inputs(preview)
        scenario.final_amount = Decimal("400")
        scenario.save(update_fields=["final_amount"])
        response = staff_client.post(
            reverse("billing:native-confirm", args=[scenario.pk]), inputs
        )
    assert response.status_code in (400, 409, 422)
    assert NativeInvoiceDocument.objects.count() == 0


def test_unauthorized_callers_cannot_preview_confirm_or_download(scenario):
    owner = Client()
    owner.force_login(
        get_user_model().objects.create_superuser(
            username="native-owner"
        )
    )
    with frozen("2026-05-09T12:00:00"):
        preview = owner.get(
            reverse("billing:native-preview", args=[scenario.pk]), {"month": "2026-05"}
        )
        inputs = preview_inputs(preview)
        owner.post(reverse("billing:native-confirm", args=[scenario.pk]), inputs)
    document = NativeInvoiceDocument.objects.get()
    download_url = reverse("billing:native-download", args=[document.pk])

    perm = Permission.objects.get(
        codename="issue_native_invoice", content_type__app_label="billing"
    )
    outsider = get_user_model().objects.create_user(
        username="native-outsider", is_staff=True
    )
    unauthorized = Client()
    unauthorized.force_login(outsider)

    # A non-staff account that happens to hold the permission is still denied.
    nonstaff = get_user_model().objects.create_user(username="native-nonstaff")
    nonstaff.user_permissions.add(perm)
    nonstaff_client = Client()
    nonstaff_client.force_login(nonstaff)

    anonymous = Client()
    for client in (anonymous, unauthorized, nonstaff_client):
        for response in (
            client.get(
                reverse("billing:native-preview", args=[scenario.pk]),
                {"month": "2026-05"},
            ),
            client.post(reverse("billing:native-confirm", args=[scenario.pk]), inputs),
            client.get(download_url),
        ):
            assert response.status_code in (302, 403, 404)


def test_access_is_audited_and_audit_failure_blocks_download(scenario, staff_client):
    from apps.core.models import AuditEvent

    document, _ = issue(scenario)
    url = reverse("billing:native-download", args=[document.pk])
    response = staff_client.get(url)
    assert response.status_code == 200
    event = AuditEvent.objects.get(
        action=str(AuditEvent.Action.NATIVE_INVOICE_DOWNLOADED),
        target_id=str(document.pk),
    )
    assert "020202" not in repr(event.metadata)

    with patch("apps.billing.native_views.record_audit_event", return_value=None):
        staff_client.raise_request_exception = False
        blocked = staff_client.get(url)
    assert blocked.status_code == 500


# ---------------------------------------------------------------------------
# Evidence model
# ---------------------------------------------------------------------------


def test_evidence_is_unique_per_record_and_month(scenario):
    document, _ = issue(scenario)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            NativeInvoiceDocument.objects.create(
                billing_record=scenario,
                series=document.series,
                number=99,
                covered_month="2026-05",
                issue_date=document.issue_date,
                due_date=document.due_date,
                amount=document.amount,
                member_name=document.member_name,
                pdf_bytes=b"%PDF-",
            )


# ---------------------------------------------------------------------------
# Admin exposure: no generic evidence admin may reveal the child's ID
# ---------------------------------------------------------------------------


def test_generic_admin_view_permission_cannot_disclose_the_child_id(scenario):
    from django.contrib import admin as django_admin
    from django.urls import NoReverseMatch

    scenario.member.personal_id = "020202-88888"
    scenario.member.save(update_fields=["personal_id"])
    with frozen("2026-05-09T12:00:00"):
        document, _ = issue(scenario)

    # The evidence model has no generic admin registration at all, so no
    # ordinary view permission can reach a detail page or the personal ID.
    assert NativeInvoiceDocument not in django_admin.site._registry
    with pytest.raises(NoReverseMatch):
        reverse("admin:billing_nativeinvoicedocument_changelist")

    view_perm = Permission.objects.get(
        codename="view_nativeinvoicedocument", content_type__app_label="billing"
    )
    viewer = get_user_model().objects.create_user(
        username="native-viewer", is_staff=True
    )
    viewer.user_permissions.add(view_perm)
    viewer = get_user_model().objects.get(pk=viewer.pk)
    client = Client()
    client.force_login(viewer)

    for path in (
        "/admin/billing/nativeinvoicedocument/",
        f"/admin/billing/nativeinvoicedocument/{document.pk}/change/",
        f"/admin/billing/nativeinvoicedocument/{document.pk}/view/",
    ):
        response = client.get(path)
        assert response.status_code == 404, path
        assert b"020202-88888" not in response.content

    # Ordinary view permission also grants no audited native retrieval.
    for response in (
        client.get(
            reverse("billing:native-preview", args=[scenario.pk]),
            {"month": "2026-05"},
        ),
        client.get(reverse("billing:native-download", args=[document.pk])),
    ):
        assert response.status_code in (403, 404)
        assert b"020202-88888" not in response.content


def test_authorized_audited_retrieval_still_works(scenario):
    import pymupdf

    from apps.core.models import AuditEvent

    scenario.member.personal_id = "020202-88888"
    scenario.member.save(update_fields=["personal_id"])

    perm = Permission.objects.get(
        codename="issue_native_invoice", content_type__app_label="billing"
    )
    staff = get_user_model().objects.create_user(
        username="native-issuer", is_staff=True
    )
    staff.user_permissions.add(perm)
    staff = get_user_model().objects.get(pk=staff.pk)
    client = Client()
    client.force_login(staff)

    with frozen("2026-05-09T12:00:00"):
        preview = client.get(
            reverse("billing:native-preview", args=[scenario.pk]),
            {"month": "2026-05"},
        )
        assert preview.status_code == 200
        assert "020202-88888" not in preview.content.decode()
        inputs = preview_inputs(preview)
        assert "020202-88888" not in inputs["preview_token"]
        response = client.post(
            reverse("billing:native-confirm", args=[scenario.pk]), inputs
        )
    assert response.status_code in (302, 303)

    document = NativeInvoiceDocument.objects.get()
    assert document.member_personal_id == "020202-88888"
    download = client.get(reverse("billing:native-download", args=[document.pk]))
    assert download.status_code == 200
    assert "no-store" in download["Cache-Control"]
    with pymupdf.open(stream=body(download), filetype="pdf") as pdf:
        text = " ".join(page.get_text() for page in pdf)
    assert "020202-88888" in text

    for action in (
        AuditEvent.Action.NATIVE_INVOICE_ISSUED,
        AuditEvent.Action.NATIVE_INVOICE_DOWNLOADED,
    ):
        assert AuditEvent.objects.filter(
            action=str(action), target_id=str(document.pk)
        ).exists()


# ---------------------------------------------------------------------------
# Covered-month WIP compatibility and admin reachability
# ---------------------------------------------------------------------------


class _InvoiceRows:
    """Minimal invoice manager stand-in for materialized-obligation tests."""

    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self

    def order_by(self, *field_names):
        return list(self._rows)


def _stub_invoice(**overrides):
    from types import SimpleNamespace

    row = {
        "covered_month": None,
        "due_date": date(2026, 6, 20),
        "amount": Decimal("60.00"),
        "cancelled_at": None,
        "external_invoice_id": "",
        "external_status": "",
        "sent_at": None,
    }
    row.update(overrides)
    return SimpleNamespace(**row)


def test_materialized_date_covered_month_normalizes_before_due_month():
    from types import SimpleNamespace

    # The covered-month WIP stores a DateField: date(2026, 5, 1) must become
    # 2026-05 (not "2026-05-01"), and the coverage wins even though the stored
    # due month is June.
    coverage_may = _stub_invoice(
        covered_month=date(2026, 5, 1), due_date=date(2026, 6, 20)
    )
    record = SimpleNamespace(invoices=_InvoiceRows([coverage_may]))
    assert native_issuance.installment_obligations(record) == {
        "2026-05": Decimal("60.00")
    }

    # NULL/absent coverage keeps the prior-schema due-month fallback.
    null_coverage = _stub_invoice(covered_month=None, due_date=date(2026, 7, 20))
    record = SimpleNamespace(invoices=_InvoiceRows([null_coverage]))
    assert native_issuance.installment_obligations(record) == {
        "2026-07": Decimal("60.00")
    }

    empty_coverage = _stub_invoice(covered_month="", due_date=date(2026, 8, 20))
    record = SimpleNamespace(invoices=_InvoiceRows([empty_coverage]))
    assert native_issuance.installment_obligations(record) == {
        "2026-08": Decimal("60.00")
    }

    # Status filtering is unchanged: a remote row is not a pending obligation.
    remote = _stub_invoice(
        covered_month=date(2026, 5, 1), external_invoice_id="IN-1"
    )
    record = SimpleNamespace(invoices=_InvoiceRows([remote]))
    assert native_issuance.installment_obligations(record) == {}


def test_service_enforces_the_configured_test_series(scenario, settings):
    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    with frozen("2026-05-09T12:00:00"):
        digest = state_hash(scenario, "2026-05")
    settings.NATIVE_INVOICE_SERIES = "MMS-2026"
    with pytest.raises(native_issuance.IssuanceDisabled):
        native_issuance.issue_native_invoice(
            record_id=scenario.pk,
            month="2026-05",
            expected_state_hash=digest,
            series="MMS-2026",
        )
    settings.NATIVE_INVOICE_SERIES = ""
    with pytest.raises(native_issuance.IssuanceDisabled):
        native_issuance.issue_native_invoice(
            record_id=scenario.pk,
            month="2026-05",
            expected_state_hash=digest,
            series="TEST-W2",
        )
    assert NativeInvoiceDocument.objects.count() == 0
    assert not NativeInvoiceSequence.objects.exists()

    settings.NATIVE_INVOICE_SERIES = "TEST-W2"
    with frozen("2026-05-09T12:00:00"):
        document, created = native_issuance.issue_native_invoice(
            record_id=scenario.pk,
            month="2026-05",
            expected_state_hash=digest,
            series="TEST-W2",
        )
    assert created is True
    assert document.number_display == "TEST-W2-0001"


@pytest.mark.parametrize("state", ["cancelled", "remote"])
def test_issued_pdf_stays_reachable_after_obligation_changes(
    scenario, staff_client, state
):
    BillingInvoice.objects.create(
        billing_record=scenario,
        sequence=1,
        due_date=date(2026, 5, 20),
        amount=Decimal("50.00"),
    )
    with frozen("2026-05-09T12:00:00"):
        document, _ = issue(scenario, month="2026-05")

    invoice = BillingInvoice.objects.get(billing_record=scenario)
    if state == "cancelled":
        invoice.cancelled_at = timezone.now()
        invoice.cancellation_reason = "synthetic"
        invoice.save(update_fields=["cancelled_at", "cancellation_reason"])
    else:
        invoice.external_invoice_id = "IN-9"
        invoice.external_status = "synced"
        invoice.save(update_fields=["external_invoice_id", "external_status"])

    # The obligation is no longer pending, but the issued evidence stays
    # reachable from the billing record through the audited download endpoint.
    assert native_issuance.installment_obligations(scenario) == {}
    page = staff_client.get(
        reverse("admin:billing_billingrecord_change", args=[scenario.pk])
    )
    assert page.status_code == 200
    assert reverse("billing:native-download", args=[document.pk]) in page.content.decode()
    download = staff_client.get(
        reverse("billing:native-download", args=[document.pk])
    )
    assert download.status_code == 200
    assert body(download) == bytes(document.pdf_bytes)


def test_evidence_accepts_a_long_guardian_display_name(scenario):
    long_name = ("Ļoti garš vecāka vārds un uzvārds " * 14).strip()
    assert len(long_name) > 255
    document = NativeInvoiceDocument.objects.create(
        billing_record=scenario,
        series="TEST-W2",
        number=42,
        covered_month="2026-05",
        issue_date=date(2026, 5, 1),
        due_date=date(2026, 5, 10),
        amount=Decimal("50.00"),
        member_name="Rūdis Paraugs",
        guardian_name=long_name,
        pdf_bytes=b"%PDF-",
    )
    document.refresh_from_db()
    assert document.guardian_name == long_name


def test_native_only_operations_and_issuance_require_separate_controls(
    native_settings, scenario
):
    native_settings.W2_NATIVE_ONLY = True
    native_settings.W2_ISSUANCE_ENABLED = True
    actor = get_user_model().objects.create_superuser(username="issue-controls")

    with frozen("2026-05-09T12:00:00"):
        with pytest.raises(native_issuance.IssuanceDisabled, match="operations_not_ready"):
            issue(scenario, actor=actor)
        native_settings.W2_OPERATIONS_READY = True
        native_settings.W2_ISSUANCE_ENABLED = False
        with pytest.raises(native_issuance.IssuanceDisabled, match="issuance_paused"):
            issue(scenario, actor=actor)

    assert not NativeInvoiceSequence.objects.exists()
    assert not NativeInvoiceDocument.objects.exists()


def test_pause_after_preview_preserves_ledger(native_settings, scenario):
    with frozen("2026-05-09T12:00:00"):
        digest = state_hash(scenario)
        native_settings.W2_FINANCIAL_PAUSED = True
        with pytest.raises(native_issuance.IssuanceDisabled, match="financial_paused"):
            issue(scenario, digest=digest)
    assert not NativeInvoiceSequence.objects.exists()
    assert not NativeInvoiceDocument.objects.exists()


def test_database_hold_cannot_be_bypassed_by_omitting_native_only(
    native_settings, scenario
):
    from apps.billing.models import RecoveryHold

    native_settings.W2_NATIVE_ONLY = False
    RecoveryHold.objects.create()
    with frozen("2026-05-09T12:00:00"):
        with pytest.raises(native_issuance.IssuanceDisabled, match="recovery_required"):
            issue(scenario)
    assert not NativeInvoiceSequence.objects.exists()
    assert not NativeInvoiceDocument.objects.exists()


def test_native_only_service_requires_staff_issuance_grant(native_settings, scenario):
    native_settings.W2_NATIVE_ONLY = True
    native_settings.W2_OPERATIONS_READY = True
    native_settings.W2_ISSUANCE_ENABLED = True
    staff = get_user_model().objects.create_user(username="issue-no-grant", is_staff=True)

    with frozen("2026-05-09T12:00:00"):
        for actor in (None, staff):
            with pytest.raises(native_issuance.IssuanceForbidden, match="issuance_forbidden"):
                issue(scenario, actor=actor)

    assert not NativeInvoiceSequence.objects.exists()
    assert not NativeInvoiceDocument.objects.exists()


def test_provider_marked_duplicate_month_cannot_be_issued(scenario):
    for sequence, status in enumerate(("", "pending"), 1):
        BillingInvoice.objects.create(
            billing_record=scenario, sequence=sequence, due_date=date(2026, 5, 20),
            amount=Decimal("50.00"), external_status=status,
        )
    assert native_issuance.installment_obligations(scenario) == {}


@pytest.mark.parametrize("status", ["pending", "failed", "synced"])
def test_unresolved_provider_record_cannot_derive_native_obligations(scenario, status):
    scenario.external_status = status
    scenario.save(update_fields=["external_status"])
    assert native_issuance.installment_obligations(scenario) == {}


@pytest.mark.parametrize("detail", [{"balance": Decimal("0")}, {"payment_status": "paid"}, {"external_cancellation_status": "pending"}])
def test_payment_or_legacy_cancellation_history_blocks_issuance(scenario, detail):
    BillingInvoice.objects.create(
        billing_record=scenario, sequence=1, due_date=date(2026, 5, 20),
        amount=Decimal("50.00"), **detail,
    )
    assert native_issuance.installment_obligations(scenario) == {}


@pytest.mark.parametrize("digest", ["", "invalid", "0" * 64])
def test_staff_refuses_unverified_pdf(scenario, staff_client, digest):
    from apps.core.models import AuditEvent

    document, _ = issue(scenario)
    document.sha256 = digest
    document.save(update_fields=["sha256"])
    response = staff_client.get(reverse("billing:native-download", args=[document.pk]))
    assert response.status_code == 409
    assert "no-store" in response["Cache-Control"]
    assert bytes(document.pdf_bytes) not in response.content
    assert not AuditEvent.objects.filter(
        action=AuditEvent.Action.NATIVE_INVOICE_DOWNLOADED, target_id=str(document.pk)
    ).exists()


def test_test_pdf_has_no_transfer_instructions(scenario):
    import pymupdf

    document, _ = issue(scenario)
    with pymupdf.open(stream=bytes(document.pdf_bytes), filetype="pdf") as pdf:
        text = " ".join(page.get_text() for page in pdf)
    assert "TEST-NEMAKSĀT" in text
    assert "IBAN" not in text
    assert "Maksājuma mērķī" not in text
    assert not re.search(r"LV\d{2}[A-Z]{4}\w{13}", text)
