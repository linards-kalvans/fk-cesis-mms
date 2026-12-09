"""Consent controls return the parent to the page they came from (2026-12-09).

The reported bug: opening the cookie policy from the banner ("Uzzināt vairāk")
or the footer left the parent on the policy page after choosing, because the
shared controls always posted the policy page back as their own return target.

Pinned contract:

- both the banner and the footer policy links carry the current page, including
  its query string, as a validated local return target;
- choosing either option after following those links returns the parent to the
  original page, not to the policy page;
- a direct policy visit uses one deterministic fallback page;
- revisiting the policy page never nests one policy target inside another;
- external hosts, scheme-relative URLs, backslash and percent-encoded escapes,
  control characters, credential-bearing magic-link paths, and self-referential
  or nested policy targets are rejected at both the link and redirect boundary;
- the choice is still POST-only, CSRF-protected, JavaScript-free, and stored in
  the same signed cookie with the same flags.
"""

from __future__ import annotations

import html
import re
from urllib.parse import parse_qs, quote, urlsplit

import pytest
from django.template import Context, Template
from django.test import Client, RequestFactory, override_settings
from django.urls import reverse

from apps.analytics.consent import (
    CONSENT_COOKIE_NAME,
    CONSENT_DENIED,
    CONSENT_GRANTED,
)
from apps.analytics.targets import (
    consent_return_target,
    is_safe_local_target,
    policy_path,
    policy_url_with_return_target,
)


@pytest.mark.django_db
@pytest.mark.parametrize("target", ["//[", "//[abc]"])
def test_policy_malformed_url_falls_back(client, target):
    response = client.get(reverse("analytics:privacy-policy"), {"next": target})
    assert response.status_code == 200
    assert b'name="next" value="/register/"' in response.content

PROMPT_SETTINGS = dict(
    ANALYTICS_BROWSER_ENABLED=True,
    ANALYTICS_SERVER_ENABLED=True,
    ANALYTICS_PROVIDER="plausible",
    ANALYTICS_DOMAIN="mms.fkcesis.lv",
    ANALYTICS_API_URL="https://plausible.io",
)

FALLBACK = reverse("registrations:start-registration")
CONSENT_URL = reverse("analytics:set-consent")

BANNER_LINK = re.compile(r'<a href="([^"]*)">Uzzināt vairāk</a>')
FOOTER_LINK = re.compile(r'<a href="([^"]*)">Sīkdatnes un privātums</a>')
HIDDEN_NEXT = re.compile(r'<input type="hidden" name="next" value="([^"]*)">')


def _href(response, pattern: re.Pattern[str]) -> str:
    match = pattern.search(response.content.decode("utf-8"))
    assert match is not None, "expected link not rendered"
    return html.unescape(match.group(1))


def _next_params(href: str) -> list[str]:
    return parse_qs(urlsplit(href).query).get("next", [])


def _single_next(href: str) -> str:
    values = _next_params(href)
    assert len(values) == 1, f"expected one next target in {href!r}"
    return values[0]


def _hidden_targets(response) -> list[str]:
    return [html.unescape(value) for value in HIDDEN_NEXT.findall(
        response.content.decode("utf-8")
    )]


# ---------------------------------------------------------------------------
# Origin is carried from the banner and the footer
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
def test_banner_policy_link_carries_the_current_page(verified_client):
    portal_url = reverse("registrations:parent-portal")

    response = verified_client.get(portal_url)

    assert response.status_code == 200
    assert b'class="fk-consent-banner"' in response.content
    href = _href(response, BANNER_LINK)
    assert urlsplit(href).path == policy_path()
    assert _single_next(href) == portal_url


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
def test_footer_policy_link_carries_the_current_page(consenting_client):
    register_url = reverse("registrations:start-registration")

    response = consenting_client.get(register_url)

    assert response.status_code == 200
    href = _href(response, FOOTER_LINK)
    assert urlsplit(href).path == policy_path()
    assert _single_next(href) == register_url


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
def test_banner_link_preserves_the_query_string(client):
    response = client.get(FALLBACK + "?ref=coach-a&x=1")

    assert response.status_code == 200
    assert _single_next(_href(response, BANNER_LINK)) == FALLBACK + "?ref=coach-a&x=1"


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
def test_footer_link_uses_the_current_page_without_analytics_configured(
    overriding_analytics_off_client,
):
    response = overriding_analytics_off_client.get(FALLBACK + "?ref=coach-a")

    assert response.status_code == 200
    assert _single_next(_href(response, FOOTER_LINK)) == FALLBACK + "?ref=coach-a"


