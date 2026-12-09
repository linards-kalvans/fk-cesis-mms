"""P3 — new application form prefill includes OCR-extracted values from prior apps.

Approved plan:
- New app form GET shows OCR-extracted guardian values when the canonical
  Guardian profile is still blank for that field.
- New app form GET shows OCR-extracted member values when prior app has extraction.
- New app form falls back to model values when no extraction.
- Guardian auto-reuse: active guardian identity document reused by default on new app.

Precedence (post-canonical-Guardian): the canonical Guardian value wins. OCR only
fills fields the canonical profile has not filled yet, so a corrected profile is
never reverted by a stale extraction from an older identity document.
"""

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from apps.accounts.models import ParentAccount
from apps.accounts.services import issue_magic_link
from apps.documents.models import Document, DocumentExtraction
from apps.registrations.services import create_or_update_draft, submit_application
from apps.members.models import KitSizeOption

pytestmark = pytest.mark.django_db


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _login(client: Client, account: ParentAccount) -> None:
    raw = issue_magic_link(account)
    client.get(f"/accounts/verify/{raw}/")


def _make_png(name="doc.png"):
    return SimpleUploadedFile(
        name=name,
        content=b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR",
        content_type="image/png",
    )


def _ensure_kit_sizes():
    KitSizeOption.objects.get_or_create(
        kind=KitSizeOption.Kind.SHIRT, label="S", defaults={"is_active": True},
    )
    KitSizeOption.objects.get_or_create(
        kind=KitSizeOption.Kind.SHORTS, label="S", defaults={"is_active": True},
    )
    return {
        "shirt": KitSizeOption.objects.get(kind=KitSizeOption.Kind.SHIRT, label="S"),
        "shorts": KitSizeOption.objects.get(kind=KitSizeOption.Kind.SHORTS, label="S"),
    }


# ===========================================================================
# New app prefill from OCR extraction
# ===========================================================================


