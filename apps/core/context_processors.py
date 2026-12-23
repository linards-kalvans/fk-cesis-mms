"""Template context for billing features and deployed build metadata."""

import re
from functools import lru_cache
from pathlib import Path

from django.conf import settings
from django.http import HttpRequest

BUILD_REVISION_FILE = Path(__file__).resolve().parents[2] / ".build-revision"


def local_billing(request: HttpRequest) -> dict[str, bool]:
    return {"local_billing_enabled": settings.LOCAL_BILLING_ENABLED}


@lru_cache(maxsize=1)
def _read_build_revision(path: Path) -> str:
    """Read the immutable image metadata once per worker."""
    try:
        with path.open("rb") as revision_file:
            data = revision_file.read(42)
    except OSError:
        return ""
    if re.fullmatch(rb"[0-9a-f]{40}\n?", data) is None:
        return ""
    return data.rstrip(b"\n").decode("ascii")


def build_revision(request: HttpRequest) -> dict[str, str]:
    if not request.resolver_match or request.resolver_match.namespace != "admin_hub":
        return {}
    user = getattr(request, "user", None)
    if user and user.is_authenticated and user.is_active and user.is_staff:
        return {"build_revision": _read_build_revision(BUILD_REVISION_FILE)}
    return {}
