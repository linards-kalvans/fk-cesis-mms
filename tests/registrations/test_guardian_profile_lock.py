"""Slice C — guardian-profile lock signal + form/view locking + visual-state hooks."""

from pathlib import Path

import pytest

from apps.registrations.forms import RegistrationApplicationForm
from apps.registrations.models import RegistrationApplication

pytestmark = pytest.mark.django_db

GUARDIAN_PROFILE_FIELDS = (
    "guardian_first_name",
    "guardian_family_name",
    "guardian_personal_id",
    "guardian_phone",
    "guardian_declared_address",
)

# Required parent-profile values per the submit contract
# (RegistrationApplicationForm.submit_required_fields minus the verified email,
# which is always readonly for parents).  phone lives on ParentAccount.
COMPLETE_GUARDIAN_PROFILE = {
    "first_name": "Anna",
    "family_name": "Ozola",
    "personal_id": "010185-12345",
    "address": "Brīvības iela 1, Cēsis",
    "phone": "+371 20000000",
}


def _build_guardian_profile(make_guardian, parent_account, **overrides):
    """Create a guardian whose parent profile is complete, minus ``overrides``."""
    values = {**COMPLETE_GUARDIAN_PROFILE, **overrides}
    if parent_account.phone != values["phone"]:
        parent_account.phone = values["phone"]
        parent_account.save(update_fields=["phone", "updated_at"])
    return make_guardian(
        parent_account,
        first_name=values["first_name"],
        family_name=values["family_name"],
        personal_id=values["personal_id"],
        address=values["address"],
    )


def _seed_prior_application(parent_account, guardian):
    """Prior application so ``get_application_prefill`` carries guardian values.

    ``/applications/new/`` prefills guardian fields from the account's latest
    application; a returning parent therefore always has one.
    """
    return RegistrationApplication.objects.create(
        parent_account=parent_account,
        guardian=guardian,
        claimed_email=parent_account.email,
    )


def _fill_guardian_profile(guardian, parent_account):
    """Populate every required profile field on an existing guardian/account."""
    guardian.first_name = COMPLETE_GUARDIAN_PROFILE["first_name"]
    guardian.family_name = COMPLETE_GUARDIAN_PROFILE["family_name"]
    guardian.personal_id = COMPLETE_GUARDIAN_PROFILE["personal_id"]
    guardian.address = COMPLETE_GUARDIAN_PROFILE["address"]
    guardian.save(
        update_fields=["first_name", "family_name", "personal_id", "address"]
    )
    if parent_account.phone != COMPLETE_GUARDIAN_PROFILE["phone"]:
        parent_account.phone = COMPLETE_GUARDIAN_PROFILE["phone"]
        parent_account.save(update_fields=["phone", "updated_at"])
    return guardian


class TestGuardianProfilePopulated:
    def test_false_when_no_guardian_linked(self):
        app = RegistrationApplication.objects.create(claimed_email="p@example.com")
        assert app.guardian_profile_populated is False

    def test_false_when_guardian_has_empty_name(self, parent_account, make_guardian):
        guardian = make_guardian(parent_account)  # first_name="" family_name="" by default
        app = RegistrationApplication.objects.create(
            parent_account=parent_account, guardian=guardian
        )
        assert app.guardian_profile_populated is False

    def test_true_when_all_required_profile_fields_set(self, parent_account, make_guardian):
        guardian = _build_guardian_profile(make_guardian, parent_account)
        app = RegistrationApplication.objects.create(
            parent_account=parent_account, guardian=guardian
        )
        assert app.guardian_profile_populated is True

    def test_false_when_only_name_parts_set(self, parent_account, make_guardian):
        """Names alone are not a complete parent profile (regression: an
        incomplete profile must stay editable)."""
        guardian = make_guardian(parent_account, first_name="Anna", family_name="Ozola")
        app = RegistrationApplication.objects.create(
            parent_account=parent_account, guardian=guardian
        )
        assert app.guardian_profile_populated is False


