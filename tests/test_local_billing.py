"""Start the real settings module without developer data or provider access."""

import os
import subprocess
import sys

import pytest

from tests.helpers.print_settings_snapshot import _ENV_ISOLATION_KEYS


def start(code="", **overrides):
    env = {k: v for k, v in os.environ.items() if k not in _ENV_ISOLATION_KEYS}
    env.update(PYTHON_DOTENV_DISABLED="1", DJANGO_SECRET_KEY="synthetic-key-" * 5)
    env.update(overrides)
    return subprocess.run(
        [sys.executable, "-c", "from fk_cesis_mms import settings as s\n" + code],
        env=env, capture_output=True, text=True, timeout=30,
    )


def test_local_switch():
    result = start("""
assert s.W2_NATIVE_ONLY and s.W2_ISSUANCE_ENABLED and s.W2_OPERATIONS_READY
assert s.NATIVE_INVOICE_SERIES == 'FKC'
assert s.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED
assert s.NATIVE_INVOICE_TEST_REGISTER_ENABLED
assert s.NATIVE_INVOICE_TEST_PARENT_BALANCES_ENABLED
assert s.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED
assert not s.NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED
assert not s.NATIVE_INVOICE_TEST_DELIVERY_ENABLED and not s.W2_DELIVERY_ENABLED
assert s.W2_FINANCIAL_PAUSED and s.W2_RECOVERY_REQUIRED
assert set(s.NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES) == {'local:manual','local:bank'}
assert s.NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS == {'local:bank':s.LOCAL_BILLING_IBAN}
key = s.NATIVE_INVOICE_TEST_FIDAVISTA_KEYS['local:bank']
assert len(key) == 64 and key != s.W2_PAYER_KEY and s.W2_PAYER_KEY
""", LOCAL_BILLING_ENABLED="true", W2_FINANCIAL_PAUSED="true", W2_RECOVERY_REQUIRED="true")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("env", [
    {"LOCAL_BILLING_ENABLED": "maybe"},
    {"NATIVE_INVOICE_SERIES": "TEST-DEV"},
    {"W2_TEST_CONFIG_FILE": "/nonexistent"},
    {"W2_DEV_SMTP_VERIFIED_FROM": "2026-01-01T00:00:00+00:00"},
    {"INVOICE_NINJA_API_KEY": "sentinel"},
    {"DJANGO_SECRET_KEY": "change-me-in-production"},
])
def test_local_conflicts(env):
    result = start(**{"LOCAL_BILLING_ENABLED": "true", **env})
    assert result.returncode and "ImproperlyConfigured" in result.stderr
    assert "sentinel" not in result.stderr


def test_explicit_operational_stops_win_over_local_defaults():
    result = start(
        "assert not s.W2_OPERATIONS_READY and not s.W2_ISSUANCE_ENABLED",
        LOCAL_BILLING_ENABLED="1", W2_OPERATIONS_READY="false", W2_ISSUANCE_ENABLED="0",
    )
    assert result.returncode == 0, result.stderr
