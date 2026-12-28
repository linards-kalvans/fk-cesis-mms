import pymupdf
import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core import signing
from django.urls import reverse

from apps.billing import native_batch, native_issuance
from apps.billing.models import BillingRecord, NativeInvoiceDocument, NativeInvoiceSequence
from apps.core.models import AuditEvent
from tests.billing.test_local_discounts import imported as imported, local_profile as local_profile
from tests.billing.test_native_issuance import (
    frozen,
    issue,
    native_settings as native_settings,
    preview_inputs,
    scenario as scenario,
    state_hash,
)


SERIES = "FKC-2026"
MAY = "2026-05"
NOW = "2026-05-05T12:00:00"
CHILD_ID = "010100-00000"
GUARDIAN_ID = "020200-00000"
MISSING_ID_LABEL = "Biedram nav norādīts personas kods. Papildiniet biedra datus un sagatavojiet jaunu priekšskatījumu."


def set_personal_id(person, value):
    person.personal_id = value
    person.save(update_fields=["personal_id"])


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
    series = SERIES
    staff = get_user_model().objects.create_user(username="local-issuer", is_staff=True)
    issuer_permission = Permission.objects.get(codename="issue_native_invoice")
    set_personal_id(scenario.member, CHILD_ID)
    set_personal_id(scenario.member.guardian, GUARDIAN_ID)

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
        assert document.member_personal_id == CHILD_ID
        original = bytes(document.pdf_bytes)
        with pymupdf.open(stream=original, filetype="pdf") as pdf:
            assert len(pdf) == 1
            extracted = pdf[0].get_text()
        assert "LV39BANK0000000000001" in extracted
        text = " ".join(extracted.split())
        description = "Futbola treniņu un spēļu nodrošināšana — Rūdis Paraugs (2026-05)"
        assert text.count(description) == 2
        assert "Maksājuma mērķī norādi rēķina numuru: FKC-2026-0001" in text
        assert f"pievienot aprakstu: {description.removesuffix(' (2026-05)')} p.k: {CHILD_ID} (2026-05)" in text
        assert f"Personas kods: {CHILD_ID}" in text
        assert text.count(CHILD_ID) == 2
        assert document.plan_name not in text
        assert "TEST-NEMAKSĀT" not in extracted
        assert GUARDIAN_ID not in extracted
        audit = AuditEvent.objects.get(action=AuditEvent.Action.NATIVE_INVOICE_ISSUED)
        assert audit.metadata == {"series": series, "number": 1, "covered_month": MAY}

        set_personal_id(scenario.member, "")
        local_settings.LOCAL_BILLING_IBAN = "LV66BANK0000000000000"
        replay, created = issue(scenario, series=series, actor=staff, digest=confirmation)
        assert not created
        assert replay.pk == document.pk
        assert bytes(replay.pdf_bytes) == original
        assert NativeInvoiceSequence.objects.get().last_number == 1


def test_mixed_record_never_replays_test_evidence_as_local(scenario, settings, admin_user, admin_client):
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


@pytest.mark.parametrize("payment_mode", BillingRecord.PaymentMode.values)
@pytest.mark.parametrize("changed_id", ["", "030300-00000"])
def test_single_preview_rechecks_child_id(scenario, local_settings, admin_client, payment_mode, changed_id):
    scenario.payment_mode = payment_mode
    scenario.save(update_fields=["payment_mode"])
    month = "2026-01" if payment_mode == BillingRecord.PaymentMode.UPFRONT else MAY
    preview_url = reverse("billing:native-preview", args=[scenario.pk])
    confirm_url = reverse("billing:native-confirm", args=[scenario.pk])

    set_personal_id(scenario.member, "")
    with frozen(NOW):
        missing = admin_client.get(preview_url, {"month": month})
        assert missing.status_code == 409
        assert MISSING_ID_LABEL in missing.content.decode()
        assert native_issuance.pending_installments(scenario)[0] == []

        set_personal_id(scenario.member, CHILD_ID)
        preview = admin_client.get(preview_url, {"month": month})
        assert preview.status_code == 200
        assert CHILD_ID not in preview.content.decode()
        fields = preview_inputs(preview)
        token = signing.loads(fields["preview_token"], salt=native_issuance.PREVIEW_SALT)
        assert set(token) == {"record", "month", "state_hash"}

        set_personal_id(scenario.member, changed_id)
        refused = admin_client.post(confirm_url, fields)
        assert refused.status_code == 409
        if not changed_id:
            assert MISSING_ID_LABEL in refused.content.decode()
        assert not NativeInvoiceDocument.objects.exists()
        assert not NativeInvoiceSequence.objects.exists()

        final_id = changed_id or "040400-00000"
        set_personal_id(scenario.member, final_id)
        assert admin_client.post(confirm_url, fields).status_code == 409
        fresh = admin_client.get(preview_url, {"month": month})
        issued = admin_client.post(confirm_url, preview_inputs(fresh))
        assert issued.status_code == 302
        document = NativeInvoiceDocument.objects.get()
        assert document.number_display == "FKC-2026-0001"
        assert document.member_personal_id == final_id
        assert final_id not in issued.url