class TestGuardianProfileRequiredFields:
    """Each required submit-contract field gates the lock signal."""

    @pytest.mark.parametrize("missing_field", sorted(COMPLETE_GUARDIAN_PROFILE))
    def test_false_when_single_required_field_missing(
        self, parent_account, make_guardian, missing_field
    ):
        guardian = _build_guardian_profile(
            make_guardian, parent_account, **{missing_field: ""}
        )
        app = RegistrationApplication.objects.create(
            parent_account=parent_account, guardian=guardian
        )
        assert app.guardian_profile_populated is False, missing_field

    @pytest.mark.parametrize("blank_field", sorted(COMPLETE_GUARDIAN_PROFILE))
    def test_false_when_single_required_field_is_whitespace(
        self, parent_account, make_guardian, blank_field
    ):
        guardian = _build_guardian_profile(
            make_guardian, parent_account, **{blank_field: "   "}
        )
        app = RegistrationApplication.objects.create(
            parent_account=parent_account, guardian=guardian
        )
        assert app.guardian_profile_populated is False, blank_field

    def test_true_when_values_carry_surrounding_whitespace(
        self, parent_account, make_guardian
    ):
        guardian = _build_guardian_profile(
            make_guardian,
            parent_account,
            first_name="  Anna  ",
            address="  Brīvības iela 1, Cēsis  ",
        )
        app = RegistrationApplication.objects.create(
            parent_account=parent_account, guardian=guardian
        )
        assert app.guardian_profile_populated is True


class TestFormReadonlyLocking:
    def test_email_always_readonly(self):
        form = RegistrationApplicationForm()
        assert form.fields["guardian_email"].widget.attrs.get("readonly") == "readonly"

    def test_profile_fields_readonly_when_locked(self):
        form = RegistrationApplicationForm(guardian_profile_locked=True)
        for name in GUARDIAN_PROFILE_FIELDS:
            assert form.fields[name].widget.attrs.get("readonly") == "readonly", name

    def test_profile_fields_editable_when_unlocked(self):
        form = RegistrationApplicationForm(guardian_profile_locked=False)
        for name in GUARDIAN_PROFILE_FIELDS:
            assert "readonly" not in form.fields[name].widget.attrs, name


class TestWorkspaceLockWiring:
    def test_returning_parent_sees_locked_profile(self, verified_client, parent_account):
        from apps.members.services import resolve_guardian_for_account
        from apps.registrations.models import RegistrationApplication

        guardian = resolve_guardian_for_account(parent_account)
        _fill_guardian_profile(guardian, parent_account)

        app = RegistrationApplication.objects.create(
            parent_account=parent_account,
            guardian=guardian,
            claimed_email=parent_account.email,
        )
        resp = verified_client.get(f"/applications/{app.id}/")
        assert resp.status_code == 200
        assert resp.context["guardian_profile_locked"] is True
        assert resp.context["form"].fields["guardian_first_name"].widget.attrs.get("readonly") == "readonly"
        assert resp.context["form"].fields["guardian_family_name"].widget.attrs.get("readonly") == "readonly"

    def test_first_registration_profile_unlocked(self, verified_client, parent_account):
        from apps.members.services import resolve_guardian_for_account
        from apps.registrations.models import RegistrationApplication

        guardian = resolve_guardian_for_account(parent_account)  # empty profile
        app = RegistrationApplication.objects.create(
            parent_account=parent_account,
            guardian=guardian,
            claimed_email=parent_account.email,
        )
        resp = verified_client.get(f"/applications/{app.id}/")
        assert resp.status_code == 200
        assert resp.context["guardian_profile_locked"] is False
        assert "readonly" not in resp.context["form"].fields["guardian_first_name"].widget.attrs
        assert "readonly" not in resp.context["form"].fields["guardian_family_name"].widget.attrs


