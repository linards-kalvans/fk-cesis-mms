# Parent Analytics Consent Implementation Plan

**Goal:** Make parent analytics an explicit, withdrawable opt-in. No browser script,
browser event, or server milestone event runs without a server-verifiable choice
scoped to the visitor's browser. Necessary session and CSRF behaviour never depends
on that choice.

**Architecture:** A signed consent cookie (`fk_analytics_consent`) is the single
source of truth, written only by a CSRF-protected POST endpoint and read on the
server for both channels. Browser rendering keeps its existing `{% analytics_browser %}`
entry point; the tag now also requires consent. Server events keep their existing
`track_event()` entry point; it now refuses without consent and without a request.
Deny is the default for a missing, malformed, tampered, or expired value.

**Tech stack:** Django (signed cookies via `django.core.signing`), server-rendered
Latvian templates, no new dependency, no migration, no new environment variable.

## Constraints

- Browser and server analytics are opt-in. Default is deny.
- Staff surfaces and provider configuration defaults are unchanged (`ANALYTICS_*`
  env defaults stay as they are; no provider is enabled by this change).
- Refusing analytics must not block registration, the parent portal, the session
  cookie, or CSRF protection.
- The consent mutation is POST-only and CSRF-protected; no GET mutation.
- Parent-facing cookie/privacy copy describes observed behaviour only. It must not
  claim a provider, retention period, certification, or legal conclusion. Provider
  and retention verification stays an explicit developer/operator task.
- No deployment, commit, push, or production edit.

## 1. Regression coverage (TDD)

- [ ] Add `tests/analytics/test_consent.py` covering default denial (configured
      browser/server channels with no cookie), acceptance, rejection, withdrawal,
      tampered/malformed/expired values, invalid POST choice, CSRF rejection, GET
      rejection, safe `next` handling, browser plus server enforcement including the
      referral bootstrap and session referral path, staff/admin exclusion, and
      registration/portal availability while denied.
- [ ] Update the existing `tests/analytics/test_services.py` contract to prove
      `track_event()` without a consented request sends nothing.

## 2. Implement and verify

- [ ] `apps/analytics/consent.py` (new): cookie name, 180-day lifetime, signed
      encode/read helpers, `has_analytics_consent()`, `read_consent_choice()`,
      `set_consent_cookie()`. Any signature error, expiry, unknown value, or missing
      cookie reads as "undecided" and therefore denies.
- [ ] `apps/analytics/views.py` (new) + `apps/analytics/urls.py` (new):
      `POST /sikdatnu-izvele/` writes the choice and redirects to a validated local
      `next`; `GET /sikdatnu-politika/` renders the parent policy page. GET on the
      mutation endpoint is a 405. Mount in `fk_cesis_mms/urls.py`.
- [ ] `apps/analytics/services.py`: `track_event()` refuses without a request and
      without granted consent.
- [ ] `apps/analytics/templatetags/analytics_tags.py`: `{% analytics_browser %}`
      gates on consent (including the referral bootstrap), and two new tags render
      the consent banner and the always-available change control.
- [ ] `templates/parent_ui/base_parent_page.html`, new consent banner/footer/choice
      partials, `templates/analytics/privacy_policy.html`: equal-prominence Latvian
      accept / necessary-only controls, no JavaScript required.
- [ ] `static/css/parent_theme.css`: banner, footer, and choice-button styles with
      equal visual weight for both choices and mobile touch targets.
- [ ] `apps/core/middleware.py`: include the consent cookie in the existing
      plain-HTTP downgrade list so LAN/local UAT can store the choice.
- [ ] Update `docs/analytics.md`: consent mechanics, default deny, withdrawal,
      policy-page limits, and the explicit operational verification checklist
      (provider identity, retention, legal review) that code cannot substantiate.
- [ ] Run focused analytics tests, then the project gates as feasible
      (`pytest`, `ruff`, `mypy`, `makemigrations --check`); update the graph.

## 3. Out of scope

- Provider integration changes, new providers, or new analytics events.
- Analytics of staff/admin surfaces.
- Storing consent in the database or adding a migration.
- Any claim of legal sign-off.
