"""Parent analytics consent — opt-in gate for browser and server channels.

Contract pinned here:

- analytics is denied by default (no cookie, malformed, tampered, expired,
  wrong-purpose, unknown value);
- acceptance enables browser rendering and server events, including the
  referral bootstrap and referral prop;
- rejection and withdrawal disable both channels without breaking the
  registration flow, the session, or CSRF;
- the mutation is POST-only, CSRF-protected, and cannot be used as an open
  redirect;
- the parent-facing policy page and the always-available change controls
  describe necessary cookies and optional analytics without inventing a
  provider or a retention period.
"""

from __future__ import annotations

from unittest.mock import Mock

import pytest
from django.core import signing
from django.test import Client, RequestFactory, override_settings
from django.urls import reverse

from apps.analytics import consent as consent_module
from apps.analytics import providers
from apps.analytics.consent import (
    CONSENT_COOKIE_MAX_AGE,
    CONSENT_COOKIE_NAME,
    CONSENT_DENIED,
    CONSENT_GRANTED,
    encode_consent_choice,
    has_analytics_consent,
    read_consent_choice,
)
from apps.analytics.services import (
    track_application_submitted,
    track_email_verified,
    track_event,
    track_registration_start,
)
from tests.analytics.conftest import grant_analytics_consent

PLAUSIBLE_SETTINGS = dict(
    ANALYTICS_BROWSER_ENABLED=True,
    ANALYTICS_SERVER_ENABLED=True,
    ANALYTICS_PROVIDER="plausible",
    ANALYTICS_DOMAIN="mms.fkcesis.lv",
    ANALYTICS_API_URL="https://plausible.io",
)

UMAMI_SETTINGS = dict(
    ANALYTICS_BROWSER_ENABLED=True,
    ANALYTICS_SERVER_ENABLED=True,
    ANALYTICS_PROVIDER="umami",
    ANALYTICS_SITE_ID="uuid-site",
    ANALYTICS_API_URL="https://umami.example.com",
)


def _request(choice: str | None = None, path: str = "/register/"):
    request = RequestFactory().get(path)
    if choice is not None:
        request.COOKIES[CONSENT_COOKIE_NAME] = encode_consent_choice(choice)
    return request


def _assert_no_analytics_script(response, provider_host: bytes = b"plausible.io"):
    assert b"analytics_events.js" not in response.content
    assert b"data-analytics-browser" not in response.content
    assert b"fkAnalyticsBaseProps" not in response.content
    assert provider_host not in response.content


# ---------------------------------------------------------------------------
# Deny by default
# ---------------------------------------------------------------------------


@override_settings(**PLAUSIBLE_SETTINGS)
def test_read_consent_defaults_to_undecided_without_cookie():
    assert read_consent_choice(_request()) == ""
    assert has_analytics_consent(_request()) is False


@override_settings(**PLAUSIBLE_SETTINGS)
def test_read_consent_defaults_to_deny_for_none_request():
    assert read_consent_choice(None) == ""
    assert has_analytics_consent(None) is False


@pytest.mark.django_db
def test_configured_parent_page_renders_no_script_before_a_choice(client):
    with override_settings(**PLAUSIBLE_SETTINGS):
        response = client.get(reverse("registrations:start-registration"))

    assert response.status_code == 200
    _assert_no_analytics_script(response)
    # The prompt is the only analytics-related surface until a choice exists,
    # and it works without JavaScript: a plain POST form plus CSRF token.
    assert b'class="fk-consent-banner"' in response.content
    assert b'<form method="post" action="/sikdatnu-izvele/"' in response.content
    assert b"csrfmiddlewaretoken" in response.content
    html = response.content.decode("utf-8")
    assert "Pieņemt analītiku" in html
    assert "Tikai nepieciešamās" in html


@pytest.mark.django_db
def test_configured_portal_renders_no_script_before_a_choice(verified_client):
    with override_settings(**UMAMI_SETTINGS):
        response = verified_client.get(reverse("registrations:parent-portal"))

    assert response.status_code == 200
    _assert_no_analytics_script(response, provider_host=b"umami.example.com")


