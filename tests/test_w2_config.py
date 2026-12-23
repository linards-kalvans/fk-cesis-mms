"""Persistent TEST settings are validated before web or worker operations."""

import json
import os
import subprocess
from itertools import product
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.core.exceptions import ImproperlyConfigured

from fk_cesis_mms import w2_config
from fk_cesis_mms.w2_debug import W2ExceptionReporterFilter
from tests.helpers.print_settings_snapshot import _ENV_ISOLATION_KEYS

SOURCES = "NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES"
ACCOUNTS = "NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS"
KEYS = "NATIVE_INVOICE_TEST_FIDAVISTA_KEYS"
EVIDENCE = "NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES"
TERMINATION = "NATIVE_INVOICE_TEST_TERMINATION_FIXTURES"
BANK = "fixture:bank"
ACCOUNT = "SYNTHETIC-ACCOUNT-ALPHA"
TRANSACTION_KEY = "a1" * 32
PAYER_KEY = "b2" * 32


def _write_readonly_config(path: Path, data: str | bytes) -> None:
    candidate = path.with_suffix(".new")
    candidate.write_bytes(data.encode() if isinstance(data, str) else data)
    candidate.chmod(0o440)
    candidate.replace(path)


@pytest.fixture
def config():
    return {
        SOURCES: {BANK: "Synthetic bank", "fixture:manual": "Manual"},
        ACCOUNTS: {BANK: ACCOUNT},
        KEYS: {BANK: TRANSACTION_KEY},
        EVIDENCE: {},
        TERMINATION: {},
    }


@pytest.fixture
def profile(tmp_path, config):
    path = tmp_path / "synthetic-config"
    _write_readonly_config(path, json.dumps(config))
    return SimpleNamespace(
        W2_NATIVE_ONLY=True,
        NATIVE_INVOICE_SERIES="TEST-DEV",
        W2_TEST_CONFIG_FILE=str(path),
        W2_PAYER_KEY=PAYER_KEY,
        NATIVE_INVOICE_TEST_REGISTER_QUARANTINE=[],
        **dict.fromkeys(w2_config.TEST_GATES, True),
        **config,
    )


@pytest.fixture
def trusted_mount(monkeypatch, profile):
    """Simulate container metadata while reading and checking a real file."""
    original_stat = os.fstat
    original_vfs = os.fstatvfs
    expected_path = Path(profile.W2_TEST_CONFIG_FILE)

    def is_config(fd):
        return Path(f"/proc/self/fd/{fd}").readlink() == expected_path

    def fake_stat(fd):
        actual = original_stat(fd)
        if not is_config(fd):
            return actual
        return SimpleNamespace(st_mode=actual.st_mode, st_uid=0, st_gid=10001)

    def fake_vfs(fd):
        if not is_config(fd):
            return original_vfs(fd)
        return SimpleNamespace(f_flag=os.ST_RDONLY)

    monkeypatch.setattr(w2_config.os, "fstat", fake_stat)
    monkeypatch.setattr(w2_config.os, "fstatvfs", fake_vfs)


