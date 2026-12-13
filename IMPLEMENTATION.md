# W2 native invoice issuance — implementation report

One vertical staff workflow in `apps/billing`: select one confirmed, eligible
monthly installment from a `BillingRecord`, preview it (read-only), confirm once
(POST, CSRF, permissioned, idempotent) and retrieve one private, immutable,
numbered PDF. Local/test only: no provider call, mail, queue dispatch, payment
or portal change, and no live issuance.

The owner-approved 2026-12-13 revision-3 synthetic sample remains the layout
baseline. Its contract (`tests/acceptance/w2_example`, `approved_snapshot()`,
the sample template) is untouched. Legal series and VAT wording stay open for
live activation; this slice only runs under an explicit `TEST-` series.

## Review-finding resolution

1. **Canonical bytes in the evidence row.** `NativeInvoiceDocument.pdf_bytes`
   is a private `BinaryField`. The number counter, the evidence row (with the
   PDF bytes and SHA-256) and the issuance audit commit in one
   `transaction.atomic()` under a `select_for_update()` lock on the billing
   record; the audit is written through the existing
   `apps.core.audit.record_audit_event` helper inside that transaction and
   issuance aborts if the helper returns `None`. The task-only private
   `FileField` migration was replaced (not deployed). Downloads stream from the
   row through the gated no-store endpoint and verify the stored SHA-256; an
   access audit is required (unaudited access fails closed).
2. **Access and series.** Direct endpoints require an authenticated, active,
   `is_staff` user holding `billing.issue_native_invoice`
   (`native_issuance.user_can_issue`); anonymous gets the admin login redirect,
   everyone else 404. The billing-record native panel is the only admin
   shortcut and it is rendered only for authorized staff (see the security
   repair below). `NATIVE_INVOICE_SERIES` must match `TEST-…`; blank,
   malformed or legal-looking values (for example `MMS-2026`) fail closed. Every
   page of the native PDF states the test series and `NAV IZRAKSTĪTS RĒĶINS`.
3. **Selection.** Pending issuance is limited to at most the next Riga calendar
   month (past/current/next allowed, far future rejected). Materialized
   `BillingInvoice` rows win over derivation: stored amounts and the stored
   `covered_month` when that field exists, otherwise the prior-schema due month;
   cancelled rows and rows with an external id/status or send timestamp are
   excluded, as are duplicate/unparseable months. With no rows, the existing
   `derive_installment_schedule` runs and a genuine zero-value installment
   stays eligible. No provider migration, query or production access.
4. **Tests.** Focused regressions cover outer rollback, failed issuance audit,
   non-staff account holding the permission, far-future month, prior-schema
   materialized obligations (stored amount/due month, remote/cancelled
   exclusion, zero), default-off and non-`TEST-` series, child-ID rendering and
   snapshot privacy, blank child ID, and audit-failure download blocking.

### Security repair after the Terra review

The generic `NativeInvoiceDocument` admin registration was removed entirely.
Nothing in Django admin now renders an evidence detail, so an ordinary
`view_nativeinvoicedocument` permission cannot disclose
`member_personal_id`, and the PDF bytes are likewise never reachable through a
generic admin view. The W2 workflow uses only the existing
`BillingRecord` native shortcuts plus the permissioned, audited native
preview/confirm/download endpoints (which are the only way to retrieve the
private PDF). Regression tests prove that a staff user with only the ordinary
view permission gets 404 for the evidence changelist/detail and for the native
endpoints, while an active staff user holding `billing.issue_native_invoice`
can preview, confirm and download the audited PDF (with both audit events
recorded).

### Compatibility and robustness fixes after the independent test report