class TestNewAppPrefillFromExtraction:
    """New app form must include OCR-extracted values from prior apps."""

    def test_new_app_form_does_not_overwrite_guardian_name_with_stale_ocr(self, settings):
        """Canonical guardian name parts win over a stale OCR extraction.

        The prior app stored guardian ("Prior", "Parent"); its identity document
        OCRs to ("Anna", "Bērziņa"). Starting a new application must keep the
        canonical profile instead of persisting the stale OCR name.
        """
        settings.OCR_PROVIDER_MODE = "stub"
        settings.OCR_ENCRYPTION_KEY = "SRsUd5lcWomTf9Bh9PwqxSp9zB7qq7PbyOwspQGZBrw="

        kit = _ensure_kit_sizes()
        account = ParentAccount.objects.create(
            email="prefillfromocr@example.com",
            phone="+37120000040",
        )

        # Create prior app with guardian identity doc (triggers OCR stub)
        app = create_or_update_draft(
            data={
                "guardian_email": account.email,
                "guardian_first_name": "Prior",
                "guardian_family_name": "Parent",
                "guardian_personal_id": "010101-40000",
                "guardian_phone": "+37120000040",
                "guardian_declared_address": "Riga 40",
                "member_full_name": "Prior Child",
                "member_personal_id": "010125-40000",
                "member_birth_date": "2025-01-01",
                "member_kit_size_shirt": kit["shirt"].pk,
                "member_kit_size_shorts": kit["shorts"].pk,
            },
            files={
                "guardian_identity_document": _make_png("prev_guardian.png"),
                "member_identity_document": _make_png("prev_member.png"),
                "member_portrait_document": _make_png("prev_portrait.png"),
            },
            verified_account=account,
        )
        submit_application(app, account)

        # Verify prior extraction exists
        guardian_doc = app.documents.get(
            kind=Document.Kind.GUARDIAN_IDENTITY, deleted_at__isnull=True
        )
        extraction = DocumentExtraction.objects.get(document=guardian_doc)
        assert extraction.encrypted_payload != ""

        # New app form prefill must keep the canonical guardian profile.
        client = Client()
        _login(client, account)

        resp = client.get("/applications/new/", follow=True)

        assert resp.status_code == 200
        content = resp.content.decode()
        assert 'value="Prior"' in content, (
            "Canonical guardian first name must survive a new application."
        )
        assert 'value="Parent"' in content, (
            "Canonical guardian family name must survive a new application."
        )
        # Stub OCR name for guardian_identity must not replace canonical values.
        assert 'value="Bērziņa"' not in content, (
            "Stale OCR family name must not overwrite the canonical guardian name."
        )

    def test_new_app_form_does_not_prefill_member_fields_from_prior_ocr(self, settings):
        """New app form must NOT prefill member fields from prior app OCR — each child is new."""
        settings.OCR_PROVIDER_MODE = "stub"
        settings.OCR_ENCRYPTION_KEY = "SRsUd5lcWomTf9Bh9PwqxSp9zB7qq7PbyOwspQGZBrw="

        kit = _ensure_kit_sizes()
        account = ParentAccount.objects.create(
            email="prefillmember@example.com",
            phone="+37120000041",
        )

        app = create_or_update_draft(
            data={
                "guardian_email": account.email,
                "guardian_first_name": "Prior",
                "guardian_family_name": "Parent",
                "guardian_personal_id": "010101-41000",
                "guardian_phone": "+37120000041",
                "guardian_declared_address": "Riga 41",
                "member_full_name": "Prior Child",
                "member_personal_id": "010125-41000",
                "member_birth_date": "2025-01-01",
                "member_kit_size_shirt": kit["shirt"].pk,
                "member_kit_size_shorts": kit["shorts"].pk,
            },
            files={
                "guardian_identity_document": _make_png("pm_guardian.png"),
                "member_identity_document": _make_png("pm_member.png"),
                "member_portrait_document": _make_png("pm_portrait.png"),
            },
            verified_account=account,
        )
        submit_application(app, account)

        client = Client()
        _login(client, account)

        resp = client.get("/applications/new/", follow=True)

        assert resp.status_code == 200
        content = resp.content.decode()
        # Stub member OCR returns first_name="Jānis". It must NOT appear as a
        # prefilled value in the new app form — each registration is a fresh child.
        assert 'value="Jānis' not in content, (
            "New app form must not prefill member OCR name from prior app."
        )

    def test_new_app_form_canonical_guardian_outranks_stale_ocr(self, settings):
        """Canonical guardian values win over a stale OCR extraction.

        The test uploads a guardian identity doc which triggers stub OCR.
        The stub always returns ("Anna", "Bērziņa") for guardian_identity.
        The new-app form must keep the canonical guardian name, not the stale
        document values, so corrected profile data is never reverted.
        """
        settings.OCR_PROVIDER_MODE = "stub"
        settings.OCR_ENCRYPTION_KEY = "SRsUd5lcWomTf9Bh9PwqxSp9zB7qq7PbyOwspQGZBrw="

        kit = _ensure_kit_sizes()
        account = ParentAccount.objects.create(
            email="fallbackprefill@example.com",
            phone="+37120000042",
        )

        # Create prior app with docs (triggers OCR stub for guardian_identity)
        app = create_or_update_draft(
            data={
                "guardian_email": account.email,
                "guardian_first_name": "Fallback",
                "guardian_family_name": "Parent",
                "guardian_personal_id": "010101-42000",
                "guardian_phone": "+37120000042",
                "guardian_declared_address": "Riga 42",
                "member_full_name": "Fallback Child",
                "member_personal_id": "010125-42000",
                "member_birth_date": "2025-01-01",
                "member_kit_size_shirt": kit["shirt"].pk,
                "member_kit_size_shorts": kit["shorts"].pk,
            },
            files={
                "guardian_identity_document": _make_png("fb_guardian.png"),
                "member_identity_document": _make_png("fb_member.png"),
                "member_portrait_document": _make_png("fb_portrait.png"),
            },
            verified_account=account,
        )
        submit_application(app, account)

        client = Client()
        _login(client, account)

        resp = client.get("/applications/new/", follow=True)

        assert resp.status_code == 200
        content = resp.content.decode()
        # Canonical profile values survive; stale OCR ("Anna", "Bērziņa") does not win.
        assert 'value="Fallback"' in content, (
            "Canonical guardian first name must outrank the OCR extraction."
        )
        assert 'value="Parent"' in content, (
            "Canonical guardian family name must outrank the OCR extraction."
        )
        assert 'value="Anna"' not in content, (
            "Stale OCR first name must not replace the canonical guardian name."
        )
        assert 'value="Bērziņa"' not in content, (
            "Stale OCR family name must not replace the canonical guardian name."
        )