def test_load_and_revalidate_config(profile, config, trusted_mount):
    assert w2_config.load_test_config(profile) == config
    w2_config.validate_dev_config(profile)


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("UNSUPPORTED-SENTINEL", {}, "exactly five"),
        (SOURCES, None, "must be objects"),
        (SOURCES, {"": "Synthetic"}, "invalid reconciliation sources"),
        (SOURCES, {BANK: " "}, "invalid reconciliation sources"),
        (SOURCES, {BANK: "broken\u0000"}, "invalid reconciliation sources"),
        (ACCOUNTS, {}, "invalid statement"),
        (ACCOUNTS, {BANK: 12345}, "invalid statement"),
        (ACCOUNTS, {BANK: " invalid "}, "invalid statement"),
        (ACCOUNTS, {"unconfigured": ACCOUNT}, "inconsistent"),
        (KEYS, {}, "lowercase hexadecimal"),
        (KEYS, {BANK: "az" * 32}, "lowercase hexadecimal"),
        (KEYS, {BANK: "A1" * 32}, "lowercase hexadecimal"),
        (KEYS, {BANK: "a1" * 31}, "lowercase hexadecimal"),
        (KEYS, {"fixture:manual": TRANSACTION_KEY}, "inconsistent"),
        (EVIDENCE, {"101": {"fixture": "unsupported-state"}}, "invalid payment evidence"),
        (EVIDENCE, {"101": {"fixture": []}}, "invalid payment evidence"),
        (EVIDENCE, {"101": {}}, "invalid payment evidence"),
        (EVIDENCE, {"0": {"fixture": "verified_zero"}}, "invalid payment evidence"),
        (TERMINATION, {"01": "fixture"}, "invalid termination evidence"),
        (TERMINATION, {"9223372036854775808": "fixture"}, "invalid termination evidence"),
        (TERMINATION, {"201": {"fixture": "bad"}}, "invalid termination evidence"),
    ],
)
def test_reject_bad_schema(key, value, message, profile, config, trusted_mount):
    config[key] = value
    _write_readonly_config(Path(profile.W2_TEST_CONFIG_FILE), json.dumps(config))
    with pytest.raises(ImproperlyConfigured, match=message) as error:
        w2_config.load_test_config(profile)
    for sentinel in (ACCOUNT, TRANSACTION_KEY, "UNSUPPORTED-SENTINEL", "unsupported-state"):
        assert sentinel not in str(error.value)


@pytest.mark.parametrize("data", [b"{", b"[]", b"NaN", b"\xff", b'{"sentinel": {}, "sentinel": {}}'])
def test_reject_invalid_json(data, profile, trusted_mount):
    _write_readonly_config(Path(profile.W2_TEST_CONFIG_FILE), data)
    with pytest.raises(ImproperlyConfigured) as error:
        w2_config.load_test_config(profile)
    assert "sentinel" not in str(error.value)
    assert error.value.__context__ is None or error.value.__suppress_context__


def test_reject_missing_mapping_and_duplicate_nested_key(config, profile, trusted_mount):
    path = Path(profile.W2_TEST_CONFIG_FILE)
    config.pop(TERMINATION)
    _write_readonly_config(path, json.dumps(config))
    with pytest.raises(ImproperlyConfigured, match="exactly five"):
        w2_config.load_test_config(profile)
    _write_readonly_config(path, json.dumps(config).replace(
        f'"{BANK}": "Synthetic bank"', f'"{BANK}": "Synthetic", "{BANK}": "Duplicate"'
    ))
    with pytest.raises(ImproperlyConfigured, match="duplicate entries"):
        w2_config.load_test_config(profile)


def test_accept_evidence_sources_separate_from_reconciliation(config, profile, trusted_mount):
    config[EVIDENCE]["101"] = {"fixture:zero": "verified_zero", "fixture:unknown": "unknown"}
    config[TERMINATION]["201"] = "fixture:termination"
    _write_readonly_config(Path(profile.W2_TEST_CONFIG_FILE), json.dumps(config))
    w2_config.validate_dev_config(profile)


def test_reject_shared_accounts_and_key_reuse(config, profile, trusted_mount):
    source = "fixture:other"
    config[SOURCES][source] = "Other synthetic bank"
    config[ACCOUNTS][source] = ACCOUNT.lower()
    config[KEYS][source] = TRANSACTION_KEY
    path = Path(profile.W2_TEST_CONFIG_FILE)
    for expected in ("shared statement accounts", "reused FiDAViSta keys"):
        _write_readonly_config(path, json.dumps(config))
        with pytest.raises(ImproperlyConfigured, match=expected):
            w2_config.load_test_config(profile)
        config[ACCOUNTS][source] = "SYNTHETIC-ACCOUNT-BETA"


def test_reject_missing_file_and_symlinks(profile, tmp_path, trusted_mount):
    original = profile.W2_TEST_CONFIG_FILE
    inner = tmp_path / "real-dir"
    inner.mkdir()
    target = tmp_path / "link"
    target.symlink_to(original)
    directory_link = tmp_path / "linked-dir"
    directory_link.symlink_to(inner, target_is_directory=True)
    for path in (tmp_path / "missing", target, directory_link / "config"):
        profile.W2_TEST_CONFIG_FILE = str(path)
        with pytest.raises(ImproperlyConfigured, match="inaccessible or invalid") as error:
            w2_config.load_test_config(profile)
        assert str(path) not in str(error.value)


