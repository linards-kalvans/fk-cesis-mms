# Analytics (P10) — Public-site analytics + registration funnel

*Added 2026-07-08. Provider adapter ships with `stub` (no-op), `plausible`, and `umami` modes.*

*2026-12-08: both channels are now gated behind an explicit parent opt-in. See
"Consent gate" below; the earlier no-consent behaviour no longer applies.*

*2026-12-09: the consent controls return the parent to the page they came from
instead of the cookie policy page. See "Consent gate" below.*

## Platform selection

| Platform | GDPR/privacy | Funnel/events | Ops burden | Verdict |
|---|---|---|---|---|
| **Plausible** | Self-hosted or cloud; no cookies by default; IP minimisation configurable; DPA available. | Pageviews, referrers, top pages, custom events, event properties, server-side events, referral segmentation. | One script tag + optional server API calls. No custom stack. | **Selected** |
| Umami | Self-hosted; privacy-focused; custom browser events and `/api/send`. | Similar event model to Plausible. | Comparable complexity. | Fallback if Plausible is rejected. |
| Matomo | Mature, feature-rich, self-hosted. | Powerful but requires more configuration. | Heavier ops burden than needed for this milestone. | Too heavy for P10. |
| PostHog | Powerful funnels, session replay, experiments. | Broad product-analytics platform. | Requires disabling autocapture, session replay, and extra features to reach privacy parity. | Too broad unless explicitly scoped down. |

**Decision:** Plausible was the default first choice, but self-hosted Umami is also supported because the club already runs it. The app code hides provider specifics behind a small adapter in `apps/analytics/providers.py`, so replacement stays cheap.

## Configuration

All settings are environment variables. Defaults are safe for development (disabled or stubbed).

| Variable | Required | Default | Description |
|---|---|---|---|
| `ANALYTICS_PROVIDER` | No | `stub` | `stub` (no-op), `plausible`, or `umami`. |
| `ANALYTICS_BROWSER_ENABLED` | No | `false` | Render analytics script on parent pages. |
| `ANALYTICS_SERVER_ENABLED` | No | `false` | Emit server-side milestone events. |
| `ANALYTICS_DOMAIN` | No | `""` | Plausible site domain (e.g. `mms.fkcesis.lv`). |
| `ANALYTICS_SITE_ID` | No | `""` | Umami website UUID. Required only for `ANALYTICS_PROVIDER=umami`. |
| `ANALYTICS_API_URL` | No | `""` | Provider base URL (e.g. `https://plausible.io` or `https://umami.example.com`). |
| `ANALYTICS_API_KEY` | No | `""` | Not used by Plausible (server events use no auth). Reserved for future providers. |
| `ANALYTICS_TIMEOUT_SECONDS` | No | `2` | HTTP timeout for server-side event POSTs. |

Enablement steps:

1. Add the site in Plausible or Umami.
2. For Plausible, set `ANALYTICS_DOMAIN` to the site domain. For Umami, set `ANALYTICS_SITE_ID` to the website UUID.
3. Set the matching provider config in the production `.env`.
4. Restart the web process. Browser analytics activates immediately; server events activate on the next request.
5. Analytics still does nothing for a parent until they accept the in-page opt-in; see
   "Consent gate" below. Enabling the flags does not collect data on its own.

Plausible example:

```env
ANALYTICS_PROVIDER=plausible
ANALYTICS_BROWSER_ENABLED=true
ANALYTICS_SERVER_ENABLED=true
ANALYTICS_DOMAIN=mms.fkcesis.lv
ANALYTICS_API_URL=https://plausible.io
```

Umami example:

```env
ANALYTICS_PROVIDER=umami
ANALYTICS_BROWSER_ENABLED=true
ANALYTICS_SERVER_ENABLED=true
ANALYTICS_API_URL=https://umami.example.com
ANALYTICS_SITE_ID=your-umami-website-uuid
```

**Production enablement requires provider setup + dashboard smoke.** Do not flip the flags to `true` without first verifying that pageviews and at least one server event appear in the provider dashboard.

## Consent gate (2026-12-08)

