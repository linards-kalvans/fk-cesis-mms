"""Startup contract for process-owned persistent W2 TEST configuration."""

import json
import os
import re
import stat
from decimal import Decimal
from pathlib import Path
from typing import Any, TypedDict, cast

from django.core.exceptions import ImproperlyConfigured
from django.views.decorators.debug import sensitive_variables

from apps.billing.test_contract import EVIDENCE_STATES, TEST_SERIES_PATTERN

TEST_GATES = tuple(
    f"NATIVE_INVOICE_TEST_{feature}_ENABLED"
    for feature in (
        "DELIVERY", "CORRECTIONS", "RECONCILIATION", "PARENT_BALANCES",
        "REGISTER", "STATEMENT_IMPORT",
    )
)
_CONFIG_GROUP = 10001
_MAX_CONFIG_BYTES = 1024 * 1024
_KEY = re.compile(r"[0-9a-f]{64}")
_SOURCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,254}")
_ACCOUNT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}")
_ROW_ID = re.compile(r"[1-9][0-9]{0,18}")


class W2TestConfig(TypedDict):
    NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES: dict[str, str]
    NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS: dict[str, str]
    NATIVE_INVOICE_TEST_FIDAVISTA_KEYS: dict[str, str]
    NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES: dict[str, dict[str, str]]
    NATIVE_INVOICE_TEST_TERMINATION_FIXTURES: dict[str, str]


def _config_error(reason: str) -> ImproperlyConfigured:
    # Reasons are fixed messages. Never pass paths, payloads, or parser errors.
    return ImproperlyConfigured(f"W2 TEST configuration {reason}")


@sensitive_variables()
def _open_config(path: str) -> int:
    candidate = Path(path)
    if (
        not candidate.is_absolute()
        or candidate.anchor != "/"
        or candidate.name in {"", ".."}
        or ".." in candidate.parts
        or str(candidate) != path
    ):
        raise _config_error("requires a canonical absolute file path")
    directory_flags = os.O_PATH | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open("/", directory_flags)
    try:
        # Keep each lookup anchored to a verified directory descriptor. This
        # rejects symlinks in parent components as well as at the file itself.
        for part in candidate.parts[1:-1]:
            child = os.open(part, directory_flags, dir_fd=directory)
            os.close(directory)
            directory = child
        return os.open(
            candidate.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
            dir_fd=directory,
        )
    finally:
        os.close(directory)


@sensitive_variables()
def _read_config(path: str) -> bytes:
    try:
        descriptor = _open_config(path)
        with os.fdopen(descriptor, "rb") as file:
            metadata = os.fstat(file.fileno())
            if (
                not stat.S_ISREG(metadata.st_mode)
                or stat.S_IMODE(metadata.st_mode) != 0o440
                or metadata.st_uid != 0
                or metadata.st_gid != _CONFIG_GROUP
            ):
                raise _config_error("requires a regular root-owned 0440 file for group 10001")
            if not os.fstatvfs(file.fileno()).f_flag & os.ST_RDONLY:
                raise _config_error("requires a read-only mount")
            data = file.read(_MAX_CONFIG_BYTES + 1)
    except (OSError, ValueError):
        raise _config_error("file is inaccessible or invalid") from None
    if len(data) > _MAX_CONFIG_BYTES:
        raise _config_error("file exceeds the size limit")
    return data


@sensitive_variables()
def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _config_error("contains duplicate entries")
        result[key] = value
    return result


def _valid_text(value: Any) -> bool:
    return (
        isinstance(value, str) and 0 < len(value) <= 255
        and value == value.strip() and value.isprintable()
    )


def _matches(pattern: re.Pattern[str], value: Any) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _valid_id(value: str) -> bool:
    return _matches(_ROW_ID, value) and int(value) <= 2**63 - 1


def _reject_json_constant(_: str) -> None:
    raise _config_error("requires valid UTF-8 JSON")