def test_reject_wrong_file_mode_and_writable_mount(profile, trusted_mount, monkeypatch):
    file = Path(profile.W2_TEST_CONFIG_FILE)
    file.chmod(0o644)
    with pytest.raises(ImproperlyConfigured, match="0440"):
        w2_config.load_test_config(profile)
    file.chmod(0o440)
    monkeypatch.setattr(w2_config.os, "fstatvfs", lambda _fd: SimpleNamespace(f_flag=0))
    with pytest.raises(ImproperlyConfigured, match="read-only mount"):
        w2_config.load_test_config(profile)


@pytest.mark.parametrize("uid,gid", [(1, 10001), (0, 10002)])
def test_reject_wrong_owner_and_group(profile, trusted_mount, monkeypatch, uid, gid):
    monkeypatch.setattr(
        w2_config.os, "fstat",
        lambda _fd: SimpleNamespace(st_mode=0o100440, st_uid=uid, st_gid=gid),
    )
    with pytest.raises(ImproperlyConfigured, match="root-owned 0440"):
        w2_config.load_test_config(profile)


@pytest.mark.parametrize("enabled", product((False, True), repeat=len(w2_config.TEST_GATES)))
def test_feature_dependencies_across_all_gate_combinations(profile, trusted_mount, enabled):
    for gate, value in zip(w2_config.TEST_GATES, enabled, strict=True):
        setattr(profile, gate, value)
    delivery, _correction, reconciliation, parent_balance, _register, statement = enabled
    if ((statement or parent_balance) and not reconciliation) or (parent_balance and not delivery):
        with pytest.raises(ImproperlyConfigured):
            w2_config.load_test_config(profile)
    else:
        w2_config.load_test_config(profile)


def test_preflight_rejects_changed_file_snapshot(profile, config, trusted_mount):
    config[SOURCES] = {BANK: "Changed label", "fixture:manual": "Manual"}
    _write_readonly_config(Path(profile.W2_TEST_CONFIG_FILE), json.dumps(config))
    with pytest.raises(ImproperlyConfigured, match="differs from process settings"):
        w2_config.validate_dev_config(profile)


@pytest.mark.parametrize("gate", w2_config.TEST_GATES)
def test_preflight_requires_each_test_gate(profile, trusted_mount, gate):
    setattr(profile, gate, False)
    with pytest.raises(ImproperlyConfigured, match="all six TEST feature gates"):
        w2_config.validate_dev_config(profile)


@pytest.mark.parametrize(
    ("name", "value", "message"),
    [
        ("W2_NATIVE_ONLY", False, "native-only"),
        ("NATIVE_INVOICE_SERIES", "LEGAL", "native-only"),
        ("W2_PAYER_KEY", "bad-key-sentinel", "payer key"),
        ("W2_PAYER_KEY", TRANSACTION_KEY, "distinct payer"),
        ("NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED", False, "requires reconciliation"),
        ("NATIVE_INVOICE_TEST_DELIVERY_ENABLED", False, "requires synthetic delivery"),
    ],
)
def test_reject_invalid_startup_profile(profile, trusted_mount, name, value, message):
    setattr(profile, name, value)
    with pytest.raises(ImproperlyConfigured, match=message) as error:
        w2_config.load_test_config(profile)
    assert "bad-key-sentinel" not in str(error.value)


def test_allow_empty_payer_key_only_outside_dev_preflight(profile, trusted_mount):
    profile.W2_PAYER_KEY = ""
    w2_config.load_test_config(profile)
    with pytest.raises(ImproperlyConfigured, match="payer key"):
        w2_config.validate_dev_config(profile)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("W2_EXCESS_MIN", "not-a-number"),
        ("W2_EXCESS_MIN", "NaN"),
        ("W2_EXCESS_MIN", "-1"),
        ("W2_EXCESS_MIN", "0.001"),
        ("W2_EXCESS_RATIO", "Infinity"),
        ("W2_EXCESS_RATIO", "0"),
        ("W2_EXCESS_RATIO", "1.01"),
        ("W2_REVIEW_DAYS", "0"),
        ("W2_REVIEW_DAYS", "1.8"),
        ("W2_REVIEW_DAYS", "100000"),
    ],
)
def test_invalid_reconciliation_thresholds(monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ImproperlyConfigured, match=name):
        w2_config.reconciliation_thresholds()