Analytics is **opt-in and deny-by-default**. Both channels — the browser script/events
and the server milestone events — require an explicit choice stored in a signed,
`HttpOnly` cookie (`fk_analytics_consent`, 180-day lifetime, `SameSite`/`Secure`
following the session-cookie settings).

- The cookie is written only by `POST /sikdatnu-izvele/` (`apps/analytics/views.py`),
  which is CSRF-protected and returns 405 for GET. An unknown choice is a 400 and
  writes nothing; `next` is validated against the current host, so the endpoint
  cannot be used as an open redirect.
- Return targets are validated in one place, `apps/analytics/targets.py`, at both
  boundaries: the controls render only a validated local target, and the POST
  endpoint re-validates the submitted value. External hosts, scheme-relative URLs,
  backslash and percent-encoded (`%2f`, `%5c`) escapes, control characters,
  over-long targets, the POST-only consent endpoint itself, policy targets that
  already carry their own `next`, and credential-bearing magic-link paths
  (`/accounts/verify/<token>/`) all fall back to a known parent page.
- Path guards compare one shared, decoded and slash-normalized form of the path,
  so `/%73ikdatnu-izvele/`, `/sikdatnu-izvele`, `/sikdatnu-izvele/./` and
  repeatedly encoded variants are all recognised as the consent endpoint. The
  decode budget is shared by every guard and bounded; a value that is still
  changing at the cap is rejected instead of classified. The URL is split into
  path and query *before* decoding, so an encoded `%23` cannot turn the rest of a
  query into a fragment and hide a nested `next` — and an encoded `?` or `#`
  inside a decoded path is rejected outright.