@pytest.fixture
def overriding_analytics_off_client(client):
    with override_settings(
        ANALYTICS_PROVIDER="stub",
        ANALYTICS_BROWSER_ENABLED=False,
        ANALYTICS_SERVER_ENABLED=False,
    ):
        yield client


# ---------------------------------------------------------------------------
# Both choices return to the originating page
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
@pytest.mark.parametrize("choice", [CONSENT_GRANTED, CONSENT_DENIED])
def test_choice_from_the_banner_policy_link_returns_to_the_origin(
    verified_client, choice
):
    portal_url = reverse("registrations:parent-portal")
    href = _href(verified_client.get(portal_url), BANNER_LINK)

    policy_page = verified_client.get(href)
    assert policy_page.status_code == 200
    targets = _hidden_targets(policy_page)
    assert targets == [portal_url, portal_url]

    response = verified_client.post(CONSENT_URL, {"choice": choice, "next": targets[0]})

    assert response.status_code == 302
    assert response["Location"] == portal_url
    assert CONSENT_COOKIE_NAME in response.cookies
    returned = verified_client.get(response["Location"])
    assert b'class="fk-consent-banner"' not in returned.content
    expected_status = (
        "Analītika pieņemta" if choice == CONSENT_GRANTED else "Analītika noraidīta"
    )
    assert expected_status in returned.content.decode("utf-8")


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
@pytest.mark.parametrize("choice", [CONSENT_GRANTED, CONSENT_DENIED])
def test_choice_from_the_footer_policy_link_returns_to_the_origin(
    consenting_verified_client, choice
):
    portal_url = reverse("registrations:parent-portal")
    href = _href(consenting_verified_client.get(portal_url), FOOTER_LINK)

    policy_page = consenting_verified_client.get(href)
    targets = _hidden_targets(policy_page)
    assert targets == [portal_url, portal_url]

    response = consenting_verified_client.post(
        CONSENT_URL, {"choice": choice, "next": targets[0]}
    )

    assert response.status_code == 302
    assert response["Location"] == portal_url
    returned = consenting_verified_client.get(portal_url)
    expected_status = (
        "Analītika pieņemta" if choice == CONSENT_GRANTED else "Analītika noraidīta"
    )
    assert expected_status in returned.content.decode("utf-8")


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
def test_query_string_origin_is_preserved_through_the_policy_page(client):
    origin = FALLBACK + "?ref=coach-a&x=1"
    href = _href(client.get(origin), BANNER_LINK)
    targets = _hidden_targets(client.get(href))
    assert targets == [origin, origin]

    response = client.post(CONSENT_URL, {"choice": CONSENT_DENIED, "next": targets[1]})

    assert response.status_code == 302
    location = urlsplit(response["Location"])
    assert location.path == FALLBACK
    assert parse_qs(location.query) == {"ref": ["coach-a"], "x": ["1"]}


# ---------------------------------------------------------------------------
# Direct visits and revisits stay deterministic
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
def test_direct_policy_visit_uses_the_deterministic_fallback(client):
    policy_page = client.get(policy_path())

    assert policy_page.status_code == 200
    targets = _hidden_targets(policy_page)
    assert targets == [FALLBACK, FALLBACK]

    response = client.post(CONSENT_URL, {"choice": CONSENT_GRANTED, "next": targets[0]})

    assert response.status_code == 302
    assert response["Location"] == FALLBACK


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
def test_policy_revisit_does_not_nest_the_return_target(verified_client):
    portal_url = reverse("registrations:parent-portal")
    first_href = _href(verified_client.get(portal_url), BANNER_LINK)

    first_visit = verified_client.get(first_href)
    assert _hidden_targets(first_visit) == [portal_url, portal_url]

    # The footer link on the policy page keeps the same origin instead of
    # wrapping the policy page (and its own next) inside a fresh next.
    again_href = _href(first_visit, FOOTER_LINK)
    assert _single_next(again_href) == portal_url
    assert policy_path() not in _single_next(again_href)
    assert _hidden_targets(verified_client.get(again_href)) == [portal_url, portal_url]


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
def test_policy_page_self_target_falls_back(client):
    response = client.get(f"{policy_path()}?next={policy_path()}")

    assert response.status_code == 200
    assert _hidden_targets(response) == [FALLBACK, FALLBACK]
    assert _single_next(_href(response, FOOTER_LINK)) == FALLBACK


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
@pytest.mark.parametrize(
    "self_target",
    [
        policy_path().rstrip("/"),
        "/%73ikdatnu-politika/",
        "/%2573ikdatnu-politika/",
        "/%25252573ikdatnu-politika/",
        "/sikdatnu-politika?a=%23&next=/portal/",
    ],
)
def test_encoded_or_slashless_policy_self_target_falls_back(client, self_target):
    response = client.get(f"{policy_path()}?next={quote(self_target, safe='')}")

    assert response.status_code == 200
    assert _hidden_targets(response) == [FALLBACK, FALLBACK]


