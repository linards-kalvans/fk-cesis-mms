"""Parent analytics consent + policy views.

Two routes:

- ``POST /sikdatnu-izvele/`` — the only writer of the consent cookie. It is
  POST-only (GET is a 405) and CSRF-protected by Django's middleware, and it
  redirects back to a validated local ``next`` page so the choice is visible
  immediately without a JavaScript round trip.
- ``GET /sikdatnu-politika/`` — the parent-facing explanation of necessary
  cookies and optional analytics, plus the same accept / necessary-only
  controls, so the choice can be changed or withdrawn from any parent page.
  The page it was opened from arrives as ``next``; its own controls send that
  origin back so a choice made here still returns the visitor to their page.
"""

from __future__ import annotations

from django.http import HttpRequest, HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from apps.analytics.consent import (
    CONSENT_CHOICES,
    consent_dependent_page,
    read_consent_choice,
    set_consent_cookie,
)
from apps.analytics.targets import consent_return_target, local_target_or_fallback


def _safe_redirect_target(request: HttpRequest) -> str:
    """Return a validated local ``next`` target, else the registration entry.

    Only same-host http/https targets pass; external hosts, scheme-relative
    URLs, backslash or percent-encoded escapes, credential-bearing paths, and
    self-referential targets fall back to a known parent page, so the endpoint
    can never be used as an open redirect or a redirect loop.
    """
    return local_target_or_fallback(request.POST.get("next"), request)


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
        {
            "analytics_consent_choice": read_consent_choice(request),
            # The page the visitor opened the policy from, so the body controls
            # return there instead of bouncing back to the policy page.
            "analytics_consent_next": consent_return_target(request),
        },
    )