- The policy page renders no browser analytics at all, even with consent granted:
  its own URL carries the page of origin (with that page's query string) in the
  `next` parameter, and a browser provider reports the visited URL. Accept and
  withdraw stay available because they are plain POST forms that need no script.
- Choosing from the policy page returns the parent to the page they opened it from:
  the banner ("Uzzināt vairāk") and footer ("Sīkdatnes un privātums") links carry
  the current path and query string, and the policy page resolves that `next`
  instead of submitting its own URL. A direct policy visit, or a missing/unusable
  value, returns to the registration entry page (`/register/`). Revisiting the
  policy page keeps the same origin rather than nesting one target inside another.
- Any missing cookie, bad signature, expired cookie, wrong-purpose signature,
  non-string payload, or unknown value reads as "undecided" and denies.
- `{% analytics_browser %}` renders nothing (script, tracker, referral bootstrap)
  without consent. `track_event()` refuses without a request or without consent, so
  a caller that forgets the request cannot bypass the gate.
- The referral code is still stored in the session and persisted on the application
  when analytics is refused — it is application attribution data, not analytics.
- Necessary cookies (session, CSRF) and the registration/portal flows never depend
  on the choice. Parents can change or withdraw the choice from the footer control on
  every page built on `templates/parent_ui/base_parent_page.html` (register entry,
  verification code, portal, application workspace, policy page) and from
  `/sikdatnu-politika/`. The legacy `/accounts/request-magic-link/`,
  `/accounts/verify/<token>/` and invalid-link pages extend `templates/base.html`
  instead: they render no analytics and no consent footer, so from those pages the
  choice can only be changed by opening `/sikdatnu-politika/` or any parent-shell
  page directly. Their views still send the consent cache headers, so caching is not
  weakened by the missing UI.
- The banner is shown only when analytics is configured (`ANALYTICS_BROWSER_ENABLED`
  or `ANALYTICS_SERVER_ENABLED` true with a usable provider config) and no choice is
  stored. Staff/admin surfaces render no consent UI or analytics.
- Existing sessions are not migrated: a returning parent with no consent cookie
  simply starts undecided (analytics off) and is asked once.
- Consent-dependent parent HTML is served with `Vary: Cookie` and a private
  revalidate policy (`private, no-cache, max-age=0` when the view sets no
  `Cache-Control`) via `consent_dependent_page`. The merge keeps existing `Vary`
  values, keeps a stricter upstream `no-store`, and replaces `public`/positive
  `max-age` instead of appending contradictory directives, so a shared cache can
  never hand one visitor's consent-dependent markup to another.
- Withdrawal stops future tracking for that browser immediately. It does not delete
  data already transmitted or anything the provider already stores.

The parent-facing policy page describes necessary cookies, the optional analytics
request metadata (browser and server flows, including the application identifier that
appears in the application page URL), and the change/withdrawal control. It
intentionally names no provider and no retention period, and asserts nothing about
provider-side cookie behaviour, because those are deployment decisions this
repository does not establish.

### Operational verification required before production enablement

Code cannot substantiate the following. A human must complete and record each item,
and update the policy page with real details once they are verified:

- [ ] Confirm which analytics provider is actually deployed, its hosting location,
      and whether the club or the vendor is controller/processor.
- [ ] Confirm the provider's IP handling and cookies, and its configured retention
      period.
- [ ] Confirm exactly which URL/title/referrer/user-agent data the deployed browser
      provider script transmits, and that the policy page describes it accurately.
- [ ] Obtain legal review of the Latvian privacy/cookie copy, then update
      `templates/analytics/privacy_policy.html` with the substantiated provider and
      retention facts.
- [ ] Verify the provider dashboard receives pageviews **and** server events only
      after a browser accepts the banner, and receives nothing after withdrawal.
- [ ] Decide and document how data already sent before a withdrawal is deleted, if at
      all; the code does not delete it.

Do not claim legal sign-off, GDPR compliance, or a retention period from the code or
from this document.

## Event catalog

### Browser events

Triggered by `data-analytics-event` and `data-analytics-impression` attributes on parent-facing templates. Admin pages never render these attributes.

| Event name | Where emitted | Purpose |
|---|---|---|
| `portal_visit` | `/portal/` (impression) | Parent enters the portal. |
| `cta_start_registration` | `/portal/` + `/register/` CTA buttons | Parent clicks "Start registration". |
| `cta_continue_application` | `/portal/` application card CTA | Parent opens an existing application. |
| `cta_new_application` | `/portal/` empty-state CTA | Parent clicks "Start new registration" from empty portal. |
| `cta_submit_application` | `/applications/<id>/` review step submit button | Parent submits the application. |
| `portal_empty_state_shown` | `/portal/` when no applications exist (impression) | Portal shows the empty-state card. |
| `portal_error_state_shown` | `/portal/` when an error occurs (impression) | Portal shows the error-state card. |
| `application_validation_error_summary_shown` | `/applications/<id>/` on validation failure (impression) | Application workspace shows the error summary. |

### Server events

Emitted by Django milestone helpers in `apps/analytics/services.py` when `ANALYTICS_SERVER_ENABLED=true`.

| Event name | Where emitted | Purpose |
|---|---|---|
| `registration_start` | New application creation after verified parent access | Parent begins a new application. |
| `email_verified` | Successful one-time email verification | Parent's email is verified. |
| `application_submitted` | Application enters `submitted` state | Parent submits the application. |

### Safe event properties

Only the following property keys are allowed in any analytics payload (enforced by `apps/analytics/sanitize.py`):

| Property | Allowed values | Where used |
|---|---|---|
| `page_area` | `registration`, `portal`, `application` | All events |
| `event_source` | Fixed enum per event (e.g. `new_application`, `email_verification`, `submit`, `hero`, `application_card`, `empty_state`, `check_other_email`, `review_step`) | All events |
| `application_status` | `draft`, `submitted`, `approved`, `rejected`, `fix_requested` | `cta_submit_application`, `cta_continue_application` |
| `referral_code` | Sanitized `?ref=...` value (see below) | Server milestone events and early browser events before application creation |
| `error_kind` | `validation_summary`, `empty_state`, `error_state` | Error/empty-state impressions |

### Forbidden data

Analytics **event properties** must never include:

- Names, email addresses, phone numbers, personal IDs
- Document metadata or document filenames
- Free-text form values
- Model primary keys for `Guardian`, `ParentAccount`, `Member`, or `RegistrationApplication`

The server-side `sanitize_event_props()` function enforces an allowlist — any property not in the allowed set is silently dropped. The browser tracker never reads form values or user objects.

This allowlist covers **event properties only**. Request metadata (page URL, user
agent, and per adapter/provider the client IP) is transmitted separately as described
in "Data actually transmitted" and is not filtered by that allowlist. Both channels
send the page URL, and on application pages that URL is `/applications/<id>/`, so the
`RegistrationApplication` primary key does leave the app as part of the URL. Neither
the tracker nor the server adds that key as an event property; the URL is the only
path it takes. Treat it as a stable system reference (not a person identifier) when
verifying provider storage and retention, and do not claim that primary keys never
leave the app.

## Referral code

Referral codes enter the system only through a URL query parameter:

```
/register/?ref=coach-a
```

Rules:

- Sanitize to lowercase ASCII letters (`a-z`), digits (`0-9`), dash (`-`), and underscore (`_`).
- Trim whitespace.
- Cap length at 64 characters.
- Invalid codes are silently ignored (empty string).
- The sanitized code is stored in the session (`registration_referral_code`) until a `RegistrationApplication` is created.
- On application creation, the code is persisted on `RegistrationApplication.referral_code`.
- The code is sent as the `referral_code` property on server events (`registration_start`, `email_verified`, `application_submitted`) and bootstrapped into the browser tracker via `window.fkAnalyticsBaseProps`.

The first slice does not add referral-code admin list filters, export columns, or a Django report. Analytics dashboard segmentation is the reporting surface.

## Privacy / GDPR posture

### Hosting

- Plausible can be self-hosted (recommended for data residency) or used via plausible.io (EU-based). Self-hosting puts full data control in the club's hands.
- Neither channel is PII-free by construction: both send request metadata (URL, user
  agent, and per adapter/provider the client IP). No form values, names, emails,
  personal IDs, addresses, or document contents are sent. See "Data actually
  transmitted" below.

### Data actually transmitted

| Channel | What leaves the app | Source |
|---|---|---|
| Browser provider script | Provider-defined. Typically page URL, page title, referrer, user agent, and (depending on provider configuration) the client IP; cookies/identifiers depend on the provider and version. | Third-party script in `templates/analytics/browser.html` |
| Server events | Event name, page URL/path, allowlisted props (`page_area`, `event_source`, `application_status`, `referral_code`, `error_kind`), `User-Agent`, and `X-Forwarded-For` (the request's `REMOTE_ADDR`) for the Plausible adapter. | `apps/analytics/providers.py` |

The page URL in this table is request metadata, not an event property: on
`/applications/<id>/` it carries the `RegistrationApplication` primary key, and on
`/register/?ref=...` it carries the referral code. Analytics payloads are therefore
not free of model identifiers, even though no event property may contain one.

Provider-specific behaviour (title/referrer capture, IP handling, cookies, retention)
is provider-, version-, and configuration-dependent. It is **not verified in this
repository**; confirm it against the deployed provider before enablement and describe
it in the parent policy page.

### Cookies

- The app itself sets only `fk_analytics_consent`: an `HttpOnly`, signed preference
  cookie that holds the visitor's choice. It is not a tracking cookie.
- Whether the deployed provider sets cookies is provider- and version-dependent. This
  repository does not assert either way; verify in the deployed provider.
- Provider scripts never load before consent, so an undecided or refusing parent
  creates no provider cookie or identifier from the tracker.

### IP handling

- The Plausible adapter forwards `X-Forwarded-For` with the request's `REMOTE_ADDR`;
  whether the provider stores full IPs depends on its IP-minimisation configuration.
  The Umami adapter forwards hostname/path/user agent and no forwarded-IP header.
- **Verify IP handling in the provider dashboard before production enablement.**

### Retention

- Retention is controlled in the provider dashboard/configuration, not in this application.
- Any default quoted by a provider (for example 365 days in a stock Plausible setup)
  is a provider setting, not a property of this app. Verify the deployed value before
  enabling and record it on the policy page.
- **Set retention in the provider dashboard before production enablement.** The
  parent policy page deliberately states no retention period until it is verified.

### DPA / self-host responsibility

- If using plausible.io: they provide a DPA. Review before enabling.
- If self-hosting: the club is the data controller and processor. Document the server location and access controls.

### Consent / notice implications

- The app enforces an explicit opt-in before either channel collects anything,
  regardless of provider. The previous assumption that a cookie-free provider needs
  no consent no longer describes the shipped behaviour.
- Withdrawal stops future browser and server tracking for that browser. It does not
  delete data already transmitted or anything the provider already stores; deletion
  is a provider/operator action.
- Refusing analytics never blocks registration, the portal, the session, or CSRF.
- Legal review of the policy copy remains an operational task; this repository makes
  no legal claim.

## Production checklist

Before enabling analytics in production:

- [ ] Analytics platform is deployed (self-hosted or cloud) and the site is added.
- [ ] `ANALYTICS_PROVIDER=plausible` is set in production `.env`.
- [ ] `ANALYTICS_DOMAIN` and `ANALYTICS_API_URL` are set to valid values.
- [ ] `ANALYTICS_BROWSER_ENABLED=true` — verify pageviews appear in the dashboard.
- [ ] `ANALYTICS_SERVER_ENABLED=true` — verify at least one server event appears.
- [ ] Verify no pageview or event reaches the dashboard before a parent accepts, and
      that accepting then withdrawing stops both channels.
- [ ] IP minimisation is enabled in the provider dashboard.
- [ ] Retention period is set to match the club's data-retention policy.
- [ ] Policy page updated with the verified provider and retention facts; legal
      review recorded (see "Operational verification required" above).
- [ ] Admin pages (`/admin/...`) do **not** render analytics scripts (verified by inspection).

## Administration

- Admin pages (`/admin/...`) never render analytics scripts and never emit analytics events.
- There is **no Django dashboard or reporting UI** in P10. All reporting lives in the analytics provider's native dashboard.
- No analytics models are stored in the Django database. The only persistence is `RegistrationApplication.referral_code` (max 64 chars, sanitized).

## Error handling

- Provider failures (HTTP errors, timeouts) are logged as warnings and swallowed. They never raise into parent-facing views.
- Missing or invalid provider config disables analytics silently (the browser script is a no-op `window.plausible = function(){}`).
- Server-side event POSTs use a short timeout (`ANALYTICS_TIMEOUT_SECONDS`, default 2s).

## Files

| File | Purpose |
|---|---|
| `apps/analytics/config.py` | Env-driven settings helpers (`analytics_browser_configured`, `analytics_server_configured`). |
| `apps/analytics/consent.py` | Signed consent cookie: encode/read, default deny, `has_analytics_consent()`. |
| `apps/analytics/targets.py` | Validated local return targets for the consent controls (origin propagation, fallback, open-redirect and loop rejection). |
| `apps/analytics/views.py` | `POST /sikdatnu-izvele/` (only consent writer) and `GET /sikdatnu-politika/`. |
| `apps/analytics/providers.py` | Provider boundary: `send_event(name, props, request)`. Dispatches on `ANALYTICS_PROVIDER`. |
| `apps/analytics/services.py` | `track_event()` + milestone helpers (`track_registration_start`, `track_email_verified`, `track_application_submitted`); refuses without request and consent. |
| `apps/analytics/sanitize.py` | Referral-code sanitizer + event-property allowlist. |
| `apps/analytics/templatetags/analytics_tags.py` | `{% analytics_browser %}`, `{% analytics_consent_banner %}`, `{% analytics_consent_footer %}`. |
| `templates/analytics/browser.html` | Browser script partial (provider script + stub + tracker JS). |
| `templates/analytics/privacy_policy.html` | Parent cookie/privacy page with the change control (no provider or retention claims). |
| `templates/parent_ui/includes/analytics_consent_{banner,footer,choices}.html` | Opt-in prompt, always-available change control, and the shared equal-weight choice forms; the policy links carry the page of origin and the forms submit the validated return target. |
| `static/js/analytics_events.js` | Declarative event tracker (click + impression via `data-analytics-*` attributes). |
