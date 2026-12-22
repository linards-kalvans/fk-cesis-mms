"""Subprocess-driven env-isolation tests for Django settings bootstrap.

Each distinct environment is written to a temporary .env file and loaded
by a fresh subprocess. Identical environments can share a read-only settings
snapshot. Tests that modify the parent environment use a separate subprocess.

Helper script: tests/helpers/print_settings_snapshot.py
  Contract: python print_settings_snapshot.py <temp_env_dir>
  Output: JSON snapshot of relevant Django settings on stdout.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import MappingProxyType
from typing import Any, cast

import pytest

from tests.helpers.print_settings_snapshot import _ENV_ISOLATION_KEYS

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

_WORKTREE_ROOT = Path(__file__).resolve().parent.parent
_HELPER_SCRIPT = _WORKTREE_ROOT / "tests" / "helpers" / "print_settings_snapshot.py"
_PYTHON = sys.executable


def _isolated_env() -> dict:
    """Return a copy of the parent env with tested keys cleared."""
    env = os.environ.copy()
    for key in _ENV_ISOLATION_KEYS:
        env.pop(key, None)
    return env


def _run_helper(env_dir: Path) -> dict:
    """Run the subprocess helper and return parsed JSON snapshot.

    Raises RuntimeError if the helper script is missing or exits non-zero.
    """
    if not _HELPER_SCRIPT.exists():
        raise RuntimeError(
            f"Subprocess helper not found at {_HELPER_SCRIPT}. "
            "Env-isolation tests require this script."
        )

    result = subprocess.run(
        [_PYTHON, str(_HELPER_SCRIPT), str(env_dir)],
        capture_output=True,
        text=True,
        timeout=30,
        env=_isolated_env(),
    )

    if result.returncode != 0:
        raise RuntimeError(
            f"Subprocess helper failed (exit {result.returncode}).\n"
            f"stdout: {result.stdout}\nstderr: {result.stderr}\n"
        )

    try:
        return cast(dict[str, Any], json.loads(result.stdout))
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Subprocess helper returned invalid JSON.\n"
            f"stdout: {result.stdout}\n"
            f"Error: {exc}\n"
        )


def _shared_snapshot(tmp_path_factory, name, contents):
    env_file = tmp_path_factory.mktemp(name) / ".env"
    env_file.write_text(contents)
    snapshot = _run_helper(env_file.parent)
    # This helper emits scalars and flat lists of strings.
    return MappingProxyType({
        key: tuple(value) if isinstance(value, list) else value
        for key, value in snapshot.items()
    })


@pytest.fixture(scope="module")
def site_snapshot(tmp_path_factory):
    return _shared_snapshot(
        tmp_path_factory, "site_env",
        "SITE_URL=http://isolated-test.example.com:9999\nDJANGO_SECRET_KEY=test-key\n",
    )


@pytest.fixture(scope="module")
def local_hosts_snapshot(tmp_path_factory):
    return _shared_snapshot(
        tmp_path_factory, "local_hosts_env",
        "SITE_URL=http://isolated.example.com\nDJANGO_SECRET_KEY=test-key\n",
    )


@pytest.fixture(scope="module")
def https_snapshot(tmp_path_factory):
    return _shared_snapshot(
        tmp_path_factory, "https_env",
        "SITE_URL=https://secure-tunnel.example.com\nDJANGO_SECRET_KEY=test-key\n",
    )


@pytest.fixture(scope="module")
def ocr_snapshot(tmp_path_factory):
    return _shared_snapshot(
        tmp_path_factory, "ocr_env",
        "SITE_URL=http://ocr-test.example.com\n"
        "DJANGO_SECRET_KEY=test-key\n"
        "OCR_PROVIDER_MODE=tiny_idp\n"
        "TINY_IDP_API_URL=http://tiny-idp.local/api\n"
        "TINY_IDP_API_KEY=tiny-key-12345\n"
        "OCR_ENCRYPTION_KEY=enc-key-abcdef0123456789\n",
    )


@pytest.fixture(scope="module")
def billing_defaults_snapshot(tmp_path_factory):
    return _shared_snapshot(
        tmp_path_factory, "billing_defaults_env",
        "SITE_URL=http://billing-test.example.com\nDJANGO_SECRET_KEY=test-key\n",
    )


@pytest.fixture(scope="module")
def audit_defaults_snapshot(tmp_path_factory):
    return _shared_snapshot(
        tmp_path_factory, "audit_defaults_env",
        "SITE_URL=http://audit-test.example.com\nDJANGO_SECRET_KEY=test-key\n",
    )


# ---------------------------------------------------------------------------
# Test: parent env values do NOT leak into subprocess snapshot
# ---------------------------------------------------------------------------

class TestEnvIsolationRegression:
    """Prove parent-process env vars cannot override temp .env values."""

    def test_parent_env_does_not_leak_site_url(self, tmp_path, monkeypatch):
        """Parent SITE_URL must NOT leak into subprocess snapshot."""
        parent_url = "http://PARENT-LEAK.example.com"
        temp_url = "http://temp-env-isolated.example.com:8888"

        monkeypatch.setenv("SITE_URL", parent_url)
        monkeypatch.setenv("DJANGO_SECRET_KEY", "parent-key")

        env_file = tmp_path / ".env"
        env_file.write_text(f"SITE_URL={temp_url}\nDJANGO_SECRET_KEY=temp-key\n")

        snapshot = _run_helper(tmp_path)
        assert snapshot["site_url"] == temp_url, (
            f"SITE_URL leaked from parent env: got {snapshot['site_url']}, "
            f"expected {temp_url} from temp .env."
        )

    def test_parent_env_does_not_leak_secret_key(self, tmp_path, monkeypatch):
        """Parent DJANGO_SECRET_KEY must NOT leak into subprocess snapshot."""
        parent_key = "parent-secret-key-leak"
        temp_key = "temp-secret-key-isolated"

        monkeypatch.setenv("DJANGO_SECRET_KEY", parent_key)
        monkeypatch.setenv("SITE_URL", "http://localhost")

        env_file = tmp_path / ".env"
        env_file.write_text(f"DJANGO_SECRET_KEY={temp_key}\nSITE_URL=http://temp.example.com\n")

        snapshot = _run_helper(tmp_path)
        assert snapshot["secret_key"] == temp_key, (
            f"SECRET_KEY leaked from parent env: got {snapshot['secret_key']}, "
            f"expected {temp_key} from temp .env."
        )

    def test_parent_env_does_not_leak_allowed_hosts(self, tmp_path, monkeypatch):
        """Parent ALLOWED_HOSTS must NOT leak into subprocess snapshot."""
        monkeypatch.setenv("ALLOWED_HOSTS", "parent-leak.example.com")
        monkeypatch.setenv("SITE_URL", "http://temp.example.com:7777")
        monkeypatch.setenv("DJANGO_SECRET_KEY", "test-key")

        env_file = tmp_path / ".env"
        env_file.write_text(
            "SITE_URL=http://temp.example.com:7777\n"
            "DJANGO_SECRET_KEY=test-key\n"
        )

        snapshot = _run_helper(tmp_path)
        assert "parent-leak.example.com" not in snapshot["allowed_hosts"], (
            f"ALLOWED_HOSTS leaked from parent env: {snapshot['allowed_hosts']}."
        )


# ---------------------------------------------------------------------------
# Test: subprocess helper exists and produces valid JSON
# ---------------------------------------------------------------------------

class TestSubprocessBootstrap:
    """Verify the subprocess helper path is wired correctly."""

    def test_helper_script_exists(self):
        """The subprocess helper script must exist at the expected path."""
        assert _HELPER_SCRIPT.exists(), (
            f"Subprocess helper not found at {_HELPER_SCRIPT}. "
            "Env-isolation tests require this script."
        )

    def test_helper_produces_valid_json(self, tmp_path):
        """Helper must output valid JSON when given a temp .env directory."""
        env_file = tmp_path / ".env"
        env_file.write_text("SITE_URL=http://example.com\nDJANGO_SECRET_KEY=test-key\n")

        snapshot = _run_helper(tmp_path)
        assert isinstance(snapshot, dict)
        assert "site_url" in snapshot
        assert "secret_key" in snapshot
        assert "allowed_hosts" in snapshot


# ---------------------------------------------------------------------------
# Test: SITE_URL from temp .env
# ---------------------------------------------------------------------------

class TestSiteUrlFromEnv:
    """SITE_URL must come from the temp .env file, not from user's .env."""

    def test_site_url_from_temp_dotenv(self, site_snapshot):
        """settings.SITE_URL must match the SITE_URL written to temp .env."""
        temp_url = "http://isolated-test.example.com:9999"
        snapshot = site_snapshot
        assert snapshot["site_url"] == temp_url, (
            f"Expected SITE_URL={temp_url}, got {snapshot['site_url']}. "
            "SITE_URL is not being read from the temp .env file."
        )


