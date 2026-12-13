# W2 D3 — private invoice access and synthetic test delivery

Implementation report for the slice in `BRIEF.md`, against the frozen contract
in `ACCEPTANCE.md` and `tests/acceptance/w2_delivery/test_delivery.py`
(neither was modified). The previous slice's report for native issuance is
preserved in git at `b574c2f`/`621d848`; this file now describes only the D3
candidate.

Local, synthetic, test-only. No provider, SMTP, queue, cloud, deployment or
real-recipient delivery is involved, and no production data or credentials were
used.

## What changed

One small staff-confirmed journey for one existing issued native invoice:

1. **Confirmation + explicit request.** `billing:native-delivery(document_id)`
   serves a read-only confirmation GET (invoice number, facts, CSRF token) and
   performs the single delivery on CSRF-protected POST. The existing
   `BillingRecord` admin change page links to it from every issued native
   installment row (`Native rēķini` panel).
2. **Server-derived recipient and link.** The recipient is resolved live through
   ParentAccount → Guardian → Member → BillingRecord and must be an active
   account under `.invalid`. The only link is `settings.SITE_URL` (validated as
   a bare HTTPS origin) plus `reverse("billing:native-parent-download")`. The
   POST body is never read, so a recipient/origin/series supplied by the caller
   is ignored.
3. **Durable intent before the sink.** `NativeInvoiceDeliveryAttempt` is a
   one-to-one row per document: the intent (`pending`) commits in its own
   transaction *before* the sink is called, so a repeated or concurrent
   confirmation reuses it and can never send twice. Outcomes are `accepted`
   (sink accepted — never "delivered to a person"), `failed` (sink raised) and
   `unknown` (uncertain/zero sink result). No automatic retry exists; a
   failed/unknown attempt stays durable and reviewable and is never re-sent.
4. **Hardwired in-memory sink.** `apps.billing.native_delivery.send_test_message`
   is the only sink seam; it instantiates Django's `locmem` backend directly
   (1 accepted / 0 unknown / raise on failure) and ignores `EMAIL_BACKEND`
   entirely. A configured SMTP backend is never constructed or reached.