class TestIncompleteProfileWorkspacePaths:
    """An incomplete parent profile must stay unlocked on both the resumed
    workspace and the workspace reached by starting a new application."""

    @pytest.mark.parametrize("missing_field", sorted(COMPLETE_GUARDIAN_PROFILE))
    def test_resumed_application_with_missing_field_is_unlocked(
        self, verified_client, parent_account, make_guardian, missing_field
    ):
        guardian = _build_guardian_profile(
            make_guardian, parent_account, **{missing_field: ""}
        )
        app = RegistrationApplication.objects.create(
            parent_account=parent_account,
            guardian=guardian,
            claimed_email=parent_account.email,
        )
        resp = verified_client.get(f"/applications/{app.id}/")
        assert resp.status_code == 200
        assert resp.context["guardian_profile_locked"] is False, missing_field
        for name in GUARDIAN_PROFILE_FIELDS:
            assert "readonly" not in resp.context["form"].fields[name].widget.attrs, name
        assert "data-guardian-unlock" not in resp.content.decode()

    @pytest.mark.parametrize("missing_field", sorted(COMPLETE_GUARDIAN_PROFILE))
    def test_new_application_with_missing_field_is_unlocked(
        self, verified_client, parent_account, make_guardian, missing_field
    ):
        guardian = _build_guardian_profile(
            make_guardian, parent_account, **{missing_field: ""}
        )
        _seed_prior_application(parent_account, guardian)
        resp = verified_client.get("/applications/new/", follow=True)
        assert resp.status_code == 200
        assert resp.context["guardian_profile_locked"] is False, missing_field
        for name in GUARDIAN_PROFILE_FIELDS:
            assert "readonly" not in resp.context["form"].fields[name].widget.attrs, name

    def test_complete_profile_still_locks_resumed_application(
        self, verified_client, parent_account, make_guardian
    ):
        guardian = _build_guardian_profile(make_guardian, parent_account)
        app = RegistrationApplication.objects.create(
            parent_account=parent_account,
            guardian=guardian,
            claimed_email=parent_account.email,
        )
        resp = verified_client.get(f"/applications/{app.id}/")
        assert resp.context["guardian_profile_locked"] is True
        for name in GUARDIAN_PROFILE_FIELDS:
            assert resp.context["form"].fields[name].widget.attrs.get("readonly") == "readonly", name

    def test_complete_profile_still_locks_new_application(
        self, verified_client, parent_account, make_guardian
    ):
        guardian = _build_guardian_profile(make_guardian, parent_account)
        _seed_prior_application(parent_account, guardian)
        resp = verified_client.get("/applications/new/", follow=True)
        assert resp.context["guardian_profile_locked"] is True
        for name in GUARDIAN_PROFILE_FIELDS:
            assert resp.context["form"].fields[name].widget.attrs.get("readonly") == "readonly", name

    def test_whitespace_only_profile_stays_unlocked_on_new_application(
        self, verified_client, parent_account, make_guardian
    ):
        guardian = _build_guardian_profile(
            make_guardian, parent_account, personal_id="   "
        )
        _seed_prior_application(parent_account, guardian)
        resp = verified_client.get("/applications/new/", follow=True)
        assert resp.context["guardian_profile_locked"] is False
        assert (
            "readonly"
            not in resp.context["form"].fields["guardian_personal_id"].widget.attrs
        )

    def test_incomplete_profile_keeps_verified_email_readonly(
        self, verified_client, parent_account, make_guardian
    ):
        guardian = _build_guardian_profile(
            make_guardian, parent_account, address=""
        )
        app = RegistrationApplication.objects.create(
            parent_account=parent_account,
            guardian=guardian,
            claimed_email=parent_account.email,
        )
        resp = verified_client.get(f"/applications/{app.id}/")
        form = resp.context["form"]
        assert form.fields["guardian_email"].widget.attrs.get("readonly") == "readonly"
        html = resp.content.decode()
        assert 'id="id_guardian_email"' in html
        assert "'id_guardian_email'" not in html