@pytest.mark.django_db
def test_missing_next_falls_back(client):
    response = client.post(CONSENT_URL, {"choice": CONSENT_DENIED})

    assert response.status_code == 302
    assert response["Location"] == FALLBACK


@pytest.mark.django_db
def test_nested_policy_target_is_rejected_at_the_redirect_boundary(client):
    nested = f"{policy_path()}?next=/portal/"

    response = client.post(CONSENT_URL, {"choice": CONSENT_DENIED, "next": nested})

    assert response.status_code == 302
    assert response["Location"] == FALLBACK


@pytest.mark.django_db
@pytest.mark.parametrize(
    "next_target",
    [
        "/sikdatnu-%69zvele/",
        "/%73ikdatnu-izvele/",
        "/sikdatnu-izvele",
        "/accounts/%76erify/secret-token/",
        "/accounts/verify%2Fsecret-token/",
        "/sikdatnu-%70olitika/?next=/portal/",
        "/%25252573ikdatnu-izvele/",
        "/sikdatnu-politika?a=%23&next=/portal/",
    ],
)
def test_encoded_guarded_targets_fall_back_at_the_redirect_boundary(
    client, next_target
):
    response = client.post(
        CONSENT_URL, {"choice": CONSENT_DENIED, "next": next_target}
    )

    assert response.status_code == 302
    assert response["Location"] == FALLBACK


@pytest.mark.django_db
def test_slashless_consent_endpoint_target_falls_back(client):
    response = client.post(
        CONSENT_URL, {"choice": CONSENT_DENIED, "next": CONSENT_URL.rstrip("/")}
    )

    assert response["Location"] == FALLBACK


# ---------------------------------------------------------------------------
# Malicious and credential-bearing targets
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "next_target",
    [
        "https://evil.example/steal",
        "//evil.example/steal",
        "///evil.example/steal",
        "http:/evil.example",
        "/\\evil.example/steal",
        "/portal/\\evil.example",
        "/%5cevil.example/steal",
        "/%2f%2fevil.example/steal",
        "/%5C%5Cevil.example",
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "foo",
        "?x",
        "",
        "/portal/\r\nSet-Cookie: fk_analytics_consent=x",
        "/portal/" + "a" * 3000,
    ],
)
def test_unsafe_next_values_fall_back(client, next_target):
    response = client.post(
        CONSENT_URL, {"choice": CONSENT_DENIED, "next": next_target}
    )

    assert response.status_code == 302
    assert response["Location"] == FALLBACK
    # The choice itself is still recorded; only the target is discarded.
    assert CONSENT_COOKIE_NAME in response.cookies


@pytest.mark.django_db
def test_magic_link_path_is_not_a_return_target(client):
    token_url = "/accounts/verify/secret-token-123/"

    response = client.post(CONSENT_URL, {"choice": CONSENT_DENIED, "next": token_url})

    assert response.status_code == 302
    assert response["Location"] == FALLBACK
    assert "secret-token-123" not in response["Location"]


def test_magic_link_page_gets_no_policy_return_target():
    request = RequestFactory().get("/accounts/verify/secret-token-123/")

    assert consent_return_target(request) == FALLBACK
    assert _single_next(policy_url_with_return_target(request)) == FALLBACK


@pytest.mark.parametrize(
    "target",
    ["/portal/", "/register/?ref=coach-a", "/applications/12/?tab=2"],
)
def test_local_targets_are_accepted(target):
    assert is_safe_local_target(target) is True


@pytest.mark.parametrize(
    "target",
    [
        "/portal/",
        "/register/?ref=coach-a",
        "/applications/12/?tab=2&step=3",
        "/register/?ref=a_b-c",
        "/portal/?tab=%252F",
    ],
)
def test_legitimate_encoded_targets_survive_guard_normalisation(target):
    assert is_safe_local_target(target) is True


