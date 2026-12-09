"""Validated local return targets for the analytics consent controls.

Making a consent choice is a POST that redirects the visitor back to the page
they came from. That page travels in a ``next`` value, so it is untrusted at
every boundary and is validated in one place:

- the controls render a validated local target, never a raw request string;
- the policy link carries the current page, so a choice made on the policy
  page also returns to where the visitor started;
- the policy page resolves its own ``next`` query parameter, falling back to a
  known parent entry page when the visit was direct or the value is unusable;
- the POST endpoint re-validates the submitted value before redirecting, so it
  can never become an open redirect.

External hosts, scheme-relative URLs, backslash and percent-encoded escapes,
control characters, credential-bearing paths (single-use magic-link URLs), and
self-referential or nested policy targets are all rejected in favour of the
deterministic fallback. Nothing here reads or writes consent state; the choice
itself is still owned by the POST endpoint and its signed cookie.
"""

from __future__ import annotations

from typing import cast
from urllib.parse import parse_qs, quote, urlencode, unquote, urlsplit

from django.http import HttpRequest
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

POLICY_URL_NAME = "analytics:privacy-policy"
CONSENT_URL_NAME = "analytics:set-consent"
FALLBACK_URL_NAME = "registrations:start-registration"

#: Paths that embed a credential in the URL and must never be echoed into a
#: link or accepted as a return target (single-use magic-link tokens).
SENSITIVE_PATH_PREFIXES: tuple[str, ...] = ("/accounts/verify/",)

#: Upper bound on an accepted target so a crafted query string cannot grow the
#: rendered link or the redirect without limit.
MAX_TARGET_LENGTH = 2000

#: Percent-decoding passes applied before the path guards run. A value that is
#: still changing at the cap is unclassifiable (a further pass could still
#: reveal a guarded path), so `_decode_to_fixed_point` rejects it rather than
#: guessing.
MAX_DECODE_PASSES = 4

_CONTROL_CHARACTERS = frozenset(chr(code) for code in range(0x20)) | {"\x7f"}


def policy_path() -> str:
    """Return the local path of the parent cookie policy page."""
    return cast(str, reverse(POLICY_URL_NAME))


def consent_path() -> str:
    """Return the local path of the consent mutation endpoint."""
    return cast(str, reverse(CONSENT_URL_NAME))


def fallback_target() -> str:
    """Return the deterministic entry page used when a target is unusable."""
    return cast(str, reverse(FALLBACK_URL_NAME))


def _decode_to_fixed_point(value: str) -> str | None:
    """Decode percent escapes until the value stops changing.

    Multi-encoded values (``%252f`` → ``%2f`` → ``/``) must resolve to the same
    characters a guard would eventually see. The single decode budget is shared
    by every guard, so no check can lag behind another one. ``None`` means the
    value was still changing at the cap: it cannot be classified, so callers
    must treat it as unsafe.
    """
    current = value
    for _ in range(MAX_DECODE_PASSES):
        decoded = unquote(current)
        if decoded == current:
            return current
        current = decoded
    if unquote(current) != current:
        return None
    return current


def _normalized_path(raw_path: str) -> str:
    """Return the canonical path form used for guard comparisons.

    Slashless, trailing-slash, duplicate-slash and dot-segment variants all
    collapse to one value, so ``/sikdatnu-izvele`` and ``/sikdatnu-izvele/./``
    compare equal to the routed path. Legitimate targets keep their path; only
    the comparison form is normalized.
    """
    segments: list[str] = []
    for segment in raw_path.replace("\\", "/").split("/"):
        if segment in {"", "."}:
            continue
        if segment == "..":
            if segments:
                segments.pop()
            continue
        segments.append(segment)
    return "/" + "/".join(segments)