- **Covered-month WIP value.** The existing WIP stores `covered_month` as a
  `DateField`, so the raw value is a `date`; `str()` produced `2026-05-01`,
  failed the `YYYY-MM` check and silently dropped the installment. The
  materialized path now normalizes a `date` to `YYYY-MM` (coverage still wins
  when it differs from the due month) and keeps the prior-schema due-month
  fallback for absent/NULL values. Stored amounts and the cancelled/remote
  status filtering are unchanged. A fast regression exercises a coverage month
  (May) whose due month is June, plus NULL/empty fallbacks, without touching
  the primary checkout or frozen tests.
- **Issued PDF reachability.** The BillingRecord native panel now lists every
  issued document even when its stored obligation is later cancelled or
  updated externally (and even while the series is disabled). Those rows link
  to the same permissioned, audited download endpoint; pending previews only
  appear while a TEST series is configured and the record is a confirmed
  monthly record.
- **Series authority.** `issue_native_invoice()` itself requires
  `series == configured_series()` and a configured `TEST-` series; a direct
  caller cannot bypass configuration with a legal-looking value. The view maps
  a service-level rejection to 404.
- **Guardian name width.** `NativeInvoiceDocument.guardian_name` is a
  `TextField` (the combined guardian display name can exceed 255 characters);
  the not-yet-shipped `0017` migration carries the same field type. Its
  baseline dependency remains `0015`.

The preview token now signs only `{record, month, state_hash}`: the SHA-256 of
the complete preview state. No names or personal IDs are readable in the token;
the member personal ID is part of the printed snapshot (when the synthetic
member has one), is stored on the evidence row, and is never logged or placed
in audit metadata. The guardian personal ID is never printed, stored or logged.
Optional blank fixture IDs still render nothing.

## Migration lineage

The owner-approved schema-only patch (`covered-month.patch`, SHA-256
`5b131e11e98ffc334d34232efc01da7243dcf8a42c4c9d1565856c2e5bf2d071`) is applied
verbatim: `apps/billing/migrations/0016_billinginvoice_covered_month.py` adds a
nullable `covered_month` DateField and backfills every pre-existing installment
from its original due month, preserving stored amounts and the owner's
migration semantics. It is an app schema/backfill change, not an Invoice Ninja
data migration.

`apps/billing/migrations/0017_native_issuance.py` now depends directly on
`0016` and creates `NativeInvoiceSequence` and `NativeInvoiceDocument`. Do not
re-add `BillingInvoice.covered_month`; `_materialized_obligations` reads the
stored DateField (normalized to `YYYY-MM`) and falls back to the due month only
for legacy/NULL rows.

`apps/core/migrations/0014_native_invoice_audit_events.py` adds the
`native_invoice_issued` / `native_invoice_downloaded` audit actions.

All other primary WIP remains outside these commits; no primary checkout or
`dev` change was made.

## Files touched

Product code:

- `apps/billing/native_issuance.py` — selection, dates, preview state hash,
  rendering boundary (`render_pdf`), atomic issuance, numbering, audit.
- `apps/billing/native_views.py` — preview / confirm / download views and the
  shared authorization gate.
- `apps/billing/urls.py` + `fk_cesis_mms/urls.py` — `billing:native-preview`,
  `billing:native-confirm`, `billing:native-download`.
- `apps/billing/models.py` — `NativeInvoiceSequence`, `NativeInvoiceDocument`
  (immutable evidence, in-row PDF bytes, `issue_native_invoice` permission).
- `apps/billing/migrations/0016_billinginvoice_covered_month.py` — the
  owner's schema/backfill patch, applied verbatim.
- `apps/billing/migrations/0017_native_issuance.py`.
- `apps/billing/admin.py` — permission-gated read-only native installment
  panel on the billing record (no generic evidence admin registration).
- `apps/core/models.py` + `apps/core/migrations/0014_native_invoice_audit_events.py`
  — two audit actions.
- `fk_cesis_mms/settings.py`, `.env.example` — `NATIVE_INVOICE_SERIES` (blank
  by default; TEST- only).
- `templates/billing/native_invoice.html` — native PDF layout (sample
  structure, explicit test/non-issued marking, optional child ID).