@override_settings(**PLAUSIBLE_SETTINGS)
def test_track_event_refuses_without_a_request(monkeypatch):
    send = Mock()
    monkeypatch.setattr(providers, "send_event", send)

    track_event("registration_start", {"page_area": "registration"})

    send.assert_not_called()


@override_settings(**PLAUSIBLE_SETTINGS)
def test_server_events_refuse_without_consent(monkeypatch):
    send = Mock()
    monkeypatch.setattr(providers, "send_event", send)
    request = _request()

    track_registration_start(request, referral_code="coach-a")
    track_email_verified(request, referral_code="coach-a")
    track_application_submitted(
        request, referral_code="coach-a", application_status="submitted"
    )

    send.assert_not_called()


@override_settings(**PLAUSIBLE_SETTINGS)
def test_server_event_refuses_when_explicitly_denied(monkeypatch):
    send = Mock()
    monkeypatch.setattr(providers, "send_event", send)

    track_registration_start(_request(CONSENT_DENIED), referral_code="coach-a")

    send.assert_not_called()


@override_settings(
    ANALYTICS_BROWSER_ENABLED=True,
    ANALYTICS_SERVER_ENABLED=False,
    ANALYTICS_PROVIDER="plausible",
    ANALYTICS_DOMAIN="mms.fkcesis.lv",
    ANALYTICS_API_URL="https://plausible.io",
)
def test_consent_does_not_override_a_disabled_channel(monkeypatch):
    send = Mock()
    monkeypatch.setattr(providers, "send_event", send)

    track_registration_start(_request(CONSENT_GRANTED), referral_code="coach-a")

    send.assert_not_called()


# ---------------------------------------------------------------------------
# Acceptance
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_accept_post_stores_signed_choice_and_redirects_to_next(client):
    response = client.post(
        reverse("analytics:set-consent"),
        {"choice": CONSENT_GRANTED, "next": "/portal/"},
    )

    assert response.status_code == 302
    assert response["Location"] == "/portal/"
    morsel = response.cookies[CONSENT_COOKIE_NAME]
    assert morsel.value == encode_consent_choice(CONSENT_GRANTED)
    assert morsel["max-age"] == CONSENT_COOKIE_MAX_AGE
    assert morsel["httponly"] is True
    assert morsel["path"] == "/"
    assert morsel["samesite"] in {"Lax", "None"}
    assert read_consent_choice(
        _request(CONSENT_GRANTED)
    ) == CONSENT_GRANTED


@pytest.mark.django_db
def test_accepted_browser_renders_script_and_drops_banner(consenting_client):
    with override_settings(**PLAUSIBLE_SETTINGS):
        response = consenting_client.get(reverse("registrations:start-registration"))

    assert response.status_code == 200
    assert b"analytics_events.js" in response.content
    assert b"data-analytics-browser" in response.content
    assert b'class="fk-consent-banner"' not in response.content
    assert "Analītika pieņemta" in response.content.decode("utf-8")


@override_settings(**PLAUSIBLE_SETTINGS)
def test_accepted_server_events_send_with_referral_code(monkeypatch):
    send = Mock()
    monkeypatch.setattr(providers, "send_event", send)
    request = _request(CONSENT_GRANTED, path="/register/?ref=coach-a")

    track_registration_start(request, referral_code="coach-a")

    send.assert_called_once()
    assert send.call_args.args[0] == "registration_start"
    assert send.call_args.args[1]["referral_code"] == "coach-a"


@pytest.mark.django_db
def test_accepted_flow_emits_server_event_through_the_view(
    consenting_verified_client, monkeypatch
):
    send = Mock()
    monkeypatch.setattr(providers, "send_event", send)

    with override_settings(**PLAUSIBLE_SETTINGS):
        response = consenting_verified_client.get(reverse("registrations:new-application"))

    assert response.status_code == 302
    event_names = [call.args[0] for call in send.call_args_list]
    assert event_names == ["registration_start"]


