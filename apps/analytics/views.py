"""Parent analytics consent + policy views.

Two routes:

- ``POST /sikdatnu-izvele/`` — the only writer of the consent cookie. It is
  POST-only (GET is a 405) and CSRF-protected by Django's middleware, and it
  redirects back to a validated local ``next`` page so the choice is visible
  immediately without a JavaScript round trip.
- ``GET /sikdatnu-politika/`` — the parent-facing explanation of necessary
  cookies and optional analytics, plus the same accept / necessary-only
  controls, so the choice can be changed or withdrawn from any parent page.
"""

from __future__ import annotations

from typing import cast

from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from apps.analytics.consent import (
    CONSENT_CHOICES,
    consent_dependent_page,
    read_consent_choice,
    set_consent_cookie,
)


def _safe_redirect_target(request: HttpRequest) -> str:
    """Return a validated local ``next`` target, else the registration entry.

    Only same-host http/https targets pass; everything else (external hosts,
    scheme-relative URLs, junk) falls back to a known parent page so the
    endpoint can never be used as an open redirect.
    """
    target = str(request.POST.get("next") or "").strip()
    if target.startswith("/") and url_has_allowed_host_and_scheme(
        target,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return target
    return cast(str, reverse("registrations:start-registration"))


@require_POST
def set_consent(request: HttpRequest) -> HttpResponse:
    choice = request.POST.get("choice", "")
    if choice not in CONSENT_CHOICES:
        # An unknown choice is not a withdrawal; leave existing state alone.
        return HttpResponseBadRequest("Nederīga sīkdatņu izvēle.")
    response = redirect(_safe_redirect_target(request))
    set_consent_cookie(response, choice)
    return response


@consent_dependent_page
def privacy_policy(request: HttpRequest) -> HttpResponse:
    return render(
        request,
        "analytics/privacy_policy.html",
        {"analytics_consent_choice": read_consent_choice(request)},
    )