# ---------------------------------------------------------------------------
# Test: SECRET_KEY from temp .env
# ---------------------------------------------------------------------------

class TestSecretKeyFromEnv:
    """SECRET_KEY must come from the temp .env file, not from user's .env."""

    def test_secret_key_from_temp_dotenv(self, tmp_path):
        """settings.SECRET_KEY must match the DJANGO_SECRET_KEY written to temp .env."""
        temp_key = "super-secret-key-from-temp-env-xyz789"
        env_file = tmp_path / ".env"
        env_file.write_text(f"DJANGO_SECRET_KEY={temp_key}\nSITE_URL=http://localhost\n")

        snapshot = _run_helper(tmp_path)
        assert snapshot["secret_key"] == temp_key, (
            f"Expected SECRET_KEY={temp_key}, got {snapshot['secret_key']}. "
            "SECRET_KEY is not being read from the temp .env file."
        )


# ---------------------------------------------------------------------------
# Test: ALLOWED_HOSTS contains site hostname + local dev hosts
# ---------------------------------------------------------------------------

class TestAllowedHosts:
    """ALLOWED_HOSTS must derive from temp .env SITE_URL and include dev hosts."""

    def test_allowed_hosts_contains_site_hostname(self, site_snapshot):
        """ALLOWED_HOSTS must include the hostname extracted from temp .env SITE_URL."""
        snapshot = site_snapshot
        allowed = snapshot["allowed_hosts"]
        assert "isolated-test.example.com" in allowed, (
            f"ALLOWED_HOSTS={allowed} must contain 'isolated-test.example.com' "
            "derived from temp .env SITE_URL."
        )

    def test_allowed_hosts_contains_localhost(self, local_hosts_snapshot):
        """ALLOWED_HOSTS must include 'localhost' for local dev."""
        snapshot = local_hosts_snapshot
        allowed = snapshot["allowed_hosts"]
        assert "localhost" in allowed, (
            f"ALLOWED_HOSTS={allowed} must include 'localhost'."
        )

    def test_allowed_hosts_contains_127_0_0_1(self, local_hosts_snapshot):
        """ALLOWED_HOSTS must include '127.0.0.1' for local dev."""
        snapshot = local_hosts_snapshot
        allowed = snapshot["allowed_hosts"]
        assert "127.0.0.1" in allowed, (
            f"ALLOWED_HOSTS={allowed} must include '127.0.0.1'."
        )