5. **Private parent download.** `billing:native-parent-download(document_id)`
   re-checks ownership on every request, requires an `accepted` attempt, verifies
   the canonical PDF SHA-256, streams the same bytes with `Cache-Control:
   no-store`, and writes a redacted `native_invoice_access` audit (label is an
   opaque `parent-account:<pk>`, never the parent's email). Anonymous readers
   follow the existing parent sign-in flow (`/register/`); foreign families and
   undelivered documents are 404.
6. **Portal listing.** `/portal/` lists the owner's accepted test deliveries with
   the download link and the literal copy `Maksājuma statuss nav pārbaudīts.`;
   no payment or overdue state is inferred or displayed for them.
7. **Gate and capability.** `NATIVE_INVOICE_TEST_DELIVERY_ENABLED` defaults to
   `false`; when off, the route 404s before anything is written. Delivery needs
   the distinct `billing.deliver_native_invoice` permission (ordinary
   `view_nativeinvoicedocument` is insufficient), checked server-side.
8. **Redacted audit.** `AuditEvent` gained `native_invoice_delivery` and
   `native_invoice_access`. Their metadata is limited to series, number,
   covered month and outcome; no recipient, name, address or link is stored or
   logged, and the sink exception text is deliberately not logged.
9. **Shared access rule.** The portal listing and the private download use the
   same rule (`native_delivery.parent_can_read`): gate on, TEST series, active
   account, live canonical ownership, an accepted attempt and verifiable
   canonical bytes. An unverifiable document is neither listed nor served.

## Review repairs (same local slice)

Three review findings were repaired narrowly:

1. **Shared, live access rule.** `parent_can_read` is now the single rule for
   the listing *and* the download. The download loads the session account from
   the database (so an inactive account holding an existing session is denied
   and redirected to the existing sign-in flow), requires the delivery gate and
   the TEST series on every request, and verifies the PDF with the shared
   `canonical_pdf` helper — an absent digest is now treated like a mismatch.
   The listing applies the same gate/series/active/ownership/accepted/
   integrity rule, so it never offers a link the download refuses. Different
   families, anonymous readers, staff downloads and Invoice Ninja paths keep
   their existing behaviour.
2. **Durable reservation.** `reserve_intent` re-reads the canonical rows and
   commits the `pending` intent **and** its redacted `native_invoice_delivery`
   audit in one *outermost durable* transaction. An ambient (enclosing)
   transaction is refused with a controlled 409 instead of silently deferring
   that commit; the audit is part of the reservation, so an audit failure rolls
   the intent back and nothing is sent. The sink runs outside any transaction
   and row lock, and `deliver()` re-checks the active-staff delivery capability
   itself. The final `accepted`/`failed`/`unknown` status is written even when
   its secondary audit is unavailable, and one attempt is never re-sent. A
   `pending` row left by an interruption is shown as unresolved ("nav
   pabeigts — jāpārbauda manuāli") with manual review, never as completed.
3. **Gated admin link.** The delivery link moved out of the issuance panel into
   the billing-record change page and renders only when the delivery gate is on
   *and* the user holds the distinct active-staff delivery capability. Issuance
   PDF links and other staff permission behaviour are unchanged.

The hardwired `locmem` sink, the TEST-only series boundary, the Latvian portal
copy and the absence of queues/SMTP/provider actions are unchanged.

## Post-acceptance repair (blockers in the final verdict)

Two concrete blockers from the independent acceptance verdict were repaired;
the acceptance owner's frozen red cases and consumed-proof fixture (`1c1c67e`)
were not edited.

1. **Malformed HTTPS ports are refused.** `site_origin()` now parses the origin
   inside a guard and validates the *port* as well as the scheme/host: a
   nonnumeric, blank (`https://host:`), zero or out-of-range port, and any
   `urlsplit` parse error, raise the same controlled `site_url_invalid`
   refusal before any intent exists. The message link is rebuilt from the
   validated host and port, so a malformed `netloc` can never leak into it.
   A valid numeric port is preserved (e.g. `https://host:8443`). Django's
   `URLValidator(schemes=["https"])` runs first, so illegal hostname characters
   (`https://bad|host`), credential-like forms and blank ports are refused
   before the exact-origin/path/port checks; `localhost` and valid IPv6
   literals stay valid.
2. **The recipient must be verified for its exact current address.**
   `recipient_verified()` requires durable evidence bound to the current
   normalized address, with no new account schema, backfill, mail or auth-flow
   change: a **consumed** `EmailVerificationCode` matching that address, or a
   **consumed, account-bound claimed-email** `MagicLinkToken` whose claimed
   address is the same current address. An unconsumed record, an
   account-issued token without a claimed address, and evidence for a previous
   address never count — a different current address needs its own proof. The
   check runs in `recipient_for()` before the intent is reserved, so an
   unverified address produces no attempt and no sink call. The confirmation
   page states that delivery is unavailable when the recipient does not
   qualify.

Ownership for verified parent sessions (download and portal listing) is
unchanged.

Existing issuance, numbering, canonical PDF bytes, payment records and provider
paths are untouched; the delivery flow only reads the issued evidence row.

## Files touched

Product code:

- `apps/billing/native_delivery.py` (new) — gate, capability, server-derived
  recipient/origin, canonical-bytes verification, message building, hardwired
  sink seam, durable intent reservation and redacted outcome recording.
- `apps/billing/native_views.py` — `native_invoice_delivery` (GET/POST) and
  `native_parent_download`.
- `apps/billing/urls.py` — `billing:native-delivery`,
  `billing:native-parent-download`.
- `apps/billing/models.py` — `NativeInvoiceDeliveryAttempt` and the
  `deliver_native_invoice` permission.
- `apps/billing/migrations/0018_alter_nativeinvoicedocument_options_and_more.py`
  (new) — attempt table + permission.
- `apps/core/models.py` + `apps/core/migrations/0015_alter_auditevent_action.py`
  (new) — two audit action choices.
- `apps/billing/parent_portal.py` — `parent_native_deliveries(account)`.
- `apps/registrations/views.py` — pass the delivery listing to `/portal/`.
- `apps/billing/admin.py` — per-document delivery link on the billing record.
- `templates/billing/native_delivery.html` (new) — staff confirmation page.
- `templates/registrations/parent_portal.html` — owner-scoped listing block.
- `fk_cesis_mms/settings.py`, `.env.example` — default-off delivery gate.

Tests (developer, not frozen):

- `tests/billing/test_native_delivery.py` (new) — 43 tests covering the
  default-off gate, the distinct capability (endpoint *and* service), non-TEST
  series, live/inactive recipients, invalid `SITE_URL`, unverifiable evidence,
  refusal of an enclosing transaction, reservation-audit failure aborting
  without a send, the exact accepted message (recipient, one link, PDF
  attachment), forged POST fields, the ignored configured backend, the intent
  committed before the sink, repeats/`pending` reuse (reported as unresolved),
  `failed`/`unknown` durability without retry or exception-text leakage,
  per-request ownership (live reassignment and tamper), inactive-account
  denial, the gate/series/integrity-gated portal listing, the redacted audit,
  the gated admin link, malformed/valid HTTPS ports, and the consumed
  OTP / consumed claimed-email magic-link verification evidence (including
  unconsumed records and a changed current address).

The implementation commits left the acceptance inputs untouched. After the
initial verdict identified two gaps, Terra resumed the acceptance-design
session and produced red cases for recipient verification and invalid HTTPS
origins. The lead froze that revision in `1c1c67e` before product repair.
The current delivery test SHA-256 is
`1ba16152dcd01fe2bc2da3296492b287076b7f640092b76cebc8de5c3b9f1f9f`.
The earlier W2 issuance and sample acceptance directories were untouched.

## Commands

Environment used (disposable local PostgreSQL, shared existing venv, no install):

```
export DATABASE_URL=postgresql://w2_test:...@127.0.0.1:32771/w2_delivery_implement
export UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv
```

Focused developer tests (SQLite or PostgreSQL; PostgreSQL used below):

```
uv run --no-sync pytest -q tests/billing/test_native_delivery.py
```

Delivery acceptance (strict, real PostgreSQL + Chromium):

```
W2_STRICT_ACCEPTANCE=1 uv run --no-sync pytest -q tests/acceptance/w2_delivery
```

Full candidate acceptance gate (native issuance + approved sample + delivery):

```
W2_STRICT_ACCEPTANCE=1 uv run --no-sync pytest -q tests/acceptance/w2_native tests/acceptance/w2_example tests/acceptance/w2_delivery
```

Surrounding regression apps:

```
uv run --no-sync pytest -q tests/billing tests/core
uv run --no-sync pytest -q tests/registrations
```

Static and schema checks:

```
uv run --no-sync ruff check .
uv run --no-sync mypy .
uv run --no-sync python manage.py makemigrations --check --dry-run
```

## Results (this candidate)

- `tests/billing/test_native_delivery.py`: **43 passed**
- `tests/acceptance/w2_delivery`: **7 passed** (strict PostgreSQL + Chromium,
  zero skips) — re-run green after the review repairs and again after the
  post-acceptance repair (the frozen red case 4 now passes)
- `tests/acceptance/w2_native tests/acceptance/w2_example tests/acceptance/w2_delivery`:
  **43 passed**, zero failures/skips
- `tests/billing tests/core`: **532 passed** (post-acceptance repair);
  earlier: **513** pre-repair and **992** with `tests/admin_hub` after the
  review repairs
- `tests/registrations`: **1210 passed** (pre-repair)
- Full suite (pre-repair): **3933 passed**, zero failures/skips
- `ruff check .`: clean; `mypy .`: no issues; `makemigrations --check`: no
  changes (the repair adds no migration).
- Manual fail-closed inspection of the verdict's reproduction: `notaport`,
  `:65536`, `:` and `:0` now raise `site_url_invalid`; a plain
  `https://club.example.invalid` still resolves to itself.

## Notes and limits

- The sink is the in-memory backend only; `accepted` means "accepted by the
  synthetic sink", never real delivery. Accountant approval of real delivery,
  SMTP/provider delivery, deployment and live rollout remain open and
  unauthorized.
- The reservation refuses an ambient transaction, so service callers must not
  wrap it in `transaction.atomic()`; the delivery test module runs in
  `transaction=True` mode for the same reason (and to mirror a real autocommit
  request).
- No retry flow is implemented (the acceptance contract does not require one);
  a failure/uncertainty is a durable, reviewable, non-retried outcome.
- The audit is `record_audit_event`-based (fail-safe); the durable attempt row,
  not the audit, is the authoritative outcome. The parent download refuses to
  serve when its access audit cannot be written.
- Tests use synthetic people (`*.example.invalid`), a synthetic TEST series and
  a disposable database; no production database or external service was used.