@pytest.mark.django_db
def test_denied_flow_sends_no_server_event_through_the_view(
    verified_client, monkeypatch
):
    send = Mock()
    monkeypatch.setattr(providers, "send_event", send)
    grant_analytics_consent(verified_client, CONSENT_DENIED)

    with override_settings(**PLAUSIBLE_SETTINGS):
        response = verified_client.get(reverse("registrations:new-application"))

    assert response.status_code == 302
    send.assert_not_called()


@pytest.mark.django_db
def test_accepted_browser_bootstraps_sanitized_referral(consenting_client):
    session = consenting_client.session
    session["registration_referral_code"] = "coach-a"
    session.save()

    with override_settings(**PLAUSIBLE_SETTINGS):
        response = consenting_client.get(reverse("registrations:start-registration"))

    assert response.status_code == 200
    assert b"fkAnalyticsBaseProps" in response.content
    assert b'fkAnalyticsBaseProps.referral_code = "coach' in response.content


# ---------------------------------------------------------------------------
# Rejection
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_reject_post_stores_denial(consenting_client):
    response = consenting_client.post(
        reverse("analytics:set-consent"),
        {"choice": CONSENT_DENIED, "next": reverse("registrations:start-registration")},
    )

    assert response.status_code == 302
    morsel = response.cookies[CONSENT_COOKIE_NAME]
    assert read_consent_choice(_request(CONSENT_DENIED)) == CONSENT_DENIED
    assert morsel.value == encode_consent_choice(CONSENT_DENIED)


@pytest.mark.django_db
def test_denied_parent_can_still_register_and_use_the_portal(
    verified_client, parent_account
):
    from apps.registrations.models import RegistrationApplication

    grant_analytics_consent(verified_client, CONSENT_DENIED)
    RegistrationApplication.objects.create(
        parent_account=parent_account,
        status=RegistrationApplication.Status.DRAFT,
    )

    with override_settings(**PLAUSIBLE_SETTINGS):
        register_response = verified_client.get(
            reverse("registrations:start-registration")
        )
        portal_response = verified_client.get(reverse("registrations:parent-portal"))

    assert register_response.status_code == 200
    assert portal_response.status_code == 200
    _assert_no_analytics_script(portal_response)
    # Necessary session state and the CSRF token are untouched.
    from apps.accounts.session import PARENT_ACCOUNT_SESSION_KEY

    assert verified_client.session[PARENT_ACCOUNT_SESSION_KEY] == parent_account.pk
    assert b"csrfmiddlewaretoken" in register_response.content


@pytest.mark.django_db
def test_denied_browser_stores_referral_session_but_sends_nothing(
    client, monkeypatch
):
    send = Mock()
    monkeypatch.setattr(providers, "send_event", send)
    client.cookies[CONSENT_COOKIE_NAME] = encode_consent_choice(CONSENT_DENIED)

    with override_settings(**PLAUSIBLE_SETTINGS):
        response = client.get(
            reverse("registrations:start-registration") + "?ref=coach-a"
        )

    assert response.status_code == 200
    _assert_no_analytics_script(response)
    # Attribution is application data, not analytics: it still reaches the session.
    assert client.session["registration_referral_code"] == "coach-a"
    send.assert_not_called()


# ---------------------------------------------------------------------------
# Withdrawal and change
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_withdrawal_removes_script_and_stops_server_events(
    consenting_verified_client, monkeypatch
):
    send = Mock()
    monkeypatch.setattr(providers, "send_event", send)

    with override_settings(**PLAUSIBLE_SETTINGS):
        granted_response = consenting_verified_client.get(
            reverse("registrations:start-registration")
        )
        assert b"analytics_events.js" in granted_response.content

        consenting_verified_client.post(
            reverse("analytics:set-consent"),
            {"choice": CONSENT_DENIED, "next": "/register/"},
        )
        withdrawn_response = consenting_verified_client.get(
            reverse("registrations:start-registration")
        )

    _assert_no_analytics_script(withdrawn_response)
    assert "Tikai nepieciešamās" in withdrawn_response.content.decode("utf-8")

    with override_settings(**PLAUSIBLE_SETTINGS):
        consenting_verified_client.get(reverse("registrations:new-application"))
    send.assert_not_called()


