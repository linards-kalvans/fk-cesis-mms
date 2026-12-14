# W2 — native invoicing in the Admin Hub

Implementation report for the slice in `BRIEF.md`, against the acceptance design
in `ACCEPTANCE.md` and the frozen tests in `tests/acceptance/w2_hub/`. Neither
`ACCEPTANCE.md` nor any acceptance test was edited by this implementation; the
acceptance revision already present in the working tree is committed unchanged.

Local, synthetic, test-only. No new configuration surface, no migration, no live
mail, no payment service, no provider, no deployment and no production access.

## What changed

Staff can now run the existing single-installment native TEST workflow entirely
from Admin Hub. Nothing about the workflow itself was re-implemented: the Hub
calls the same issuance service, the same synthetic delivery service, the same
gates, capabilities and audits.

1. **One presentation of the workflow, two surfaces.**
   `apps/billing/native_views.py` now exposes `preview_response`,
   `confirm_response`, `download_response` and `delivery_response`: they take an
   already-resolved record/document, the template to render and the return
   routes to use. The existing direct staff views
   (`billing:native-preview|confirm|download|delivery`) became thin wrappers and
   behave exactly as before (same status codes, redirect, no-store headers,
   audits). The Hub renders the same helpers into Hub templates and Hub routes.
   `required_series()` replaced the private `_requires_series()` so both
   surfaces share the TEST-series gate.
2. **Hub routes, application-scoped.** New routes under `/hub/`:
   `admin_hub:native-preview` / `native-confirm`
   (`pieteikumi/<application_pk>/native/rekins/<record_pk>/…`) and
   `admin_hub:native-download` / `native-delivery`
   (`pieteikumi/<application_pk>/native/dokuments/<document_pk>/…`).
   `apps/admin_hub/native_views.py` resolves the application and its current
   billing record with the same `load_pipeline_objects()` derivation the billing
   page uses, so a borrowed record or document id from another application is a
   404 (and a record from another season is not addressable). Capabilities are
   the existing ones: `billing.issue_native_invoice` for preview/confirm/
   download, `billing.deliver_native_invoice` for delivery, plus the existing
   `NATIVE_INVOICE_SERIES` and `NATIVE_INVOICE_TEST_DELIVERY_ENABLED` gates and
   Django's CSRF protection on every POST.
3. **Hub UI (Latvian, normal Hub chrome).** `admin_hub/native_preview.html` and
   `admin_hub/native_delivery.html` extend `admin_hub/base_hub.html` (header,
   nav, step rail, action bar), show the member, the covered month, the amount,
   the signed `preview_token` in a CSRF-protected POST, the persisted delivery
   status and a server-derived return to the Hub billing page. The Hub layout is
   presentation only; the PDF, the number and the attempt row are the same
   persisted evidence as before.
4. **Discoverability on the existing billing surface.**
   `apps/admin_hub/native.py` adds a "Vietējie TEST rēķini" block to
   `templates/admin_hub/billing.html`. Pending months come from
   `native_issuance.installment_obligations()` filtered through
   `select_installment()` (so the selector can only offer what confirmation
   accepts), already-issued months are excluded and listed as rows with their
   audited no-store PDF link and either the delivery action or the persisted
   delivery status. The block renders only with the issuance capability and a
   configured TEST series.
5. **Duplicate protection is the existing one.** A repeated confirmation
   returns the same immutable document (row lock, one row per covered month,
   hash-verified bytes); a repeated delivery reuses the single
   `NativeInvoiceDeliveryAttempt` and never sends again; the persisted outcome
   (`accepted`/`failed`/`unknown`/`pending`) is what both Hub pages show.

## Files touched

Product code:

- `apps/billing/native_views.py` — shared `*_response` helpers; direct views are
  thin wrappers (no behaviour change).
- `apps/admin_hub/native_views.py` (new) — Hub routes' views: application scope,
  capability gates, Hub templates and Hub return routes.
- `apps/admin_hub/native.py` (new) — derived billing-page block (pending months
  + issued documents + delivery state).
- `apps/admin_hub/urls.py` — four Hub routes.
- `apps/admin_hub/views.py` — `billing_view` passes the native block context.
- `templates/admin_hub/billing.html` — the "Vietējie TEST rēķini" card.
- `templates/admin_hub/native_preview.html` (new),
  `templates/admin_hub/native_delivery.html` (new).

Tests (developer, not frozen):

- `tests/admin_hub/test_hub_native.py` (new, 14 tests): discoverable entry and
  eligible-month filtering, issued month moves to its document row, the block is
  hidden without capability or series, cross-application record/document
  isolation (preview/confirm/download/delivery), issue/deliver capability
  denial, missing CSRF, disabled TEST series issuing nothing, one immutable
  document on repeated confirmation plus stale-token rejection and hash/no-store
  download with audits, delivery gate off writing nothing, delivery covering
  one message/one attempt/return route/persisted status, the failed outcome
  rendering, and a draft record offering no months.