def test_mixed_batch_skips_missing_imported_id_and_requires_fresh_preview(scenario, imported, admin_user):
    set_personal_id(scenario.member, CHILD_ID)
    set_personal_id(imported.member, "")

    def preview():
        return native_batch.build_preview(
            month=MAY, series=SERIES, record_ids=[scenario.pk, imported.pk]
        )

    def confirm(proposal):
        selection = native_batch.load_preview(native_batch.sign_preview(proposal))
        return {
            row.record_id: row
            for row in native_batch.confirm_batch(selection=selection, series=SERIES, actor=admin_user)
        }

    with frozen(NOW):
        proposal = preview()
        excluded = next(row for row in proposal.rows if row.record_id == imported.pk)
        assert excluded.reason_label == MISSING_ID_LABEL
        assert proposal.issuable_count == 1
        outcomes = confirm(proposal)
        assert outcomes[scenario.pk].status == native_batch.Outcome.ISSUED
        assert outcomes[imported.pk].status == native_batch.Outcome.SKIPPED
        assert NativeInvoiceSequence.objects.get().last_number == 1

        set_personal_id(imported.member, "050500-00000")
        assert confirm(proposal)[imported.pk].status == native_batch.Outcome.STALE
        assert NativeInvoiceDocument.objects.count() == 1

        imported_preview = preview()
        set_personal_id(imported.member, "")
        assert confirm(imported_preview)[imported.pk].status == native_batch.Outcome.STALE
        assert NativeInvoiceSequence.objects.get().last_number == 1

        set_personal_id(imported.member, "060600-00000")
        outcome = confirm(preview())[imported.pk]
        assert outcome.status == native_batch.Outcome.ISSUED
        imported_document = NativeInvoiceDocument.objects.get(billing_record=imported)
        assert imported_document.member_personal_id == imported.member.personal_id
        assert imported_document.number_display == "FKC-2026-0002"


def test_single_pdf_error_does_not_expose_child_id(scenario, local_settings, admin_client, monkeypatch, caplog):
    set_personal_id(scenario.member, CHILD_ID)
    preview_url = reverse("billing:native-preview", args=[scenario.pk])
    confirm_url = reverse("billing:native-confirm", args=[scenario.pk])

    def fail_with_sensitive_input(invoice):
        raise RuntimeError(invoice.member_personal_id)

    monkeypatch.setattr(native_issuance, "render_pdf", fail_with_sensitive_input)
    with frozen(NOW):
        preview = admin_client.get(preview_url, {"month": MAY})
        response = admin_client.post(confirm_url, preview_inputs(preview))

    assert response.status_code == 503
    assert CHILD_ID not in response.content.decode()
    assert CHILD_ID not in caplog.text
    assert not NativeInvoiceSequence.objects.exists()
    assert not NativeInvoiceDocument.objects.exists()


def test_historical_without_child_id_still_downloads_and_replays(scenario, local_settings, admin_client):
    from tests.billing.test_native_delivery import body, make_document

    set_personal_id(scenario.member, "")
    previous = make_document(scenario, series=SERIES)
    original = bytes(previous.pdf_bytes)
    NativeInvoiceSequence.objects.create(series=SERIES, last_number=1)
    url = reverse("billing:native-download", args=[previous.pk])

    with frozen(NOW):
        preview = admin_client.get(reverse("billing:native-preview", args=[scenario.pk]), {"month": MAY})
        assert previous.number_display in preview.content.decode()
        replay = admin_client.post(
            reverse("billing:native-confirm", args=[scenario.pk]), preview_inputs(preview)
        )
        assert replay.status_code == 302 and replay.url == url
        assert body(admin_client.get(url)) == original
    assert NativeInvoiceSequence.objects.get().last_number == 1
    assert NativeInvoiceDocument.objects.get().member_personal_id == ""