class TestNewApplicationPrefillPreservesProfile:
    """GET /applications/new/ must not clear an existing parent profile.

    The prefill previously carried guardian fields only from the latest
    application, so an account whose Guardian exists without a (guardian-bearing)
    application had its name/PID/address overwritten with blanks.
    """

    def test_complete_profile_without_prior_application_is_preserved_and_locks(
        self, verified_client, parent_account, make_guardian
    ):
        guardian = _build_guardian_profile(make_guardian, parent_account)
        resp = verified_client.get("/applications/new/", follow=True)
        assert resp.status_code == 200

        guardian.refresh_from_db()
        parent_account.refresh_from_db()
        assert guardian.first_name == COMPLETE_GUARDIAN_PROFILE["first_name"]
        assert guardian.family_name == COMPLETE_GUARDIAN_PROFILE["family_name"]
        assert guardian.personal_id == COMPLETE_GUARDIAN_PROFILE["personal_id"]
        assert guardian.address == COMPLETE_GUARDIAN_PROFILE["address"]
        assert parent_account.phone == COMPLETE_GUARDIAN_PROFILE["phone"]
        # Verified email stays the OTP identity, untouched and readonly.
        assert parent_account.email == "parent@example.com"
        assert (
            resp.context["form"].fields["guardian_email"].widget.attrs.get("readonly")
            == "readonly"
        )

        assert resp.context["guardian_profile_locked"] is True
        for name in GUARDIAN_PROFILE_FIELDS:
            assert (
                resp.context["form"].fields[name].widget.attrs.get("readonly")
                == "readonly"
            ), name

    def test_partial_profile_without_prior_application_is_preserved_and_unlocked(
        self, verified_client, parent_account, make_guardian
    ):
        guardian = _build_guardian_profile(
            make_guardian, parent_account, personal_id="", address=""
        )
        resp = verified_client.get("/applications/new/", follow=True)
        assert resp.status_code == 200

        guardian.refresh_from_db()
        assert guardian.first_name == COMPLETE_GUARDIAN_PROFILE["first_name"]
        assert guardian.family_name == COMPLETE_GUARDIAN_PROFILE["family_name"]
        assert resp.context["guardian_profile_locked"] is False
        assert (
            "readonly"
            not in resp.context["form"].fields["guardian_personal_id"].widget.attrs
        )
        assert (
            "readonly"
            not in resp.context["form"].fields["guardian_declared_address"].widget.attrs
        )

    def test_profile_preserved_when_latest_application_has_no_guardian(
        self, verified_client, parent_account, make_guardian
    ):
        _build_guardian_profile(make_guardian, parent_account)
        # Legacy application without a guardian FK.
        RegistrationApplication.objects.create(
            parent_account=parent_account,
            guardian=None,
            claimed_email=parent_account.email,
        )

        resp = verified_client.get("/applications/new/", follow=True)
        assert resp.status_code == 200

        guardian = parent_account.guardian
        guardian.refresh_from_db()
        assert guardian.first_name == COMPLETE_GUARDIAN_PROFILE["first_name"]
        assert guardian.family_name == COMPLETE_GUARDIAN_PROFILE["family_name"]
        assert guardian.personal_id == COMPLETE_GUARDIAN_PROFILE["personal_id"]
        assert guardian.address == COMPLETE_GUARDIAN_PROFILE["address"]
        assert resp.context["guardian_profile_locked"] is True


class TestLockedRenderMarkup:
    def _make_locked_app(self, parent_account):
        from apps.members.services import resolve_guardian_for_account
        from apps.registrations.models import RegistrationApplication

        guardian = resolve_guardian_for_account(parent_account)
        _fill_guardian_profile(guardian, parent_account)
        return RegistrationApplication.objects.create(
            parent_account=parent_account,
            guardian=guardian,
            claimed_email=parent_account.email,
        )

    def test_locked_render_includes_unlock_toggle(self, verified_client, parent_account):
        app = self._make_locked_app(parent_account)
        html = verified_client.get(f"/applications/{app.id}/").content.decode()
        assert "data-guardian-unlock" in html
        assert "Rediģēt vecāka datus" in html

    def test_unlocked_render_omits_unlock_toggle(self, verified_client, parent_account):
        from apps.members.services import resolve_guardian_for_account
        from apps.registrations.models import RegistrationApplication

        guardian = resolve_guardian_for_account(parent_account)  # empty profile
        app = RegistrationApplication.objects.create(
            parent_account=parent_account, guardian=guardian, claimed_email=parent_account.email
        )
        html = verified_client.get(f"/applications/{app.id}/").content.decode()
        assert "data-guardian-unlock" not in html