@pytest.mark.django_db
def test_change_control_is_available_on_every_parent_page(consenting_client):
    with override_settings(**PLAUSIBLE_SETTINGS):
        response = consenting_client.get(reverse("registrations:start-registration"))

    assert response.status_code == 200
    policy_url = reverse("analytics:privacy-policy")
    assert policy_url.encode() in response.content
    assert response.content.count(b'action="/sikdatnu-izvele/"') == 2


@pytest.mark.django_db
@override_settings(**PLAUSIBLE_SETTINGS)
def test_policy_page_does_not_repeat_the_banner_prompt(client):
    response = client.get(reverse("analytics:privacy-policy"))

    assert response.status_code == 200
    assert b'class="fk-consent-banner"' not in response.content
    assert response.content.count(b'action="/sikdatnu-izvele/"') == 2


@pytest.mark.django_db
@override_settings(
    ANALYTICS_PROVIDER="stub",
    ANALYTICS_BROWSER_ENABLED=False,
    ANALYTICS_SERVER_ENABLED=False,
)
def test_policy_page_offers_both_choices_with_equal_weight(client):
    response = client.get(reverse("analytics:privacy-policy"))

    assert response.status_code == 200
    html = response.content.decode("utf-8")
    assert "Pieņemt analītiku" in html
    assert "Tikai nepieciešamās" in html
    # Equal prominence: both buttons carry the identical class attribute.
    assert html.count('class="fk-button fk-consent-button"') == 2
    assert html.count("csrfmiddlewaretoken") >= 2
    assert "fk-consent-button--primary" not in html


@pytest.mark.django_db
@override_settings(
    ANALYTICS_PROVIDER="stub",
    ANALYTICS_BROWSER_ENABLED=False,
    ANALYTICS_SERVER_ENABLED=False,
)
def test_policy_page_reports_current_choice(consenting_client):
    response = consenting_client.get(reverse("analytics:privacy-policy"))

    assert response.status_code == 200
    assert "Pašlaik esat pieņēmuši analītiku".encode() in response.content


@pytest.mark.django_db
@override_settings(**PLAUSIBLE_SETTINGS)
@pytest.mark.parametrize("choice", [CONSENT_GRANTED, CONSENT_DENIED])
def test_policy_page_with_a_stored_choice_renders_one_control_set(
    client, choice
):
    """The page body owns the controls; the footer must not repeat them."""
    grant_analytics_consent(client, choice)

    response = client.get(reverse("analytics:privacy-policy"))

    assert response.status_code == 200
    html = response.content.decode("utf-8")
    assert html.count('action="/sikdatnu-izvele/"') == 2
    assert html.count('class="fk-button fk-consent-button"') == 2
    assert html.count("Pieņemt analītiku") == 1
    assert html.count("Tikai nepieciešamās") == 1
    # The footer stays (link + status), only its buttons are suppressed.
    assert html.count('class="fk-consent-footer"') == 1
    expected_status = (
        "Analītika pieņemta" if choice == CONSENT_GRANTED else "Analītika noraidīta"
    )
    assert html.count(expected_status) == 1


@pytest.mark.django_db
@override_settings(**PLAUSIBLE_SETTINGS)
def test_policy_page_states_the_application_identifier_in_the_url(client):
    response = client.get(reverse("analytics:privacy-policy"))

    assert response.status_code == 200
    assert (
        "Pieteikuma lapas adresē ir redzams arī pieteikuma identifikators".encode()
        in response.content
    )


@pytest.mark.django_db
@override_settings(
    ANALYTICS_PROVIDER="stub",
    ANALYTICS_BROWSER_ENABLED=False,
    ANALYTICS_SERVER_ENABLED=False,
)
def test_policy_page_makes_no_provider_or_retention_claims(client):
    response = client.get(reverse("analytics:privacy-policy"))
    html = response.content.decode("utf-8").lower()

    for claim in ("plausible", "umami", "365", "gdpr"):
        assert claim not in html