# ---------------------------------------------------------------------------
# Helpers for direct-injection normalization tests
# ---------------------------------------------------------------------------


def _inject_completed_extraction(
    settings,
    *,
    account,
    kind,
    first_name,
    last_name,
    personal_id="010101-99999",
):
    """Create a submitted prior app with a COMPLETED document + extraction.

    Bypasses the OCR pipeline so the test can inject arbitrary casing
    directly into the encrypted payload.
    """
    from apps.documents.ocr import encrypt_json
    from apps.registrations.models import RegistrationApplication

    settings.OCR_ENCRYPTION_KEY = "SRsUd5lcWomTf9Bh9PwqxSp9zB7qq7PbyOwspQGZBrw="

    app = RegistrationApplication.objects.create(
        parent_account=account,
        status=RegistrationApplication.Status.SUBMITTED,
    )
    doc = Document.objects.create(
        application=app,
        kind=kind,
        file=f"private-uploads/test/{kind}.png",
        content_type="image/png",
        ocr_status=Document.OcrStatus.COMPLETED,
    )
    payload = {
        "subject": kind.split("_")[0],
        "person_fields": {
            "first_name": first_name,
            "last_name": last_name,
            "personal_id": personal_id,
        },
        "document_metadata": {},
        "confidence": {},
        "flags": [],
        "raw_reference": {"provider": "tiny_idp"},
    }
    DocumentExtraction.objects.create(
        document=doc,
        subject_role=kind.split("_")[0],
        provider="tiny_idp",
        extraction_schema_version="v1",
        encrypted_payload=encrypt_json(payload),
        encrypted_summary=encrypt_json("noop"),
    )
    return app