@pytest.mark.parametrize(
    "target",
    [
        None,
        5,
        "",
        "portal",
        "//evil.example",
        "/\\evil.example",
        "/%5cevil.example",
        "/%2f%2fevil.example",
        "/%252f%252fevil.example",
        "/%255cevil.example",
        "https://evil.example",
        CONSENT_URL,
        f"{policy_path()}?next=/portal/",
        "/accounts/verify/token/",
    ],
)
def test_unsafe_targets_are_rejected(target):
    assert is_safe_local_target(target) is False


@pytest.mark.parametrize(
    "target",
    [
        # Consent endpoint: slashless, dot-segment, single- and multi-encoded.
        "/sikdatnu-izvele",
        "/sikdatnu-izvele/./",
        "/%73ikdatnu-izvele/",
        "/%2573ikdatnu-izvele/",
        "/sikdatnu-%69zvele/",
        # Magic-link token paths: encoded and slashless variants.
        "/accounts/%76erify/secret-token/",
        "/accounts/verify%2Fsecret-token/",
        "/accounts/verify",
        # Policy loop: slashless and encoded policy path carrying its own next.
        "/sikdatnu-politika?next=/portal/",
        "/sikdatnu-%70olitika/?next=/portal/",
        "/sikdatnu%252Dpolitika/?next=/portal/",
    ],
)
def test_guarded_paths_cannot_be_bypassed_by_encoding_or_missing_slash(target):
    assert is_safe_local_target(target) is False


@pytest.mark.parametrize(
    "target",
    [
        # Four and five encoding passes: deeper than any legitimate page URL,
        # and still resolvable by a server that decodes escapes.
        "/%25252573ikdatnu-izvele/",
        "/%2525252573ikdatnu-izvele/",
        "/%252525252573ikdatnu-izvele/",
        "/%25252561ccounts/verify/secret-token/",
        "/accounts/%25252576erify/secret-token/",
        "/%25252573ikdatnu-%25252570olitika/?next=/portal/",
    ],
)
def test_deeply_encoded_guarded_paths_are_rejected(target):
    assert is_safe_local_target(target) is False


@pytest.mark.parametrize(
    "target",
    [
        # An encoded "#" must not push a following query parameter into the
        # fragment; the URL boundaries are split before decoding.
        "/sikdatnu-politika?a=%23&next=/portal/",
        "/sikdatnu-politika?%23&next=/portal/",
        "/sikdatnu-politika?next=%23/portal/&next=/portal/",
        "/sikdatnu-%70olitika?a=%23&next=/portal/",
        # An encoded "?" in the path would move a whole query into the path.
        "/sikdatnu-politika%3Fnext%3D/portal/",
        "/%73ikdatnu-politika%253Fnext%253D/portal/",
    ],
)
def test_encoded_url_boundaries_cannot_hide_a_nested_target(target):
    assert is_safe_local_target(target) is False


# ---------------------------------------------------------------------------
# Mutation protection and consent outcomes are unchanged
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
def test_choice_from_the_policy_page_still_requires_csrf(settings):
    settings.SESSION_COOKIE_SECURE = False
    enforcing = Client(enforce_csrf_checks=True)
    targets = _hidden_targets(enforcing.get(policy_path()))
    assert targets

    response = enforcing.post(
        CONSENT_URL, {"choice": CONSENT_GRANTED, "next": targets[0]}
    )

    assert response.status_code == 403
    assert CONSENT_COOKIE_NAME not in response.cookies


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
def test_choice_from_the_policy_page_keeps_cookie_flags(client):
    targets = _hidden_targets(client.get(policy_path()))

    response = client.post(CONSENT_URL, {"choice": CONSENT_DENIED, "next": targets[0]})

    morsel = response.cookies[CONSENT_COOKIE_NAME]
    assert morsel["httponly"] is True
    assert morsel["path"] == "/"
    assert morsel["samesite"] in {"Lax", "None"}


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
def test_withdrawal_from_the_policy_page_returns_to_the_origin(consenting_verified_client):
    portal_url = reverse("registrations:parent-portal")
    href = _href(consenting_verified_client.get(portal_url), FOOTER_LINK)
    targets = _hidden_targets(consenting_verified_client.get(href))

    response = consenting_verified_client.post(
        CONSENT_URL, {"choice": CONSENT_DENIED, "next": targets[0]}
    )

    assert response["Location"] == portal_url
    returned = consenting_verified_client.get(portal_url)
    assert "Analītika noraidīta" in returned.content.decode("utf-8")
    assert b"analytics_events.js" not in returned.content


@pytest.mark.django_db
def test_get_on_the_consent_endpoint_is_still_rejected(client):
    response = client.get(CONSENT_URL + "?choice=granted&next=/portal/")

    assert response.status_code == 405
    assert CONSENT_COOKIE_NAME not in response.cookies