# ---------------------------------------------------------------------------
# Test: CSRF_TRUSTED_ORIGINS contains SITE_URL
# ---------------------------------------------------------------------------

class TestCsrfTrustedOrigins:
    """CSRF_TRUSTED_ORIGINS must contain the full SITE_URL from temp .env."""

    def test_csrf_trusted_origins_contains_site_url(self, site_snapshot):
        """CSRF_TRUSTED_ORIGINS must include the full SITE_URL from temp .env."""
        temp_url = "http://isolated-test.example.com:9999"
        snapshot = site_snapshot
        origins = snapshot["csrf_trusted_origins"]
        assert temp_url in origins, (
            f"CSRF_TRUSTED_ORIGINS={origins} must contain '{temp_url}' "
            "from temp .env SITE_URL."
        )


# ---------------------------------------------------------------------------
# Test: Secure cookie flags reflect https SITE_URL
# ---------------------------------------------------------------------------

class TestSecureCookieFlagsHttps:
    """When temp .env SITE_URL is https://, secure cookie flags must be True."""

    def test_session_cookie_secure_true_for_https(self, https_snapshot):
        """SESSION_COOKIE_SECURE must be True when SITE_URL is https://."""
        snapshot = https_snapshot
        assert snapshot["session_cookie_secure"] is True, (
            f"SESSION_COOKIE_SECURE={snapshot['session_cookie_secure']}, "
            "expected True for https:// SITE_URL."
        )

    def test_csrf_cookie_secure_true_for_https(self, https_snapshot):
        """CSRF_COOKIE_SECURE must be True when SITE_URL is https://."""
        snapshot = https_snapshot
        assert snapshot["csrf_cookie_secure"] is True, (
            f"CSRF_COOKIE_SECURE={snapshot['csrf_cookie_secure']}, "
            "expected True for https:// SITE_URL."
        )


# ---------------------------------------------------------------------------
# Test: SameSite cookie attributes reflect https SITE_URL
# ---------------------------------------------------------------------------