class TestCanonicalGuardianOutranksStaleOcr:
    """A new application must never persist stale OCR over the canonical Guardian.

    OCR prefills only canonical fields that are still blank, so a corrected
    parent profile is preserved while first-time OCR prefill still works.
    """

    @staticmethod
    def _account_with_guardian(email, phone, **guardian_fields):
        from apps.members.models import Guardian as GuardianModel
        from apps.registrations.models import RegistrationApplication

        account = ParentAccount.objects.create(email=email, phone=phone)
        guardian = GuardianModel.objects.create(
            parent_account=account, **guardian_fields
        )
        RegistrationApplication.objects.create(
            parent_account=account,
            guardian=guardian,
            status=RegistrationApplication.Status.SUBMITTED,
        )
        return account, guardian

    def test_new_application_keeps_corrected_profile_over_stale_ocr(self, settings):
        account, guardian = self._account_with_guardian(
            "corrected-ocr@example.com",
            "+37120000050",
            first_name="Anna",
            family_name="Ozola",
            personal_id="010101-77777",
            address="Cēsis 1",
        )
        _inject_completed_extraction(
            settings,
            account=account,
            kind=Document.Kind.GUARDIAN_IDENTITY,
            first_name="JĀNIS",
            last_name="BĒRZIŅŠ",
            personal_id="010101-88888",
        )

        client = Client()
        _login(client, account)
        resp = client.get("/applications/new/", follow=True)
        assert resp.status_code == 200

        guardian.refresh_from_db()
        assert guardian.first_name == "Anna"
        assert guardian.family_name == "Ozola"
        assert guardian.personal_id == "010101-77777"
        assert guardian.address == "Cēsis 1"
        assert resp.context["guardian_profile_locked"] is True, (
            "A preserved complete profile must still lock the workspace."
        )

        # Verified email stays untouched and readonly.
        account.refresh_from_db()
        assert account.email == "corrected-ocr@example.com"
        assert (
            resp.context["form"].fields["guardian_email"].widget.attrs.get("readonly")
            == "readonly"
        )

    def test_new_application_fills_blank_profile_fields_from_ocr(self, settings):
        account, guardian = self._account_with_guardian(
            "blank-ocr@example.com",
            "+37120000050",
            first_name="",
            family_name="Ozola",
            personal_id="",
            address="",
        )
        _inject_completed_extraction(
            settings,
            account=account,
            kind=Document.Kind.GUARDIAN_IDENTITY,
            first_name="JĀNIS",
            last_name="BĒRZIŅŠ",
            personal_id="010101-88888",
        )

        client = Client()
        _login(client, account)
        resp = client.get("/applications/new/", follow=True)
        assert resp.status_code == 200

        guardian.refresh_from_db()
        # Blank canonical fields are filled from the extraction (normalized)...
        assert guardian.first_name == "Jānis"
        assert guardian.personal_id == "010101-88888"
        # ...while populated canonical fields are preserved.
        assert guardian.family_name == "Ozola"
        # OCR supplies no address, and none is invented.
        assert guardian.address == ""
        assert resp.context["guardian_profile_locked"] is False
        assert (
            "readonly"
            not in resp.context["form"].fields["guardian_declared_address"].widget.attrs
        )

    def test_new_application_keeps_blank_profile_when_no_ocr(self, settings):
        account, guardian = self._account_with_guardian(
            "blank-no-ocr@example.com",
            "+37120000050",
            first_name="",
            family_name="",
            personal_id="",
            address="",
        )

        client = Client()
        _login(client, account)
        resp = client.get("/applications/new/", follow=True)
        assert resp.status_code == 200

        guardian.refresh_from_db()
        assert guardian.first_name == ""
        assert guardian.family_name == ""
        assert guardian.personal_id == ""
        assert guardian.address == ""
        assert resp.context["guardian_profile_locked"] is False
        assert (
            "readonly"
            not in resp.context["form"].fields["guardian_first_name"].widget.attrs
        )

    def test_new_application_treats_whitespace_profile_field_as_blank(self, settings):
        account, guardian = self._account_with_guardian(
            "whitespace-ocr@example.com",
            "+37120000050",
            first_name="   ",
            family_name="Ozola",
            personal_id="010101-77777",
            address="Cēsis 1",
        )
        _inject_completed_extraction(
            settings,
            account=account,
            kind=Document.Kind.GUARDIAN_IDENTITY,
            first_name="JĀNIS",
            last_name="BĒRZIŅŠ",
            personal_id="010101-88888",
        )

        client = Client()
        _login(client, account)
        resp = client.get("/applications/new/", follow=True)
        assert resp.status_code == 200

        guardian.refresh_from_db()
        assert guardian.first_name == "Jānis"
        assert guardian.family_name == "Ozola"
        assert guardian.personal_id == "010101-77777"


class TestPrefillNormalization:
    """OCR-derived prefill values must be Latvian title-case, even when the
    encrypted payload stores ALL CAPS provider data."""

    def test_guardian_name_parts_prefill_is_title_case(self, settings):
        from apps.registrations.services import get_application_prefill

        account = ParentAccount.objects.create(
            email="normalize-guardian@example.com",
            phone="+37120000090",
        )
        _inject_completed_extraction(
            settings,
            account=account,
            kind=Document.Kind.GUARDIAN_IDENTITY,
            first_name="JĀNIS",
            last_name="BĒRZIŅŠ",
        )

        prefill = get_application_prefill(account)

        # OCR value wins; must be exactly the normalized OCR name (no model-value prefix).
        assert prefill["guardian_first_name"] == "Jānis"
        assert prefill["guardian_family_name"] == "Bērziņš"

    def test_member_full_name_absent_from_new_app_prefill(self, settings):
        from apps.registrations.services import get_application_prefill

        account = ParentAccount.objects.create(
            email="normalize-member@example.com",
            phone="+37120000091",
        )
        _inject_completed_extraction(
            settings,
            account=account,
            kind=Document.Kind.MEMBER_IDENTITY,
            first_name="ANNA",
            last_name="KALNIŅA-BĒRZIŅA",
        )

        prefill = get_application_prefill(account)

        # Member fields must not bleed into new-app prefill.
        assert "member_full_name" not in prefill


# ===========================================================================
# Guardian auto-reuse on /applications/new/
# (folded from RED-phase test_p3_remaining_gaps.py)
# ===========================================================================