def _resolved_target(target: str) -> tuple[str, dict[str, list[str]]] | None:
    """Return the normalized path and query a target actually resolves to.

    The URL boundaries are split *before* any decoding: decoding first would let
    an encoded ``%23`` turn the rest of a query into a fragment, hiding a nested
    ``next`` from the guards. Path and query are then decoded independently.
    ``None`` means the target cannot be classified and must be rejected.
    """
    try:
        parts = urlsplit(target)
    except ValueError:
        return None
    path = _decode_to_fixed_point(parts.path)
    query = _decode_to_fixed_point(parts.query)
    if path is None or query is None:
        return None
    return _normalized_path(path), parse_qs(query)


def _is_guarded_path(path: str, query: dict[str, list[str]]) -> bool:
    """True when a resolved path must never be a return target."""
    # An encoded "?" or "#" inside the path means the boundaries were forged;
    # no real local page carries those characters literally in its path.
    if "?" in path or "#" in path:
        return True
    # The POST-only endpoint: a GET there is a 405 dead end.
    if path == _normalized_path(consent_path()):
        return True
    # A policy target that already carries its own return target would nest one
    # inside another on every revisit.
    if path == _normalized_path(policy_path()) and "next" in query:
        return True
    # Magic-link style paths embed a credential; never echo them.
    for prefix in SENSITIVE_PATH_PREFIXES:
        guarded = _normalized_path(prefix)
        if path == guarded or path.startswith(guarded + "/"):
            return True
    return False


def _allowed_hosts(request: HttpRequest | None) -> set[str]:
    if request is None:
        return set()
    try:
        return {request.get_host()}
    except Exception:  # defensive: a bad Host header must not break rendering
        return set()


def is_safe_local_target(raw: object, request: HttpRequest | None = None) -> bool:
    """True when ``raw`` may be used as a same-site return target."""
    if not isinstance(raw, str):
        return False
    candidate = raw.strip()
    if not candidate or len(candidate) > MAX_TARGET_LENGTH:
        return False
    if not candidate.startswith("/") or candidate.startswith("//"):
        return False
    # Browsers treat "\" as "/", so a backslash escape can turn a path into a
    # scheme-relative URL. Check the raw value and its fully decoded form; a
    # value that never stabilises is rejected outright.
    decoded = _decode_to_fixed_point(candidate)
    if decoded is None:
        return False
    for value in (candidate, decoded):
        if "\\" in value or value.strip().startswith("//"):
            return False
        if any(character in _CONTROL_CHARACTERS for character in value):
            return False
    if not url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts=_allowed_hosts(request),
        require_https=request.is_secure() if request is not None else False,
    ):
        return False
    resolved = _resolved_target(candidate)
    if resolved is None:
        return False
    if _is_guarded_path(*resolved):
        return False
    return True


def local_target_or_fallback(raw: object, request: HttpRequest | None = None) -> str:
    """Return the validated target, or the fallback entry page."""
    if isinstance(raw, str) and is_safe_local_target(raw, request):
        return raw.strip()
    return fallback_target()


def consent_return_target(request: HttpRequest | None) -> str:
    """Return the page a consent choice should return the visitor to.

    On the policy page the origin arrives as the ``next`` query parameter, so
    a direct visit (no parameter) cannot bounce back to the policy page. Any
    other page is its own origin.
    """
    if request is None:
        return fallback_target()
    if request.path == policy_path():
        candidate = str(request.GET.get("next", "")).strip()
        resolved = _resolved_target(candidate)
        # Any encoding or slash variant of the policy page itself is a loop;
        # an unclassifiable target is never used.
        if resolved is None or resolved[0] == _normalized_path(policy_path()):
            return fallback_target()
        return local_target_or_fallback(candidate, request)
    return local_target_or_fallback(request.get_full_path(), request)


def policy_url_with_return_target(request: HttpRequest | None) -> str:
    """Return the policy link, carrying the current page when there is one.

    The bare policy URL is used when there is no usable origin, so revisiting
    the policy page never wraps one ``next`` inside another.
    """
    base = policy_path()
    if request is None:
        return base
    target = consent_return_target(request)
    resolved = _resolved_target(target)
    if not target or resolved is None or resolved[0] == _normalized_path(base):
        return base
    return f"{base}?{urlencode({'next': target}, quote_via=quote)}"