@sensitive_variables()
def _parse_config(data: bytes) -> W2TestConfig:
    try:
        raw = json.loads(
            data.decode("utf-8"),
            object_pairs_hook=_unique_pairs,
            parse_constant=_reject_json_constant,
        )
    except (UnicodeError, ValueError, RecursionError):
        raise _config_error("requires valid UTF-8 JSON") from None
    if not isinstance(raw, dict) or raw.keys() != W2TestConfig.__required_keys__:
        raise _config_error("requires exactly five supported mappings")
    if any(not isinstance(value, dict) for value in raw.values()):
        raise _config_error("entries must be objects")

    config = cast(W2TestConfig, raw)
    sources = config["NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES"]
    accounts = config["NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS"]
    keys = config["NATIVE_INVOICE_TEST_FIDAVISTA_KEYS"]
    evidence = config["NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES"]
    termination = config["NATIVE_INVOICE_TEST_TERMINATION_FIXTURES"]
    if not sources or any(
        not _matches(_SOURCE, source) or source.casefold().startswith("local:") or not _valid_text(label)
        for source, label in sources.items()
    ):
        raise _config_error("contains invalid reconciliation sources")
    if not accounts or any(not _matches(_ACCOUNT, value) for value in accounts.values()):
        raise _config_error("contains invalid statement account identifiers")
    if not keys or any(not _matches(_KEY, value) for value in keys.values()):
        raise _config_error("requires 32-byte lowercase hexadecimal FiDAViSta keys")
    if not keys.keys() <= accounts.keys() <= sources.keys():
        raise _config_error("contains inconsistent source relationships")
    if len({account.upper() for account in accounts.values()}) != len(accounts):
        raise _config_error("contains shared statement accounts")
    if len(set(keys.values())) != len(keys):
        raise _config_error("contains reused FiDAViSta keys")
    for row_id, entries in evidence.items():
        if not _valid_id(row_id) or not isinstance(entries, dict) or not entries or any(
            not _matches(_SOURCE, source)
            or not isinstance(state, str)
            or state not in EVIDENCE_STATES
            for source, state in entries.items()
        ):
            raise _config_error("contains invalid payment evidence fixtures")
    if any(
        not _valid_id(row_id) or not _matches(_SOURCE, source)
        for row_id, source in termination.items()
    ):
        raise _config_error("contains invalid termination evidence fixtures")
    return config


def _validate_profile(settings: Any) -> None:
    if settings.W2_NATIVE_ONLY is not True or not _matches(
        TEST_SERIES_PATTERN, settings.NATIVE_INVOICE_SERIES
    ):
        raise _config_error("requires native-only mode with an explicit TEST series")
    if (
        settings.NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED
        or settings.NATIVE_INVOICE_TEST_PARENT_BALANCES_ENABLED
    ) and not settings.NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED:
        raise _config_error("requires reconciliation for statement import and parent balances")
    if (
        settings.NATIVE_INVOICE_TEST_PARENT_BALANCES_ENABLED
        and not settings.NATIVE_INVOICE_TEST_DELIVERY_ENABLED
    ):
        raise _config_error("requires synthetic delivery for parent balances")


@sensitive_variables()
def _validate_payer_key(config: W2TestConfig, payer_key: str, *, required: bool) -> None:
    if (required or payer_key) and not _matches(_KEY, payer_key):
        raise _config_error("requires a 32-byte lowercase hexadecimal payer key")
    if payer_key in config["NATIVE_INVOICE_TEST_FIDAVISTA_KEYS"].values():
        raise _config_error("requires distinct payer and FiDAViSta keys")


@sensitive_variables()
def load_test_config(settings: Any) -> W2TestConfig:
    _validate_profile(settings)
    config: W2TestConfig = _parse_config(_read_config(settings.W2_TEST_CONFIG_FILE))
    _validate_payer_key(config, settings.W2_PAYER_KEY, required=False)
    return config


@sensitive_variables()
def validate_dev_config(settings: Any) -> None:
    if not settings.W2_TEST_CONFIG_FILE:
        raise _config_error("file is required for persistent dev")
    if settings.NATIVE_INVOICE_SERIES != "TEST-DEV":
        raise _config_error("requires the TEST-DEV series for persistent dev")
    if any(getattr(settings, gate) is not True for gate in TEST_GATES):
        raise _config_error("requires all six TEST feature gates for persistent dev")
    if settings.NATIVE_INVOICE_TEST_REGISTER_QUARANTINE != []:
        raise _config_error("requires an empty register quarantine")
    config = load_test_config(settings)
    if any(getattr(settings, key) != value for key, value in config.items()):
        raise _config_error("differs from process settings")
    _validate_payer_key(config, settings.W2_PAYER_KEY, required=True)
    sources = config["NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES"]
    accounts = config["NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS"]
    if not sources.keys() - accounts.keys():
        raise _config_error("requires a manual source distinct from statement sources")


@sensitive_variables()
def reconciliation_thresholds() -> tuple[Decimal, Decimal, int]:
    amount = os.getenv("W2_EXCESS_MIN", "10")
    ratio = os.getenv("W2_EXCESS_RATIO", "0.25")
    days = os.getenv("W2_REVIEW_DAYS", "14")
    if not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,2})?", amount) or Decimal(amount) <= 0:
        raise ImproperlyConfigured("W2_EXCESS_MIN requires a positive amount in cents precision")
    if (
        not re.fullmatch(r"[0-9](?:\.[0-9]{1,10})?", ratio)
        or not 0 < Decimal(ratio) <= 1
    ):
        raise ImproperlyConfigured("W2_EXCESS_RATIO requires a positive ratio up to one")
    if not re.fullmatch(r"[0-9]{1,5}", days) or not 1 <= int(days) <= 36500:
        raise ImproperlyConfigured("W2_REVIEW_DAYS requires 1 to 36500 whole days")
    return Decimal(amount), Decimal(ratio), int(days)
