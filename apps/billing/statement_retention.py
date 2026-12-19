"""Transactional private storage for bounded TEST bank statements."""

import base64
import calendar
import hashlib
from datetime import datetime

from cryptography.fernet import Fernet
from django.conf import settings

from .models import NativeStatementImport, NativeStatementOriginal


def expiry(confirmed: datetime) -> datetime:
    """Six calendar months in UTC, clamping to the last valid day."""
    year, month = divmod(confirmed.month - 1 + 6, 12)
    year += confirmed.year
    month += 1
    return confirmed.replace(
        year=year,
        month=month,
        day=min(confirmed.day, calendar.monthrange(year, month)[1]),
    )


def _cipher() -> Fernet:
    key = hashlib.sha256(
        ("billing.statement.original.v1:" + settings.SECRET_KEY).encode()
    ).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def retain(statement: NativeStatementImport, data: bytes) -> NativeStatementOriginal:
    original: NativeStatementOriginal = NativeStatementOriginal.objects.create(
        statement=statement,
        ciphertext=_cipher().encrypt(data),
        expires_at=expiry(statement.created_at),
    )
    return original


def decrypt(original: NativeStatementOriginal) -> bytes:
    data = _cipher().decrypt(bytes(original.ciphertext))
    if hashlib.sha256(data).hexdigest() != original.statement.original_digest:
        raise ValueError("Invalid statement")
    return data