# ---------------------------------------------------------------------------
# Malformed, tampered, expired, and unknown values
# ---------------------------------------------------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    "raw_cookie",
    [
        "",
        "granted",
        "not-a-signed-value",
        encode_consent_choice(CONSENT_GRANTED) + "x",
        signing.dumps(CONSENT_GRANTED),  # signed without the consent salt
        encode_consent_choice(CONSENT_DENIED) + "x",
    ],
    ids=["empty", "unsigned", "invalid", "tampered-grant", "wrong-salt", "tampered-denial"],
)
def test_malformed_or_tampered_cookie_denies(consenting_client, raw_cookie):
    consenting_client.cookies[CONSENT_COOKIE_NAME] = raw_cookie

    with override_settings(**PLAUSIBLE_SETTINGS):
        response = consenting_client.get(reverse("registrations:start-registration"))

    assert response.status_code == 200
    _assert_no_analytics_script(response)
    assert b'class="fk-consent-banner"' in response.content


def test_expired_cookie_denies(settings, monkeypatch):
    monkeypatch.setattr(consent_module, "CONSENT_COOKIE_MAX_AGE", -1)
    request = _request(CONSENT_GRANTED)

    assert read_consent_choice(request) == ""
    assert has_analytics_consent(request) is False


def test_non_string_signed_payload_denies(monkeypatch):
    request = RequestFactory().get("/register/")
    request.COOKIES[CONSENT_COOKIE_NAME] = signing.dumps(
        {"choice": CONSENT_GRANTED}, salt=consent_module._CONSENT_SALT
    )

    assert read_consent_choice(request) == ""


# ---------------------------------------------------------------------------
# Mutation protection
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_get_on_consent_endpoint_is_rejected(client):
    response = client.get(reverse("analytics:set-consent"))

    assert response.status_code == 405
    assert CONSENT_COOKIE_NAME not in response.cookies


@pytest.mark.django_db
def test_post_without_csrf_token_is_rejected(settings):
    settings.SESSION_COOKIE_SECURE = False
    enforcing = Client(enforce_csrf_checks=True)

    response = enforcing.post(
        reverse("analytics:set-consent"), {"choice": CONSENT_GRANTED}
    )

    assert response.status_code == 403
    assert CONSENT_COOKIE_NAME not in response.cookies


@pytest.mark.django_db
def test_invalid_choice_is_rejected_without_writing_state(consenting_client):
    consenting_client.cookies[CONSENT_COOKIE_NAME] = encode_consent_choice(
        CONSENT_GRANTED
    )

    response = consenting_client.post(
        reverse("analytics:set-consent"), {"choice": "maybe"}
    )

    assert response.status_code == 400
    assert CONSENT_COOKIE_NAME not in response.cookies


@pytest.mark.django_db
@pytest.mark.parametrize(
    "next_target",
    ["https://evil.example/steal", "//evil.example/steal", "javascript:alert(1)", "foo", "?x"],
)
def test_external_next_target_falls_back_to_registration(client, next_target):
    response = client.post(
        reverse("analytics:set-consent"),
        {"choice": CONSENT_DENIED, "next": next_target},
    )

    assert response.status_code == 302
    assert response["Location"] == reverse("registrations:start-registration")


@pytest.mark.django_db
def test_local_next_target_is_honoured(client):
    response = client.post(
        reverse("analytics:set-consent"),
        {"choice": CONSENT_DENIED, "next": reverse("analytics:privacy-policy")},
    )

    assert response.status_code == 302
    assert response["Location"] == reverse("analytics:privacy-policy")


@pytest.mark.django_db
def test_consent_cookie_is_downgraded_on_plain_http(settings):
    """Local/LAN UAT over http must still be able to store the choice."""
    settings.SESSION_COOKIE_SECURE = True
    settings.SESSION_COOKIE_SAMESITE = "None"
    plain_client = Client()

    response = plain_client.post(
        reverse("analytics:set-consent"),
        {"choice": CONSENT_DENIED},
        secure=False,
    )

    morsel = response.cookies[CONSENT_COOKIE_NAME]
    assert morsel["secure"] is False
    assert morsel["samesite"] == "Lax"


@pytest.mark.django_db
def test_consent_cookie_keeps_secure_flags_over_https(settings):
    settings.SESSION_COOKIE_SECURE = True
    secure_client = Client()

    response = secure_client.post(
        reverse("analytics:set-consent"),
        {"choice": CONSENT_DENIED},
        secure=True,
    )

    assert response.cookies[CONSENT_COOKIE_NAME]["secure"] is True