No schema change, no settings change, no migration, no new dependency.

## Commands

Environment (disposable PostgreSQL 18 + the existing virtualenv):

```
export DATABASE_URL='postgresql://<user>:<password>@127.0.0.1:<port>/<database>'
export UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv
export W2_STRICT_ACCEPTANCE=1
export W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell
```

Developer unit tests for this slice:

```
uv run --no-sync pytest -q tests/admin_hub/test_hub_native.py
```

Acceptance criteria (each command from ACCEPTANCE.md):

```
uv run --no-sync pytest -q tests/acceptance/w2_hub/test_hub_native.py::test_hub_journey_and_duplicate_protection
uv run --no-sync pytest -q tests/acceptance/w2_hub/test_hub_native.py::test_browser_hub_entry_and_confirmation
uv run --no-sync pytest -q tests/acceptance/w2_hub/test_hub_native.py::test_gates_permissions_csrf_and_application_scope
uv run --no-sync pytest -q tests/acceptance/w2_hub/test_hub_native.py::test_strict_database
psql "$DATABASE_URL" -Atc 'SHOW server_version'
uv run --no-sync pytest -q tests/acceptance/w2_native tests/acceptance/w2_delivery tests/acceptance/w2_example tests/acceptance/w2_hub tests/admin_hub tests/billing
uv run --no-sync ruff check .
uv run --no-sync python manage.py makemigrations --check --dry-run
```

## Results (observed)

- **PostgreSQL version**: `SHOW server_version` → `18.6`. The disposable
  `postgres:18-alpine` container listens on the loopback port in the
  `DATABASE_URL` already present in the environment (the `psql` client is not
  installed on the host, so the query ran through `docker exec … psql`). No
  primary database and no `.env` were read.
- **Chromium**: `/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell`
  (also exported as `W2_CHROME_HEADLESS_SHELL`; `W2_STRICT_ACCEPTANCE=1`).
- **Developer tests** `tests/admin_hub/test_hub_native.py`: **14 passed**,
  0 skipped (15.24 s), on the disposable PostgreSQL.
- **Criterion 1** `test_hub_journey_and_duplicate_protection`: **1 passed**,
  0 skipped (5.43 s).
- **Criterion 2** `test_browser_hub_entry_and_confirmation`: **1 passed**,
  0 skipped (4.98 s); the Chromium subprocess exited zero (a non-zero exit
  fails the test through `check=True`).
- **Criterion 3** `test_gates_permissions_csrf_and_application_scope`:
  **1 passed**, 0 skipped (4.96 s).
- **Criterion 4** `test_strict_database`: **1 passed** (3.56 s); with the
  `SHOW server_version` above this proves Django ran on PostgreSQL 18.
- **Criterion 5** `tests/acceptance/w2_native tests/acceptance/w2_delivery
  tests/acceptance/w2_example tests/acceptance/w2_hub tests/admin_hub
  tests/billing`: **995 passed**, **0 failed**, **0 skipped** (222.09 s), on
  PostgreSQL with the strict flag and Chromium.
- **Criterion 6** `ruff check .`: `All checks passed!`;
  `python manage.py makemigrations --check --dry-run`: `No changes detected`.
  `git diff --name-only` / diff review: no migration, no settings or
  environment surface, no live mail, no external payment integration, no
  deployment or provider-retirement change; billing mutations still go through
  the existing services, and the direct staff URLs
  (`billing:native-preview|confirm|download|delivery`,
  `billing:native-parent-download`) are unchanged and still covered by the
  existing suites. `mypy apps/admin_hub apps/billing`: `Success: no issues
  found` (notes only, same as the baseline).

A previous full run of the same combined command (before the final
server-derived-redirect tidy-up) also reported 995 passed; the numbers above
are from the final code.

## Risks and limits

- The delivery sink is still the hardwired in-memory backend and the series is
  still an explicit `TEST-` series: nothing here authorises real sending,
  production issuance, deployment or rollout. Accountant/owner approval of the
  final invoice format and the DEC-1–8 records remain outside this slice.
- The Hub block is single-record by design; a club-wide native work queue is
  explicitly out of scope, as is batch issuance.
- The block's month list is derived at render time from the same eligibility
  function the writer uses. If a confirmation fails after the list was
  rendered (for example a concurrent change to the record), the writer's own
  refusal is shown, never a silently different invoice.
- The Hub templates contain no JavaScript; PDF download and delivery are plain
  links and POST forms, so they work with the existing staff CSP and without a
  browser round-trip to any provider.
