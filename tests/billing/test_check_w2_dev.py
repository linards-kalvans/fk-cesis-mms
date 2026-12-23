import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from cryptography.fernet import Fernet
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.billing.models import RecoveryHold
from fk_cesis_mms import w2_config


@pytest.fixture
def profile(tmp_path, settings, monkeypatch):
    settings.DEBUG = False
    settings.SECRET_KEY = secrets.token_hex()
    settings.OCR_ENCRYPTION_KEY = Fernet.generate_key().decode()
    settings.SITE_URL = "https://club.example.invalid"
    settings.W2_NATIVE_ONLY = True
    settings.W2_TEST_CONFIG_FILE = "/run/secrets/w2.json"
    settings.W2_PAYER_KEY = secrets.token_hex()
    settings.INVOICE_PROVIDER_MODE = "stub"
    settings.INVOICE_NINJA_API_KEY = settings.INVOICE_NINJA_API_URL = ""
    settings.BILLING_AUTOSEND_ENABLED = False
    settings.NATIVE_INVOICE_SERIES = "TEST-DEV"
    settings.PRIVATE_DOCUMENTS_ROOT = tmp_path / "private"
    settings.PRIVATE_DOCUMENTS_ROOT.mkdir(mode=0o700)
    settings.W2_TEST_MAIL_DIRECTORY = str(settings.PRIVATE_DOCUMENTS_ROOT / "w2-mail")
    for gate in w2_config.TEST_GATES:
        setattr(settings, gate, True)
    config = {
        "NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES": {"desk": "Desk", "bank": "Bank"},
        "NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS": {"bank": "TEST-ACCOUNT"},
        "NATIVE_INVOICE_TEST_FIDAVISTA_KEYS": {"bank": secrets.token_hex()},
        "NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES": {},
        "NATIVE_INVOICE_TEST_TERMINATION_FIXTURES": {},
    }
    for key, value in config.items():
        setattr(settings, key, value)
    monkeypatch.setattr(
        w2_config, "_read_config", lambda _: json.dumps(config).encode()
    )
    mode(settings, "held")
    return settings


def mode(settings, expected):
    settings.W2_FINANCIAL_PAUSED = settings.W2_RECOVERY_REQUIRED = expected == "held"
    settings.W2_OPERATIONS_READY = expected == "test"
    settings.W2_DELIVERY_ENABLED = expected == "test"
    settings.W2_ISSUANCE_ENABLED = expected == "test"


def check(expected="held", pre=True):
    call_command("check_w2_dev", expected_mode=expected, pre_migrate=pre)


def test_parallel_bootstrap_without_database(profile):
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(check, ["held"] * 8))
    assert (profile.PRIVATE_DOCUMENTS_ROOT / "w2-mail").stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("expected", ["held", "test"])
@pytest.mark.parametrize(
    "name",
    [
        "W2_NATIVE_ONLY",
        "W2_RECOVERY_REQUIRED",
        "W2_FINANCIAL_PAUSED",
        "W2_OPERATIONS_READY",
        "W2_ISSUANCE_ENABLED",
        "W2_DELIVERY_ENABLED",
        "BILLING_AUTOSEND_ENABLED",
        *w2_config.TEST_GATES,
    ],
)
def test_single_switch_drift(profile, expected, name):
    mode(profile, expected)
    setattr(profile, name, not getattr(profile, name))
    with pytest.raises(CommandError):
        check(expected)


@pytest.mark.parametrize(
    "name",
    [
        "INVOICE_NINJA_API_URL",
        "INVOICE_NINJA_API_KEY",
        "INVOICE_PROVIDER_MODE",
        "OCR_ENCRYPTION_KEY",
        "SITE_URL",
        "W2_PAYER_KEY",
        "NATIVE_INVOICE_SERIES",
        "W2_TEST_MAIL_DIRECTORY",
    ],
)
def test_redacted(profile, name):
    setattr(profile, name, "sensitive-sentinel")
    with pytest.raises(CommandError) as error:
        check()
    assert "sensitive-sentinel" not in str(error.value)


@pytest.mark.parametrize(
    "unsafe", ["public", "nested", "parent", "link", "permissions", "missing"]
)
def test_storage_denied(profile, unsafe):
    root = profile.PRIVATE_DOCUMENTS_ROOT
    mail = root / "w2-mail"
    if unsafe == "public":
        profile.MEDIA_ROOT = root.parent
    elif unsafe == "nested":
        profile.MEDIA_ROOT = root / "files"
    elif unsafe == "parent":
        root.chmod(0o755)
    elif unsafe == "link":
        mail.symlink_to(root)
    elif unsafe == "missing":
        root.rmdir()
    else:
        mail.mkdir(mode=0o755)
    with pytest.raises(CommandError):
        check()
    if unsafe != "permissions":
        assert not mail.exists() or mail.is_symlink()


@pytest.mark.django_db
def test_hold_survives_both_modes(profile):
    check(pre=False)
    mode(profile, "test")
    check("test", pre=False)
    hold = RecoveryHold.objects.create()
    with pytest.raises(CommandError):
        check("test", pre=False)
    mode(profile, "held")
    check(pre=False)
    assert RecoveryHold.objects.get().pk == hold.pk


@pytest.mark.django_db
def test_previous_schema_denied(profile):
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connection)
    graph = executor.loader.graph
    (latest,) = graph.leaf_nodes("billing")
    # Keep the simulated history consistent even if another app depends on billing.
    for app, name in graph.backwards_plan(latest):
        executor.recorder.record_unapplied(app, name)
    check()
    with pytest.raises(CommandError, match="migration"):
        check(pre=False)


def test_dev_smtp_preflight(profile):
    profile.W2_DEV_SMTP_VERIFIED_FROM = datetime(2026, 1, 1, tzinfo=UTC)
    profile.EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    profile.EMAIL_USE_TLS = profile.EMAIL_USE_SSL = False
    with pytest.raises(CommandError, match="SMTP"):
        check()
    profile.EMAIL_USE_TLS = True
    check()