# ---------------------------------------------------------------------------
# Caching: consent-dependent HTML must not be shared across visitors
# ---------------------------------------------------------------------------


def _assert_private_consent_headers(response):
    assert "Cookie" in response["Vary"]
    assert response["Cache-Control"] == "private, no-cache, max-age=0"


def _cache_directives(value: str) -> dict[str, str]:
    directives: dict[str, str] = {}
    for part in value.split(","):
        name, _, raw = part.strip().partition("=")
        if name.strip():
            directives[name.strip().lower()] = raw.strip()
    return directives


def test_consent_cache_preserves_existing_vary_values():
    from django.http import HttpResponse

    from apps.analytics.consent import consent_dependent_page

    def view(request):
        response = HttpResponse("ok")
        response["Vary"] = "Accept-Encoding, User-Agent"
        return response

    response = consent_dependent_page(view)(None)

    vary_values = [value.strip() for value in response["Vary"].split(",")]
    assert {"Accept-Encoding", "User-Agent"} <= set(vary_values)
    assert vary_values.count("Cookie") == 1


def test_consent_cache_does_not_duplicate_vary_on_repeat_wrapping():
    from django.http import HttpResponse

    from apps.analytics.consent import consent_dependent_page

    def view(request):
        return HttpResponse("ok")

    response = consent_dependent_page(consent_dependent_page(view))(None)

    vary_values = [value.strip() for value in response["Vary"].split(",")]
    assert vary_values.count("Cookie") == 1


def test_consent_cache_preserves_existing_no_store():
    from django.http import HttpResponse

    from apps.analytics.consent import consent_dependent_page

    def view(request):
        response = HttpResponse("ok")
        response["Cache-Control"] = "no-store, must-revalidate"
        return response

    response = consent_dependent_page(view)(None)
    directives = _cache_directives(response["Cache-Control"])
    assert "no-store" in directives
    assert "must-revalidate" in directives
    assert "private" in directives
    assert "public" not in directives
    assert "Cookie" in response["Vary"]


def test_consent_cache_replaces_conflicting_public_and_max_age():
    from django.http import HttpResponse

    from apps.analytics.consent import consent_dependent_page

    def view(request):
        response = HttpResponse("ok")
        response["Cache-Control"] = "public, max-age=600"
        return response

    response = consent_dependent_page(view)(None)
    directives = _cache_directives(response["Cache-Control"])
    assert "public" not in directives
    assert "private" in directives
    assert "no-cache" in directives
    assert directives["max-age"] == "0"
    assert "no-store" not in directives
    names = [
        part.split("=", 1)[0].strip()
        for part in response["Cache-Control"].split(",")
        if part.strip()
    ]
    assert len(names) == len(set(names))


def test_consent_cache_headers_skip_non_html_responses():
    from django.http import JsonResponse

    from apps.analytics.consent import consent_dependent_page

    def view(request):
        return JsonResponse({"ok": True})

    response = consent_dependent_page(view)(None)

    assert "Cache-Control" not in response
    assert "Vary" not in response


@pytest.mark.django_db
@override_settings(**PLAUSIBLE_SETTINGS)
def test_register_page_is_private_and_varies_on_cookie(client):
    response = client.get(reverse("registrations:start-registration"))

    assert response.status_code == 200
    _assert_private_consent_headers(response)


@pytest.mark.django_db
@override_settings(**PLAUSIBLE_SETTINGS)
def test_policy_page_is_private_and_varies_on_cookie(client):
    response = client.get(reverse("analytics:privacy-policy"))

    assert response.status_code == 200
    _assert_private_consent_headers(response)


@pytest.mark.django_db
@override_settings(**PLAUSIBLE_SETTINGS)
def test_verify_page_is_private_and_varies_on_cookie(client):
    session = client.session
    session["pending_verification_email"] = "parent@example.com"
    session.save()

    response = client.get(reverse("accounts:verify-one-time-code"))

    assert response.status_code == 200
    _assert_private_consent_headers(response)