# ---------------------------------------------------------------------------
# Visual-state hooks — approved design: stateful toggle + grayed locked fields.
# ---------------------------------------------------------------------------

_LOCKABLE_FIELDS = [
    "id_guardian_first_name",
    "id_guardian_family_name",
    "id_guardian_personal_id",
    "id_guardian_phone",
    "id_guardian_declared_address",
]


class TestGuardianLockVisualState:
    """Acceptance criteria: locked render exposes data attributes, toggle text,
    lock class hook, correct unlockable field set, and CSS contract."""

    @staticmethod
    def _locked_app(parent_account):
        from apps.members.services import resolve_guardian_for_account
        from apps.registrations.models import RegistrationApplication

        guardian = resolve_guardian_for_account(parent_account)
        _fill_guardian_profile(guardian, parent_account)
        return RegistrationApplication.objects.create(
            parent_account=parent_account,
            guardian=guardian,
            claimed_email=parent_account.email,
        )

    def test_locked_block_has_lock_state_data_attr(self, verified_client, parent_account):
        """Criterion 1: data-guardian-lock-state="locked" on the lock block."""
        app = self._locked_app(parent_account)
        html = verified_client.get(f"/applications/{app.id}/").content.decode()
        assert 'data-guardian-lock-state="locked"' in html

    def test_locked_script_contains_future_toggle_text(self, verified_client, parent_account):
        """Criterion 2: Slēgt rediģēšanu appears in the inline script alongside
        Rediģēt vecāka datus, so the client can switch the label on toggle."""
        app = self._locked_app(parent_account)
        html = verified_client.get(f"/applications/{app.id}/").content.decode()
        assert "Rediģēt vecāka datus" in html
        assert "Slēgt rediģēšanu" in html

    def test_locked_script_contains_lock_class_hook(self, verified_client, parent_account):
        """Criterion 3: fk-input--guardian-locked string in the template/script
        so JS can gray the four lockable profile fields."""
        app = self._locked_app(parent_account)
        html = verified_client.get(f"/applications/{app.id}/").content.decode()
        assert "fk-input--guardian-locked" in html

    def test_unlockable_fields_include_four_profile_exclude_email(self, verified_client, parent_account):
        """Criterion 4: The unlockable-field list contains the four profile
        field DOM ids and does NOT contain id_guardian_email."""
        app = self._locked_app(parent_account)
        html = verified_client.get(f"/applications/{app.id}/").content.decode()
        for field_id in _LOCKABLE_FIELDS:
            assert field_id in html, f"{field_id} missing from unlock script"
        # Email must NOT be in the unlockable list.  The id_guardian_email
        # input exists in the form, but the JS array literal must not list it.
        assert "'id_guardian_email'" not in html

    def test_guardian_email_is_always_rendered_with_locked_visual_class(self, verified_client, parent_account):
        """Guardian email is never editable by parents, so it should always
        use the same gray visual as locked profile fields."""
        app = self._locked_app(parent_account)
        html = verified_client.get(f"/applications/{app.id}/").content.decode()
        assert 'id="id_guardian_email"' in html
        assert 'name="guardian_email"' in html
        assert 'fk-input--guardian-locked' in html


class TestGuardianLockCssContract:
    """Criterion 5: The CSS file must define the locked-field visual class."""

    _CSS_PATH = (
        Path(__file__).resolve().parents[2] / "static" / "css" / "parent_theme.css"
    )

    def test_parent_theme_defines_fk_input_guardian_locked(self):
        css = self._CSS_PATH.read_text()
        assert ".fk-input--guardian-locked" in css