def test_debug_filter_redacts_contract_even_when_debug_enabled(config, profile):
    reporter_filter = W2ExceptionReporterFilter()
    for setting, value in {
        **config,
        "W2_TEST_CONFIG_FILE": profile.W2_TEST_CONFIG_FILE,
        "W2_PAYER_KEY": PAYER_KEY,
    }.items():
        assert reporter_filter.cleanse_setting(setting, value) == reporter_filter.cleansed_substitute


@pytest.mark.parametrize("entry", ["web", "qcluster"])
@pytest.mark.parametrize("file_configured", ["absent", "missing", "secure"])
def test_web_and_worker_load_the_same_contract(entry, file_configured, tmp_path, config):
    env = {key: value for key, value in os.environ.items() if key not in _ENV_ISOLATION_KEYS}
    env.update(PYTHON_DOTENV_DISABLED="1", DJANGO_SETTINGS_MODULE="fk_cesis_mms.settings")
    path = tmp_path / "private-file-sentinel"
    if file_configured != "absent":
        env.update(
            W2_TEST_CONFIG_FILE=str(path),
            W2_NATIVE_ONLY="true",
            NATIVE_INVOICE_SERIES="TEST-DEV",
            W2_PAYER_KEY=PAYER_KEY,
        )
    launch = (
        "from django.core.wsgi import get_wsgi_application; get_wsgi_application()"
        if entry == "web"
        else "import django; django.setup(); from django_q.management.commands.qcluster import Command; Command()"
    )
    setup = ""
    if file_configured == "secure":
        _write_readonly_config(path, json.dumps(config))
        setup = """
import os
from pathlib import Path
from types import SimpleNamespace
config_path = Path(os.environ["W2_TEST_CONFIG_FILE"])
real_stat, real_vfs = os.fstat, os.fstatvfs
def is_config(fd):
    return Path(f"/proc/self/fd/{fd}").readlink() == config_path
def fake_stat(fd):
    result = real_stat(fd)
    if is_config(fd):
        return SimpleNamespace(st_mode=result.st_mode, st_uid=0, st_gid=10001)
    return result
def fake_vfs(fd):
    return SimpleNamespace(f_flag=os.ST_RDONLY) if is_config(fd) else real_vfs(fd)
os.fstat, os.fstatvfs = fake_stat, fake_vfs
"""
    result = subprocess.run(
        [sys.executable, "-c", f"""
import json
from pathlib import Path
from decimal import Decimal
{setup}
{launch}
from django.conf import settings
from fk_cesis_mms.w2_config import TEST_GATES, W2TestConfig
if settings.W2_TEST_CONFIG_FILE is None:
    assert all(getattr(settings, key) == {{}} for key in W2TestConfig.__required_keys__)
    assert settings.NATIVE_INVOICE_SERIES == ""
else:
    expected = json.loads(Path(settings.W2_TEST_CONFIG_FILE).read_text())
    assert all(getattr(settings, key) == value for key, value in expected.items())
    assert settings.NATIVE_INVOICE_SERIES == "TEST-DEV"
assert all(getattr(settings, key) is False for key in TEST_GATES)
assert (settings.W2_EXCESS_MIN, settings.W2_EXCESS_RATIO, settings.W2_REVIEW_DAYS) == (
    Decimal("10"), Decimal("0.25"), 14
)
"""],
        env=env, capture_output=True, text=True, timeout=30,
    )
    if file_configured == "missing":
        assert result.returncode != 0
        assert "configuration file is inaccessible" in result.stderr
        assert "private-file-sentinel" not in result.stderr
    else:
        assert result.returncode == 0, result.stderr
        assert not result.stdout
        assert ACCOUNT not in result.stderr and TRANSACTION_KEY not in result.stderr