@pytest.mark.django_db
@override_settings(**PLAUSIBLE_SETTINGS)
def test_portal_page_is_private_and_varies_on_cookie(verified_client):
    response = verified_client.get(reverse("registrations:parent-portal"))

    assert response.status_code == 200
    _assert_private_consent_headers(response)


@pytest.mark.django_db
@override_settings(**PLAUSIBLE_SETTINGS)
def test_workspace_page_is_private_and_varies_on_cookie(
    verified_client, parent_account
):
    from apps.registrations.models import RegistrationApplication

    application = RegistrationApplication.objects.create(
        parent_account=parent_account,
        status=RegistrationApplication.Status.DRAFT,
    )

    response = verified_client.get(
        reverse("registrations:application-workspace", args=[application.pk])
    )

    assert response.status_code == 200
    _assert_private_consent_headers(response)


@pytest.mark.django_db
@override_settings(**PLAUSIBLE_SETTINGS)
def test_opposite_choices_get_their_own_html_interleaved():
    """Two browsers with opposite choices must never share consent-dependent HTML."""
    granted = grant_analytics_consent(Client())
    denied = grant_analytics_consent(Client(), CONSENT_DENIED)
    url = reverse("registrations:start-registration")

    for _ in range(3):
        granted_response = granted.get(url)
        denied_response = denied.get(url)

        assert granted_response.status_code == 200
        assert denied_response.status_code == 200
        assert b"analytics_events.js" in granted_response.content
        assert b"analytics_events.js" not in denied_response.content
        granted_html = granted_response.content.decode("utf-8")
        denied_html = denied_response.content.decode("utf-8")
        assert "Analītika pieņemta" in granted_html
        assert "Analītika pieņemta" not in denied_html
        assert "Analītika noraidīta" in denied_html
        _assert_private_consent_headers(granted_response)
        _assert_private_consent_headers(denied_response)


@pytest.mark.django_db
@override_settings(**PLAUSIBLE_SETTINGS)
def test_vary_header_preserves_existing_values(client):
    response = client.get(reverse("registrations:start-registration"))

    vary_values = {value.strip() for value in response["Vary"].split(",")}
    assert "Cookie" in vary_values
    assert all(value for value in vary_values)


# ---------------------------------------------------------------------------
# Inaccessible / unauthenticated surfaces
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_anonymous_portal_redirects_without_analytics_or_consent_cookie(client):
    with override_settings(**PLAUSIBLE_SETTINGS):
        response = client.get(reverse("registrations:parent-portal"))

    assert response.status_code == 302
    assert b"analytics_events.js" not in response.content
    assert CONSENT_COOKIE_NAME not in response.cookies


@pytest.mark.django_db
def test_missing_application_page_renders_no_analytics_or_consent_ui(
    consenting_verified_client,
):
    with override_settings(**PLAUSIBLE_SETTINGS):
        response = consenting_verified_client.get(
            reverse("registrations:application-workspace", args=[999999])
        )

    assert response.status_code == 404
    assert b"analytics_events.js" not in response.content
    assert b"fk-consent-banner" not in response.content


# ---------------------------------------------------------------------------
# Staff surfaces and provider defaults stay untouched
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_staff_admin_has_no_analytics_or_consent_ui(staff_client):
    with override_settings(**PLAUSIBLE_SETTINGS):
        response = staff_client.get(reverse("admin:index"))

    assert response.status_code == 200
    assert b"analytics_events.js" not in response.content
    assert b"fk-consent-banner" not in response.content
    assert b"umami.example.com" not in response.content


@override_settings(
    ANALYTICS_BROWSER_ENABLED=False,
    ANALYTICS_SERVER_ENABLED=False,
    ANALYTICS_PROVIDER="stub",
)
@pytest.mark.django_db
def test_granted_choice_does_not_enable_a_disabled_browser_channel(
    consenting_client,
):
    response = consenting_client.get(reverse("registrations:start-registration"))

    assert response.status_code == 200
    _assert_no_analytics_script(response)
    # No analytics configured, so there is nothing to ask about either.
    assert b'class="fk-consent-banner"' not in response.content