class TestSameSiteCookieAttrsHttps:
    """When temp .env SITE_URL is https://, SameSite attrs must be 'None'."""

    def test_session_cookie_samesite_none_for_https(self, https_snapshot):
        """SESSION_COOKIE_SAMESITE must be 'None' when SITE_URL is https://."""
        snapshot = https_snapshot
        assert snapshot["session_cookie_samesite"] == "None", (
            f"SESSION_COOKIE_SAMESITE={snapshot['session_cookie_samesite']!r}, "
            "expected 'None' for https:// SITE_URL."
        )

    def test_csrf_cookie_samesite_none_for_https(self, https_snapshot):
        """CSRF_COOKIE_SAMESITE must be 'None' when SITE_URL is https://."""
        snapshot = https_snapshot
        assert snapshot["csrf_cookie_samesite"] == "None", (
            f"CSRF_COOKIE_SAMESITE={snapshot['csrf_cookie_samesite']!r}, "
            "expected 'None' for https:// SITE_URL."
        )


# ---------------------------------------------------------------------------
# Test: OCR settings exposed as Django settings attributes
# ---------------------------------------------------------------------------

class TestOcrSettingsExposed:
    """OCR env vars must be exported as Django settings attributes.

    Bug: fk_cesis_mms.settings loads OCR env vars into os.environ via
    load_dotenv() but does NOT expose them as module-level attributes
    that django.conf.settings can read.  apps.integrations.ocr falls
    back to "stub" because getattr(settings, "OCR_PROVIDER_MODE", "stub")
    always hits the default.
    """

    def test_ocr_provider_mode_from_env(self, ocr_snapshot):
        """OCR_PROVIDER_MODE must be exported as settings.OCR_PROVIDER_MODE."""
        snapshot = ocr_snapshot
        assert snapshot["ocr_provider_mode"] == "tiny_idp", (
            f"settings.OCR_PROVIDER_MODE not exposed. Got {snapshot['ocr_provider_mode']!r}. "
            "Expected 'tiny_idp' from OCR_PROVIDER_MODE env var."
        )

    def test_tiny_idp_api_url_from_env(self, ocr_snapshot):
        """TINY_IDP_API_URL must be exported as settings.TINY_IDP_API_URL."""
        snapshot = ocr_snapshot
        assert snapshot["tiny_idp_api_url"] == "http://tiny-idp.local/api", (
            f"settings.TINY_IDP_API_URL not exposed. Got {snapshot['tiny_idp_api_url']!r}. "
            "Expected 'http://tiny-idp.local/api' from TINY_IDP_API_URL env var."
        )

    def test_tiny_idp_api_key_from_env(self, ocr_snapshot):
        """TINY_IDP_API_KEY must be exported as settings.TINY_IDP_API_KEY."""
        snapshot = ocr_snapshot
        assert snapshot["tiny_idp_api_key"] == "tiny-key-12345", (
            f"settings.TINY_IDP_API_KEY not exposed. Got {snapshot['tiny_idp_api_key']!r}. "
            "Expected 'tiny-key-12345' from TINY_IDP_API_KEY env var."
        )

    def test_ocr_encryption_key_from_env(self, ocr_snapshot):
        """OCR_ENCRYPTION_KEY must be exported as settings.OCR_ENCRYPTION_KEY."""
        snapshot = ocr_snapshot
        assert snapshot["ocr_encryption_key"] == "enc-key-abcdef0123456789", (
            f"settings.OCR_ENCRYPTION_KEY not exposed. Got {snapshot['ocr_encryption_key']!r}. "
            "Expected 'enc-key-abcdef0123456789' from OCR_ENCRYPTION_KEY env var."
        )

    def test_ocr_settings_defaults_without_env(self, tmp_path):
        """When OCR env vars are absent, settings must export sensible defaults."""
        env_file = tmp_path / ".env"
        env_file.write_text(
            "SITE_URL=http://no-ocr.example.com\n"
            "DJANGO_SECRET_KEY=test-key\n"
            # Explicitly blank OCR vars so they are present in os.environ
            # before the project .env loads; override=False preserves them.
            "OCR_PROVIDER_MODE=\n"
            "TINY_IDP_API_URL=\n"
            "TINY_IDP_API_KEY=\n"
            "OCR_ENCRYPTION_KEY=\n"
        )
        snapshot = _run_helper(tmp_path)
        assert snapshot["ocr_provider_mode"] == "stub", (
            f"Expected ocr_provider_mode='stub' default, got {snapshot['ocr_provider_mode']!r}."
        )
        assert snapshot["tiny_idp_api_url"] == "", (
            f"Expected tiny_idp_api_url='' default, got {snapshot['tiny_idp_api_url']!r}."
        )
        assert snapshot["tiny_idp_api_key"] == "", (
            f"Expected tiny_idp_api_key='' default, got {snapshot['tiny_idp_api_key']!r}."
        )
        assert snapshot["ocr_encryption_key"] == "", (
            f"Expected ocr_encryption_key='' default, got {snapshot['ocr_encryption_key']!r}."
        )


