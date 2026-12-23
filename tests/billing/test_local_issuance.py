import pymupdf
import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission

from apps.billing import native_issuance
from apps.billing.models import NativeInvoiceDocument, NativeInvoiceSequence
from tests.billing.test_native_issuance import (
    frozen,
    issue,
    native_settings as native_settings,
    scenario as scenario,
    state_hash,
)


@pytest.fixture
def local_settings(settings):
    settings.LOCAL_BILLING_ENABLED = True
    settings.LOCAL_BILLING_IBAN = "LV66BANK0000000000000"
    settings.NATIVE_INVOICE_SERIES = "FKC-2026"
    return settings


def test_series_fence_distinguishes_local_and_test_evidence(local_settings):
    assert native_issuance.configured_series() == "FKC-2026"
    assert native_issuance.series_allowed("FKC-2026")
    assert not native_issuance.series_allowed("FKC-2027")
    assert not native_issuance.series_allowed("TEST-DEV")

    local_settings.NATIVE_INVOICE_SERIES = "TEST-DEV"
    assert native_issuance.configured_series() == ""

    local_settings.LOCAL_BILLING_ENABLED = False
    assert native_issuance.configured_series() == "TEST-DEV"
    assert native_issuance.series_allowed("TEST-OLD")
    assert not native_issuance.series_allowed("FKC-2026")


def test_local_invoice_checks_staff_and_iban_then_replays_immutable_pdf(
    scenario, local_settings
):
    series = "FKC-2026"
    staff = get_user_model().objects.create_user(username="local-issuer", is_staff=True)
    issuer_permission = Permission.objects.get(codename="issue_native_invoice")
    scenario.member.personal_id = "010100-00000"
    scenario.member.save(update_fields=["personal_id"])

    with frozen("2026-05-05T12:00:00"):
        preview = state_hash(scenario, series=series)
        with pytest.raises(native_issuance.IssuanceForbidden):
            issue(scenario, series=series, actor=staff, digest=preview)

        staff.user_permissions.add(issuer_permission)
        # Fetch a fresh instance since has_perm caches its result on the user.
        staff = get_user_model().objects.get(pk=staff.pk)
        local_settings.LOCAL_BILLING_IBAN = "LV39BANK0000000000001"
        with pytest.raises(native_issuance.StalePreview):
            issue(scenario, series=series, actor=staff, digest=preview)
        assert not NativeInvoiceSequence.objects.exists()
        assert not NativeInvoiceDocument.objects.exists()

        confirmation = state_hash(scenario, series=series)
        document, created = issue(scenario, series=series, actor=staff, digest=confirmation)
        assert created
        assert document.number_display == "FKC-2026-0001"
        assert document.member_personal_id == ""
        original = bytes(document.pdf_bytes)
        with pymupdf.open(stream=original, filetype="pdf") as pdf:
            extracted = "\n".join(page.get_text() for page in pdf)
        assert "LV39BANK0000000000001" in extracted
        assert "Maksājuma mērķis: FKC-2026-0001" in extracted
        assert "TEST-NEMAKSĀT" not in extracted
        assert "010100-00000" not in extracted

        local_settings.LOCAL_BILLING_IBAN = "LV66BANK0000000000000"
        replay, created = issue(scenario, series=series, actor=staff, digest=confirmation)
        assert not created
        assert replay.pk == document.pk
        assert bytes(replay.pdf_bytes) == original
        assert NativeInvoiceSequence.objects.get().last_number == 1


def test_mixed_record_never_replays_test_evidence_as_local(scenario, settings, admin_user, admin_client):
    from django.urls import reverse

    from apps.billing import native_batch

    with frozen("2026-05-05T12:00:00"):
        original, _ = issue(scenario)
        settings.LOCAL_BILLING_ENABLED = True
        settings.NATIVE_INVOICE_SERIES = "FKC"
        assert admin_client.get(reverse("billing:native-download", args=[original.pk])).status_code == 404
        assert native_issuance.issued_document(scenario.pk, "2026-05") is None
        with pytest.raises(native_issuance.IneligibleInstallment, match="foreign_invoice_series"):
            issue(scenario, actor=admin_user, digest="stale", series="FKC")
        batch = native_batch.build_preview(
            month="2026-05", series="FKC", record_ids=[scenario.pk]
        )
        assert batch.rows[0].reason == "foreign_invoice_series"
        assert not batch.rows[0].eligible
        assert NativeInvoiceDocument.objects.get().pk == original.pk


def test_unissued_test_cancellation_requires_review(scenario, local_settings):
    from apps.billing.models import NativeInvoiceCorrection

    NativeInvoiceCorrection.objects.create(
        billing_record=scenario, kind="cancel", covered_month="2026-05", amount="50.00",
    )
    with frozen("2026-05-05T12:00:00"):
        with pytest.raises(native_issuance.IneligibleInstallment, match="test_cancellation"):
            state_hash(scenario, series="FKC-2026")
    assert not NativeInvoiceDocument.objects.exists()