- `templates/billing/native_preview.html` — staff preview + confirmation form.
- `.github/workflows/ci.yml` — dedicated pinned Playwright Chrome Headless
  Shell step (deterministic `RUNNER_TEMP` path, exported
  `W2_CHROME_HEADLESS_SHELL` / `W2_STRICT_ACCEPTANCE`); test commands unchanged.

Tests:

- `tests/billing/test_native_issuance.py` — 49 developer tests (including the
  admin-exposure, audited-retrieval, covered-month WIP and reachability
  regressions).

`ACCEPTANCE.md` and `tests/acceptance/` were not modified by this
implementation (frozen inputs). Integration acceptance is frozen at commit
`e791bf8` by the acceptance owner; current digests are
`09403125cc72235661078de287c8194fc064c302fd171f637f3dcf779c1d914e` for
`tests/acceptance/w2_native/test_native_issuance.py` and
`9a8bcb7c9848d8ae02232f887fa5dcaf6afc15657faa477052d1bcf5eea25380` for
`ACCEPTANCE.md` (the earlier `02ab191` lint-only commit is historical).
`TEST-REPORT.md` was left untouched.

## Commands and results (PostgreSQL 18, inherited `DATABASE_URL`)

Focused developer tests:

```
TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 \
UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv \
uv run --no-sync pytest -q tests/billing/test_native_issuance.py
# 49 passed
```

Native acceptance (includes the real-PostgreSQL parallel confirmation):

```
TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 \
UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv \
uv run --no-sync pytest -q tests/acceptance/w2_native
# 13 passed
```

Post-repair focused run of both native suites (PostgreSQL 18):

```
# 62 passed (49 developer + 13 acceptance, incl. parallel confirmation)
```

Strict integration acceptance (PostgreSQL 18, pinned local Chrome Headless
Shell, `W2_STRICT_ACCEPTANCE=1`, zero skips):

```
W2_STRICT_ACCEPTANCE=1 TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 \
UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv \
uv run --no-sync pytest -q tests/acceptance/w2_native
# 15 passed (includes migration_chain_and_legacy_backfill and
# stored_covered_month_and_amount_survive_different_due_month)
```

Billing domain on the integrated schema:

```
TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 \
UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv \
uv run --no-sync pytest -q tests/billing
# 420 passed
```

Approved sample contract (unchanged):

```
PYTHONDONTWRITEBYTECODE=1 \
UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv \
uv run --no-sync pytest -q tests/acceptance/w2_example
# 21 passed
```

Combined focused run and surrounding apps (previous round, before the security
repair; the two added regressions are covered by the post-repair run above):

```
TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 \
UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv \
uv run --no-sync pytest -q tests/billing tests/core tests/acceptance/w2_example
# 503 passed
```

Static and migration checks:

```
UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv \
  uv run --no-sync ruff check apps/billing apps/core tests/billing fk_cesis_mms
# All checks passed!

UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv \
  uv run --no-sync python manage.py makemigrations --check --dry-run
# No changes detected

UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv \
  uv run --no-sync mypy apps/billing apps/core tests/billing
# Success: no issues found
```

## Notes and limits

- Repository-root `ruff check .` is clean. The earlier single `F401` lived in
  the frozen acceptance test and was removed by the acceptance owner's
  lint-only commit `02ab191`; this implementation did not touch that file.
- The broad fast lane was run once before these fixes (3559 passed, 9 skipped;
  only the PostgreSQL-only acceptance test failed on SQLite as designed). It was
  not re-run after the review fixes; the focused native, billing, core and
  sample suites above were.
- Integration applied only the owner's schema/backfill patch and linked
  `0017` to `0016`; all other primary WIP was left untouched. CI keeps its
  existing test commands and coverage; the new step only installs the pinned
  browser and exports the W2 selector/strict env.
- No broad test run, billing-provider egress, live issuance, delivery,
  deployment, merge, push or primary checkout change was performed.