# ---------------------------------------------------------------------------
# HTTPS keeps the same behaviour
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_local_target_is_honoured_over_https():
    response = Client().post(
        CONSENT_URL, {"choice": CONSENT_DENIED, "next": "/portal/"}, secure=True
    )

    assert response.status_code == 302
    assert response["Location"] == "/portal/"


@pytest.mark.django_db
def test_policy_flow_returns_to_the_origin_over_https():
    secure_client = Client()
    href = _href(
        secure_client.get(reverse("registrations:start-registration"), secure=True),
        FOOTER_LINK,
    )
    targets = _hidden_targets(secure_client.get(href, secure=True))
    assert targets == [FALLBACK, FALLBACK]

    response = secure_client.post(
        CONSENT_URL, {"choice": CONSENT_GRANTED, "next": targets[0]}, secure=True
    )

    assert response.status_code == 302
    assert response["Location"] == FALLBACK


@pytest.mark.django_db
@pytest.mark.parametrize(
    "next_target",
    ["https://evil.example/steal", "//evil.example/steal", "javascript:alert(1)"],
)
def test_unsafe_targets_still_fall_back_over_https(next_target):
    response = Client().post(
        CONSENT_URL, {"choice": CONSENT_DENIED, "next": next_target}, secure=True
    )

    assert response.status_code == 302
    assert response["Location"] == FALLBACK


# ---------------------------------------------------------------------------
# The policy page is never tracked by the browser channel
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
def test_granted_policy_page_renders_no_provider_script(consenting_verified_client):
    """The policy URL carries the origin, so it must not reach a provider."""
    origin = reverse("registrations:parent-portal")
    response = consenting_verified_client.get(
        f"{policy_path()}?next={origin}&ref=coach-a"
    )

    assert response.status_code == 200
    assert b"analytics_events.js" not in response.content
    assert b"data-analytics-browser" not in response.content
    assert b"plausible.io" not in response.content
    assert b"fkAnalyticsBaseProps" not in response.content
    # The choice and withdrawal controls keep working without any script.
    assert _hidden_targets(response) == [origin, origin]
    assert b'<form method="post" action="/sikdatnu-izvele/"' in response.content


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
def test_granted_policy_page_suppresses_the_referral_bootstrap(consenting_client):
    session = consenting_client.session
    session["registration_referral_code"] = "coach-a"
    session.save()

    response = consenting_client.get(policy_path())

    assert response.status_code == 200
    assert b"fkAnalyticsBaseProps" not in response.content
    assert b"coach-a" not in response.content


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
def test_granted_origin_page_still_renders_the_script(consenting_verified_client):
    response = consenting_verified_client.get(reverse("registrations:parent-portal"))

    assert b"analytics_events.js" in response.content
    assert b'data-analytics-browser' in response.content


@pytest.mark.django_db
@override_settings(**PROMPT_SETTINGS)
def test_withdrawal_from_the_untracked_policy_page_still_stores_the_choice(
    consenting_verified_client,
):
    portal_url = reverse("registrations:parent-portal")
    href = _href(consenting_verified_client.get(portal_url), FOOTER_LINK)
    targets = _hidden_targets(consenting_verified_client.get(href))

    response = consenting_verified_client.post(
        CONSENT_URL, {"choice": CONSENT_DENIED, "next": targets[0]}
    )

    assert response.status_code == 302
    assert response["Location"] == portal_url
    returned = consenting_verified_client.get(portal_url)
    assert "Analītika noraidīta" in returned.content.decode("utf-8")
    assert b"analytics_events.js" not in returned.content


# ---------------------------------------------------------------------------
# Escaping at the template boundary
# ---------------------------------------------------------------------------


def test_hidden_return_target_is_html_escaped():
    template = Template(
        '{% include "parent_ui/includes/analytics_consent_choices.html" %}'
    )

    rendered = template.render(
        Context({"analytics_consent_next": '/portal/"><script>alert(1)</script>'})
    )

    assert "<script>" not in rendered
    assert "&lt;script&gt;" in rendered
    assert rendered.count('name="next" value="/portal/&quot;&gt;') == 2


def test_policy_link_is_html_escaped():
    template = Template(
        '{% include "parent_ui/includes/analytics_consent_footer.html" %}'
    )

    rendered = template.render(
        Context({"analytics_consent_policy_url": '/p?next="><script>alert(1)</script>'})
    )

    assert "<script>" not in rendered
    assert "&lt;script&gt;" in rendered