def _create_submitted_app_with_ocr(email: str):
    """Create a submitted application with guardian, member, and portrait docs in stub OCR mode."""
    kit = _ensure_kit_sizes()
    account = ParentAccount.objects.create(email=email, phone="+37120000040")
    app = create_or_update_draft(
        data={
                "guardian_email": email,
                "guardian_first_name": "Auto Reuse",
                "guardian_family_name": "Parent",
            "guardian_personal_id": "010101-20202",
            "guardian_phone": "+37120000040",
            "guardian_declared_address": "Riga 40",
            "member_full_name": "Auto Reuse Child",
            "member_personal_id": "010125-20202",
            "member_birth_date": "2025-01-01",
            "member_kit_size_shirt": kit["shirt"].pk,
            "member_kit_size_shorts": kit["shorts"].pk,
            "preferred_agreement_signing": "paper",
        },
        files={
            "guardian_identity_document": _make_png("ar_guardian.png"),
            "member_identity_document": _make_png("ar_member.png"),
            "member_portrait_document": _make_png("ar_portrait.png"),
        },
        verified_account=account,
    )
    submit_application(app, account)
    return app


class TestGuardianAutoReuseDefault:
    """New application /applications/new/ must reuse prior guardian identity doc by default."""

    def test_new_app_form_shows_reusable_hint_when_extraction_exists(self, settings):
        """GET /applications/new/ must reuse the prior guardian identity doc when extraction exists.

        P3.5 redirect: /applications/new/ now redirects straight into the
        workspace, so the reuse signal moved from a hint label to an
        actual active guardian_identity Document on the new draft.
        """
        settings.OCR_PROVIDER_MODE = "stub"
        settings.OCR_ENCRYPTION_KEY = "SRsUd5lcWomTf9Bh9PwqxSp9zB7qq7PbyOwspQGZBrw="

        _create_submitted_app_with_ocr("reusehint@example.com")

        account = ParentAccount.objects.get(email="reusehint@example.com")
        client = Client()
        _login(client, account)

        resp = client.get("/applications/new/", follow=True)
        assert resp.status_code == 200

        # The new draft must have an active guardian_identity Document
        # carried over from the prior application (the reuse behavior).
        from apps.registrations.models import RegistrationApplication as _RA

        new_app = (
            _RA.objects.filter(
                parent_account=account, status=_RA.Status.DRAFT
            )
            .order_by("-created_at")
            .first()
        )
        assert new_app is not None
        assert new_app.documents.filter(
            kind=Document.Kind.GUARDIAN_IDENTITY, deleted_at__isnull=True
        ).exists()

    def test_new_app_form_no_reuse_hint_without_prior_app(self, settings):
        """GET /applications/new/ must NOT show reusable hint when no prior app exists."""
        settings.OCR_PROVIDER_MODE = "stub"
        settings.OCR_ENCRYPTION_KEY = "SRsUd5lcWomTf9Bh9PwqxSp9zB7qq7PbyOwspQGZBrw="

        account = ParentAccount.objects.create(
            email="noreuse@example.com",
            phone="+37120000055",
        )
        client = Client()
        _login(client, account)

        resp = client.get("/applications/new/", follow=True)

        assert resp.status_code == 200
        content = resp.content.decode()
        has_reusable_hint = (
            "Izmanto iepriekš" in content
            or "reusable" in content.lower()
        )
        assert not has_reusable_hint, (
            "New app form must not show reusable hint without prior app."
        )


