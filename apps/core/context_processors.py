"""Template context shared across staff and parent billing pages."""

from django.conf import settings
from django.http import HttpRequest


def local_billing(request: HttpRequest) -> dict[str, bool]:
    return {"local_billing_enabled": settings.LOCAL_BILLING_ENABLED}