class TestBillingAutosendSettingsExposed:
    """BILLING_AUTOSEND_ENABLED / BILLING_SEND_DUE_HOUR exposed as settings,
    asserted via the subprocess-isolation pattern so the defaults are tested
    without leakage from the runner's ambient env (these keys are cleared by
    _ENV_ISOLATION_KEYS before the temp .env loads)."""

    def _billing_env(self, tmp_path, extra: str = "") -> dict:
        env_file = tmp_path / ".env"
        env_file.write_text(
            "SITE_URL=http://billing-test.example.com\n"
            "DJANGO_SECRET_KEY=test-key\n" + extra
        )
        return _run_helper(tmp_path)

    def test_autosend_defaults_off_when_unset(self, billing_defaults_snapshot):
        snapshot = billing_defaults_snapshot
        assert snapshot["billing_autosend_enabled"] is False

    def test_autosend_enabled_from_env(self, tmp_path):
        snapshot = self._billing_env(tmp_path, "BILLING_AUTOSEND_ENABLED=true\n")
        assert snapshot["billing_autosend_enabled"] is True

    def test_send_due_hour_defaults_to_4_when_unset(self, billing_defaults_snapshot):
        snapshot = billing_defaults_snapshot
        assert snapshot["billing_send_due_hour"] == 4

    def test_send_due_hour_from_env(self, tmp_path):
        snapshot = self._billing_env(tmp_path, "BILLING_SEND_DUE_HOUR=6\n")
        assert snapshot["billing_send_due_hour"] == 6


class TestAuditRetentionSettingsExposed:
    """AUDIT_RETENTION_DAYS / AUDIT_PRUNE_HOUR exposed as settings, asserted via
    the subprocess-isolation snapshot so defaults aren't polluted by ambient env."""

    def _audit_env(self, tmp_path, extra: str = "") -> dict:
        env_file = tmp_path / ".env"
        env_file.write_text(
            "SITE_URL=http://audit-test.example.com\n"
            "DJANGO_SECRET_KEY=test-key\n" + extra
        )
        return _run_helper(tmp_path)

    def test_retention_days_default(self, audit_defaults_snapshot):
        snapshot = audit_defaults_snapshot
        assert snapshot["audit_retention_days"] == 730

    def test_retention_days_from_env(self, tmp_path):
        snapshot = self._audit_env(tmp_path, "AUDIT_RETENTION_DAYS=365\n")
        assert snapshot["audit_retention_days"] == 365

    def test_prune_hour_default(self, audit_defaults_snapshot):
        snapshot = audit_defaults_snapshot
        assert snapshot["audit_prune_hour"] == 2


class TestAgreementDocumentModeSettingsExposed:
    """AGREEMENT_DOCUMENT_MODE must default to local for new rows without
    leaking an ambient override from the test runner."""

    def _agreement_env(self, tmp_path, extra: str = "") -> dict:
        env_file = tmp_path / ".env"
        env_file.write_text(
            "SITE_URL=http://agreement-test.example.com\n"
            "DJANGO_SECRET_KEY=test-key\n" + extra
        )
        return _run_helper(tmp_path)

    def test_document_mode_defaults_to_local_when_unset(self, tmp_path):
        snapshot = self._agreement_env(tmp_path)
        assert snapshot["agreement_document_mode"] == "local"

    def test_blank_document_mode_defaults_to_local(self, tmp_path):
        snapshot = self._agreement_env(tmp_path, "AGREEMENT_DOCUMENT_MODE=\n")
        assert snapshot["agreement_document_mode"] == "local"

    def test_explicit_document_mode_override_is_preserved(self, tmp_path):
        snapshot = self._agreement_env(
            tmp_path, "AGREEMENT_DOCUMENT_MODE=docuseal\n"
        )
        assert snapshot["agreement_document_mode"] == "docuseal"


def test_w2_switches_are_isolated_from_runner(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("W2_NATIVE_ONLY", "true")
    monkeypatch.setenv("INVOICE_NINJA_API_URL", "https://example.invalid")
    (tmp_path / ".env").write_text("SITE_URL=https://fixture.invalid\n")
    assert _run_helper(tmp_path)["site_url"] == "https://fixture.invalid"


def test_native_mode_refuses_legacy_adapter_at_startup(tmp_path):
    (tmp_path / ".env").write_text(
        "W2_NATIVE_ONLY=true\nINVOICE_NINJA_API_URL=https://example.invalid\n"
    )
    with pytest.raises(RuntimeError, match="Remove legacy provider configuration"):
        _run_helper(tmp_path)