class TestPrefillNoDoubling:
    """Guardian name from OCR must not be appended to the model value."""

    def test_guardian_name_parts_not_doubled_when_ocr_matches_model(self, settings):
        from apps.documents.models import Document, DocumentExtraction
        from apps.documents.ocr import encrypt_json
        from apps.registrations.models import RegistrationApplication
        from apps.registrations.services import get_application_prefill

        settings.OCR_ENCRYPTION_KEY = "SRsUd5lcWomTf9Bh9PwqxSp9zB7qq7PbyOwspQGZBrw="

        account = ParentAccount.objects.create(
            email="nodoubling@example.com",
            phone="+37120000070",
        )
        # Prior app model stores the same name OCR will return (normalized).
        app = RegistrationApplication.objects.create(
            parent_account=account,
            status=RegistrationApplication.Status.SUBMITTED,
        )
        doc = Document.objects.create(
            application=app,
            kind=Document.Kind.GUARDIAN_IDENTITY,
            file="private-uploads/test/nodoubling.png",
            content_type="image/png",
            ocr_status=Document.OcrStatus.COMPLETED,
        )
        DocumentExtraction.objects.create(
            document=doc,
            subject_role="guardian",
            provider="tiny_idp",
            extraction_schema_version="v1",
            encrypted_payload=encrypt_json({
                "subject": "guardian",
                "person_fields": {
                    "first_name": "ANNA",
                    "last_name": "BĒRZIŅA",
                    "personal_id": "010101-70000",
                },
                "document_metadata": {},
                "confidence": {},
                "flags": [],
                "raw_reference": {"provider": "tiny_idp"},
            }),
            encrypted_summary=encrypt_json("noop"),
        )

        prefill = get_application_prefill(account)

        # Must be exactly "Anna Bērziņa" (split into first + family), not doubled.
        assert prefill["guardian_first_name"] == "Anna"
        assert prefill["guardian_family_name"] == "Bērziņa"

    def test_submit_syncs_account_phone_from_application(self, settings):
        """Submitting an application updates account.phone so future prefill uses the new value."""
        from apps.registrations.services import get_application_prefill

        settings.OCR_PROVIDER_MODE = "stub"
        settings.OCR_ENCRYPTION_KEY = "SRsUd5lcWomTf9Bh9PwqxSp9zB7qq7PbyOwspQGZBrw="

        kit = _ensure_kit_sizes()
        account = ParentAccount.objects.create(
            email="phonesync@example.com",
            phone="+37120000001",  # account registration phone
        )

        app = create_or_update_draft(
            data={
                "guardian_email": account.email,
                "guardian_first_name": "Anna",
                "guardian_family_name": "Bērziņa",
                "guardian_personal_id": "010101-72000",
                "guardian_phone": "+37120000999",  # contact phone for this app
                "guardian_declared_address": "Riga",
                "member_full_name": "Child One",
                "member_personal_id": "010125-72001",
                "member_birth_date": "2018-01-01",
                "member_kit_size_shirt": kit["shirt"].pk,
                "member_kit_size_shorts": kit["shorts"].pk,
            },
            files={
                "guardian_identity_document": _make_png("gid.png"),
                "member_identity_document": _make_png("mid.png"),
                "member_portrait_document": _make_png("mp.png"),
            },
            verified_account=account,
        )
        submit_application(app, account)

        account.refresh_from_db()
        assert account.phone == "+37120000999"

        # Subsequent new-app prefill reads account.phone — now in sync.
        prefill = get_application_prefill(account)
        assert prefill["guardian_phone"] == "+37120000999"

    def test_member_fields_absent_from_new_app_prefill(self, settings):
        from apps.documents.models import Document, DocumentExtraction
        from apps.documents.ocr import encrypt_json
        from apps.registrations.models import RegistrationApplication
        from apps.registrations.services import get_application_prefill

        settings.OCR_ENCRYPTION_KEY = "SRsUd5lcWomTf9Bh9PwqxSp9zB7qq7PbyOwspQGZBrw="

        account = ParentAccount.objects.create(
            email="nomemberbleed@example.com",
            phone="+37120000071",
        )
        app = RegistrationApplication.objects.create(
            parent_account=account,
            status=RegistrationApplication.Status.SUBMITTED,
        )
        doc = Document.objects.create(
            application=app,
            kind=Document.Kind.MEMBER_IDENTITY,
            file="private-uploads/test/nomemberbleed.png",
            content_type="image/png",
            ocr_status=Document.OcrStatus.COMPLETED,
        )
        DocumentExtraction.objects.create(
            document=doc,
            subject_role="member",
            provider="tiny_idp",
            extraction_schema_version="v1",
            encrypted_payload=encrypt_json({
                "subject": "member",
                "person_fields": {
                    "first_name": "JĀNIS",
                    "last_name": "BĒRZIŅŠ",
                    "personal_id": "010125-71000",
                },
                "document_metadata": {},
                "confidence": {},
                "flags": [],
                "raw_reference": {"provider": "tiny_idp"},
            }),
            encrypted_summary=encrypt_json("noop"),
        )

        prefill = get_application_prefill(account)

        # Member fields must NOT appear in new-app prefill.
        assert "member_full_name" not in prefill
        assert "member_personal_id" not in prefill
