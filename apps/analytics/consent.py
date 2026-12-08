"""Analytics consent (opt-in) helpers.

Parent analytics is opt-in and deny-by-default. The visitor's choice is stored
in a signed cookie so the server can verify it without trusting client-supplied
values:

- no cookie, malformed value, tampered value, wrong value type, or expiry all
  read as "undecided" and therefore deny
- only the exact value ``granted`` enables either analytics channel

The cookie is written only by the CSRF-protected POST endpoint in
``apps.analytics.views``. It is scoped to the whole site so the choice applies
to every parent page, and it is ``HttpOnly`` because nothing in the browser
needs to read it (the server decides whether to render the tracker at all).
"""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import ParamSpec, cast

from django.conf import settings
from django.core import signing
from django.http import HttpRequest, HttpResponse
from django.utils.cache import patch_cache_control, patch_vary_headers

CONSENT_COOKIE_NAME = "fk_analytics_consent"
CONSENT_GRANTED = "granted"
CONSENT_DENIED = "denied"
CONSENT_CHOICES: tuple[str, ...] = (CONSENT_GRANTED, CONSENT_DENIED)
# 180 days: long enough to avoid nagging, short enough that a stale choice is
# re-confirmed twice a year.
CONSENT_COOKIE_MAX_AGE = 60 * 60 * 24 * 180
_CONSENT_SALT = "apps.analytics.consent"

# Parent HTML embeds consent-dependent markup (banner/footer/tracker), so it
# must never be served from a shared cache and must vary on the cookie.
CONSENT_PAGE_CACHE_CONTROL = "private, no-cache, max-age=0"

_P = ParamSpec("_P")


def _has_cache_directive(value: str, directive: str) -> bool:
    """True when a ``Cache-Control`` value lists ``directive``."""
    return any(
        part.split("=", 1)[0].strip().lower() == directive
        for part in value.split(",")
        if part.strip()
    )


def _harden_consent_cache_headers(response: HttpResponse) -> None:
    """Vary on the consent cookie and forbid shared caching of this HTML.

    ``patch_vary_headers`` keeps existing ``Vary`` values. The cache policy is
    merged through ``patch_cache_control`` instead of appending to the header,
    so ``private`` replaces an upstream ``public`` and a positive ``max-age`` is
    clamped to ``0`` rather than left beside ``no-store``. An upstream
    ``no-store`` is stricter than the default revalidate policy and is
    preserved, never weakened.
    """
    patch_vary_headers(response, ("Cookie",))
    existing = response.get("Cache-Control", "")
    if not existing:
        response["Cache-Control"] = CONSENT_PAGE_CACHE_CONTROL
        return
    directives: dict[str, object] = {
        "private": True,
        "no_cache": True,
        "max_age": 0,
    }
    if _has_cache_directive(existing, "no-store"):
        directives["no_store"] = True
    patch_cache_control(response, **directives)


def consent_dependent_page(
    view: Callable[_P, HttpResponse],
) -> Callable[_P, HttpResponse]:
    """Mark an HTML parent view as varying with the consent cookie.

    Adds ``Vary: Cookie`` (preserving existing values such as
    ``Accept-Encoding``) and a private/revalidate policy to HTML responses.
    JSON/redirect responses from the same view are left untouched.
    """

    @wraps(view)
    def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> HttpResponse:
        response = view(*args, **kwargs)
        if response.get("Content-Type", "").startswith("text/html"):
            _harden_consent_cache_headers(response)
        return response

    return wrapper


def encode_consent_choice(choice: str) -> str:
    """Return the signed cookie value for a valid choice."""
    if choice not in CONSENT_CHOICES:
        raise ValueError("unsupported analytics consent choice")
    return cast(str, signing.dumps(choice, salt=_CONSENT_SALT))


def read_consent_choice(request: HttpRequest | None) -> str:
    """Return ``granted``, ``denied``, or ``""`` (undecided).

    Never raises: a bad signature, an expired cookie, a value signed for a
    different purpose, or a non-string payload all read as undecided.
    """
    if request is None:
        return ""
    raw = request.COOKIES.get(CONSENT_COOKIE_NAME, "")
    if not raw:
        return ""
    try:
        value = signing.loads(
            raw,
            salt=_CONSENT_SALT,
            max_age=CONSENT_COOKIE_MAX_AGE,
        )
    except signing.BadSignature:
        return ""
    except Exception:  # defensive: never let a cookie break a parent page
        return ""
    if not isinstance(value, str) or value not in CONSENT_CHOICES:
        return ""
    return value


def has_analytics_consent(request: HttpRequest | None) -> bool:
    """True only when this browser has explicitly accepted analytics."""
    return read_consent_choice(request) == CONSENT_GRANTED


def consent_is_decided(request: HttpRequest | None) -> bool:
    return bool(read_consent_choice(request))


def set_consent_cookie(response: HttpResponse, choice: str) -> None:
    """Persist a valid choice on the response.

    Cookie flags follow the project's session-cookie posture so local/LAN UAT
    over plain HTTP keeps working (see ``LocalInsecureCookieMiddleware``).
    """
    response.set_cookie(
        CONSENT_COOKIE_NAME,
        encode_consent_choice(choice),
        max_age=CONSENT_COOKIE_MAX_AGE,
        secure=bool(getattr(settings, "SESSION_COOKIE_SECURE", False)),
        httponly=True,
        samesite=getattr(settings, "SESSION_COOKIE_SAMESITE", "Lax") or "Lax",
        path="/",
    )
