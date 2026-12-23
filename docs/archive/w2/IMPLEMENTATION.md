# W2 D6 — local TEST financial register and exports (implementation)

Status: implemented against the frozen `ACCEPTANCE.md` contract. Owner-approved
four local TEST reporting decisions only. No live reporting, bank data,
statement import, provider call, production action or deployment is enabled or
implied. Live DEC-6 accountant sign-off remains open.

Baseline: `ae668e0` (owner-accepted D5 LAN build). D5/D4 evidence, audit rows
and PDF bytes are untouched; the register is a read-only projection.

## What changed

New product modules

- `apps/billing/native_financial_register.py` — the whole D6 domain boundary:
  - gate/capability checks (`NATIVE_INVOICE_TEST_REGISTER_ENABLED`,
    `billing.view_native_financial_register`,
    `billing.export_native_financial_register`) for active staff only;
  - strict bounds parsing (`start`, `end` inclusive Riga dates; `as_of` an
    exact offset-aware inclusive instant) with controlled 400 refusals;
    malformed, out-of-range and unrepresentable values (e.g. `0001-01-01`
    opening underflow, `2026-02-30`, extreme offsets, `9999-12-31T23:59:59-14:00`)
    are refused as 400 rather than surfacing a 500;
  - a synthetic-only read scope: receipts must belong to a currently configured
    `NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES` key and be EUR; documents must
    carry a canonical `TEST-*` series (`native_corrections.is_test_document`)
    and be EUR; corrections, allocations and reversals are only included when
    their linked document/receipt is itself in scope, so no linked row can
    leak or tilt a balance for excluded evidence;
  - process-owned quarantine parsing (malformed fixture entries are dropped,
    never guessed). Identifiers must match `[A-Za-z0-9][A-Za-z0-9._:-]{0,254}`
    and currencies must be EUR, so a quarantine id can never inject a CSV/
    spreadsheet formula or carry free text;
  - `build_snapshot()` — reads every measure from one consistent database
    snapshot (PostgreSQL `REPEATABLE READ`, snapshot fixed before
    `after_register_snapshot()`), then projects immutable rows;
  - `compute_snapshot()` — pure projection (movements, opening/closing
    balances, totals) used by the page and the CSV;
  - `csv_bytes()` and `append_register_export_audit()`. The audit write is
    deliberately *not* the fail-safe `record_audit_event` helper: a failed
    audit raises, so no CSV is released.
- `apps/admin_hub/register_views.py` — two staff GET surfaces:
  `native-register` (private HTML report, no-store, totals only) and
  `native-register-export` (private CSV attachment, no-store, `nosniff`,
  exactly one durable redacted audit per served download). The page's export
  link always carries the *resolved* `start`, `end` and `as_of`, so a
  defaulted as-of cannot drift between the page and a later export click.

Touched product files

- `apps/admin_hub/urls.py` — new `admin_hub:native-register` and
  `admin_hub:native-register-export` routes under `/hub/registrs/`.
- `templates/admin_hub/native_register.html` — new read-only report page with
  the frozen `data-d6-total` / `data-value` total attributes.
- `templates/admin_hub/base_hub.html` + `apps/admin_hub/templatetags/hub_tags.py`
  — discoverable "Reģistrs" link shown only when the gate is open and the user
  holds the view capability.
- `apps/billing/models.py` + `apps/billing/migrations/0023_...` — the two new
  `NativePaymentReceipt` Meta permissions.
- `apps/core/models.py` + `apps/core/migrations/0018_...` — the
  `native_financial_register_exported` audit action choice.
- `fk_cesis_mms/settings.py`, `.env.example` — the register gate (default
  false) and the empty process-owned quarantine list.

New unit tests

- `tests/billing/test_native_financial_register.py` (50 tests): bounds parsing
  and overflow/malformed refusal, receipt value-date/known-from-recording
  semantics, Riga event boundaries, linked reversal history, credit/void
  outstanding, cancel exclusion, opening/closing balances, quarantine
  separation/parsing/identifier-formula refusal/EUR-only/malformed
  amount+timestamp resilience, TEST/synthetic/EUR read-scope exclusion of
  linked rows, CSV columns and signed amounts, gate default-off, capability
  independence, private headers, one audit per download, invalid-range
  fail-closed, audit-failure blocking, CSV-before-audit ordering, the single
  `after_register_snapshot` call, chronological sorting across mixed UTC
  offsets, the page/export shared default as-of anchored to the as-of Riga
  date, the explicit-start cutoff against the Riga as-of date, and audit
  redaction (actor FK retained, no username/email/IP/UA persisted).

No files under `tests/acceptance/` and no `ACCEPTANCE.md` were modified. The
frozen acceptance file was already present but uncommitted and is committed
unchanged with this slice.

## Security repair (post-candidate follow-up)

The supplemented frozen contract adds three security requirements; this
candidate implements them:

- **Audit identity and request redaction.** `append_register_export_audit`
  still stores `actor` (the FK) and only the validated period plus row count in
  `metadata`. It now always persists `actor_label=""`, `ip_address=None` and
  `user_agent=""`, and never reads `request.META`, the username, the email or
  any request text. Accountability survives through the FK alone.
- **Cutoff and default anchoring.** An explicit `start` later than the
  `as_of` Riga calendar date is refused on both endpoints (400, no CSV, no
  audit); `start` on that date is valid. Omitted `start`/`end` default to the
  as-of Riga month start and as-of Riga date respectively — never the wall
  clock. `start > end` is still refused first.
- **Release ordering.** The export renders the CSV bytes from the closed
  read-only snapshot *before* writing the audit, and only then builds the
  response. A failed audit therefore raises with no bytes released.

Additional hardening in the same follow-up: malformed quarantine amounts
(`NaN`, `Infinity`, `1e30`, `None`, objects) and timestamps (invalid days,
out-of-range offsets, non-strings) are dropped without a 500; movement rows
sort by the actual recorded instant so fixture timestamps with mixed UTC
offsets order chronologically rather than lexicographically. `recorded_at`
still renders as the original ISO value.

## Semantics (DEC-6 proposal, explicitly local TEST only)

Inclusive report window is `start … min(end, as_of in Europe/Riga)`. The window
end is also the movement-membership end so that CSV row sums always reconcile
with the `opening_balance`/`closing_balance` rows.

| Evidence | Effective date (period membership) | Known from (as-of gate) |
| --- | --- | --- |
| `NativePaymentReceipt` | bank `value_date` | `created_at` |
| `NativeInvoiceDocument` (invoice) | `created_at` date in Europe/Riga | `created_at` |
| `NativeInvoiceCorrection` credit/void | `created_at` date in Europe/Riga | `created_at` |
| `NativePaymentAllocation` | `created_at` date in Europe/Riga | `created_at` |
| `NativePaymentAllocationReversal` | `created_at` date in Europe/Riga | `created_at` |
| quarantine fixture | `recorded_at` date in Europe/Riga | `recorded_at` |

`cancel` corrections are excluded: they cancel an unissued scheduled
installment, so they are not a movement of the accepted ledger (no issued
document changes). Assumption to confirm with the accountant at live DEC-6.

Measures (EUR, two decimals, `ROUND_HALF_UP`):

- `receipts` = Σ receipt amounts (value date ≤ boundary).
- `allocations` = Σ allocations − Σ linked reversals (effective date ≤ boundary).
- `unallocated` = receipts − allocations.
- `outstanding` = Σ issued document amounts − credits − net allocations for that
  document; a voided document contributes zero. The issued document, its PDF
  and its hash are never rewritten.
- `quarantine` / `quarantine_count` = process-owned fixtures only, reported
  separately and never included in any ledger measure.

Opening = state through `start − 1 day`. Closing = state through the earlier of
`end` and the as-of Riga date. Page totals are closing values.

Minimum export format (CSV, UTF-8, comma separated, one row per movement):

`type,evidence_id,linked_id,effective_date,recorded_at,currency,amount`

Signed amounts: receipt/invoice/allocation positive; credit, void and
allocation reversal negative. `linked_id` is the original receipt (allocation),
the original allocation (reversal) or the original document (credit/void);
empty for receipt/invoice/quarantine. `evidence_id` is the durable row primary
key, scoped by `type`; balance rows use a measure name in `evidence_id` and
type `opening_balance`/`closing_balance`. No names, personal identifiers, bank
references, account numbers or free text are ever produced.

Capability assignment proposal: `billing.view_native_financial_register` for
staff who reconcile; `billing.export_native_financial_register` for staff who
extract data for the accountant. Export does not imply view and vice versa.

## Verification (actually run)

Static gates:

```
uv run ruff check .                     # All checks passed!
uv run ruff check tests/acceptance/w2_register  # All checks passed!
uv run mypy .                           # only 2 pre-existing errors in tests/admin_hub/test_hub_native.py (file unchanged since ae668e0)
DATABASE_URL=... uv run python manage.py makemigrations --check --dry-run  # No changes detected
DATABASE_URL=... uv run python manage.py check                            # no issues
```

Unit tests (project default SQLite):

```
uv run pytest -q tests/billing/test_native_financial_register.py   # 50 passed (SQLite)
DATABASE_URL=... uv run --python 3.14 pytest -q \
  tests/billing/test_native_financial_register.py                  # 50 passed (PostgreSQL 18.6)
uv run pytest -q tests/admin_hub tests/billing tests/core          # 1130 passed
uv run pytest -q tests/test_settings_env.py tests/deployment       # 72 passed
```

Acceptance (isolated disposable PostgreSQL 18.6 container on 127.0.0.1, never a
deployed database):

```
export DATABASE_URL="postgres://d6_fixture:d6_fixture@127.0.0.1:32782/d6_fixture"
export W2_STRICT_ACCEPTANCE=1
export W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell

uv run --python 3.14 pytest -q tests/acceptance/w2_register
# 19 passed, 1 failed. The single failure is
# test_omitted_dates_default_from_riga_as_of and is a frozen-test interaction,
# not a product failure: the d5 fixture logs its client in while
# django.utils.timezone.now is frozen at 2026-05-09, so the DB session row
# expires 2026-05-23; the test then freezes the clock at 2026-06-15, the
# session is expired, and staff_member_required returns 302 to
# /admin/login/?next=... The same behaviour reproduces on an untouched staff
# route with no D6 code involved. The product behaviour the test asserts is
# covered by the PostgreSQL unit test
# tests/billing/test_native_financial_register.py::test_omitted_dates_anchor_page_and_audit_to_as_of
# (page 200, context start=2026-05-01/end=2026-05-10, audit metadata equal).
# Suggested frozen-test fix (owner's call, not applied here): yield the d5
# fixture outside its frozen block, or freeze only the register request after a
# fresh login, or raise the session age for the fixture.

uv run --python 3.14 pytest -q \
  tests/acceptance/w2_register/test_register.py::test_export_audit_excludes_actor_and_request_details
# 2 passed
uv run --python 3.14 pytest -q \
  tests/acceptance/w2_register/test_register.py::test_explicit_start_checked_against_riga_as_of
# 2 passed
uv run --python 3.14 pytest -q \
  tests/acceptance/w2_register/test_register.py::test_omitted_dates_default_from_riga_as_of
# 1 failed (session expiry, see above)

# D5 regression was not rerun in this repair (independent gate, no D5 path
# touched); the prior candidate's run was 86 passed.
```

The isolated database used for the run was:

```
docker run -d --name mms-w2-d6-register-pg \
  -e POSTGRES_PASSWORD=d6_fixture -e POSTGRES_USER=d6_fixture -e POSTGRES_DB=d6_fixture \
  -p 127.0.0.1:32782:5432 postgres:18-alpine
```

## Risks and open items

- Live DEC-6 (accountant approval of format, columns, periods and capability
  assignments) remains open; nothing here is accounting policy.
- Quarantine has no HTTP writer and no statement parser (D7 is a later slice).
  The local demonstration is the process-owned settings fixture only.
- `cancel` corrections are out of the ledger projection by assumption (see
  above) and should be re-reviewed with the accountant.
- The register reports only evidence that is provably synthetic *now*: a
  receipt whose source was removed from `NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES`
  (or a document outside a `TEST-*` series, or any non-EUR row) stays stored but
  is not reported. Re-adding the source restores it; no evidence is mutated.
- The nightly D5/D6 sweeps still lack batch caps (pre-existing follow-up).
- The `REPEATABLE READ` snapshot guarantee applies on PostgreSQL only; when the
  code runs inside an already-open transaction (unit-test wrapping) it degrades
  to the caller's isolation. Request handling in production opens a fresh
  transaction, so the acceptance concurrency case holds.
- `test_omitted_dates_default_from_riga_as_of` is currently blocked by the
  frozen fixture's expired DB session (see Verification); the implementation
  behaviour is covered by an equivalent PostgreSQL unit test.
- The snapshot loads every evidence row known at `as_of` in order to keep
  opening/closing exact. That is fine at local TEST volume; live reporting
  should add bounded aggregation/indexes before accountant use.
- No provider, mail, queue, deployment or production action was performed.

# W2 D7 — local TEST Swedbank Latvia camt.053 statement import

Status: implemented against the frozen `ACCEPTANCE.md` contract (synthetic TEST
only). No live bank API, real account data, live DEC-6 policy, deployment or
production activation is enabled or implied. Raw statement bytes are never
persisted or logged.

## What changed

New product modules

- `apps/billing/native_statement_import.py` — bounded in-memory
  `camt.053.001.02` parser/profile, strict UTF-8/BOM encoding validation,
  DTD/entity rejection, configured synthetic source/account verification,
  booked debit ignoring, pending/unbooked file rejection, reversal and
  multi-transaction-detail quarantine, required matching `NtryRef`/`AcctSvcrRef`
  identity mapped to the existing D5 `fixture:` reference restriction,
  intra-file duplicate conflict quarantine, known-receipt conflict quarantine,
  advisory exact unique structured-reference suggestions (unpaid eligible TEST
  invoices only), signed expiring preview tokens with redacted state
  fingerprints, transaction-wide idempotent confirmation using shared D5
  receipt identity/uniqueness, durable quarantine rows, and the fail-closed
  redacted `append_statement_import_audit` seam.
- `apps/admin_hub/statement_import_views.py` — `admin_hub:native-statement-import`
  GET/POST surface. Every POST is Django CSRF protected; import capability is
  checked before reading `request.POST`/`request.FILES` in the view; bounded
  upload reads and temporary-upload cleanup run on every path; separate
  read/import/bank-details permissions; previews never expose bank details;
  bank-details viewers get the synthetic account with `no-store`.

Touched product files

- `apps/admin_hub/urls.py` — route `admin_hub:native-statement-import`.
- `templates/admin_hub/native_statement_import.html` — preview/confirm forms
  (both carry CSRF tokens), planned receipts, exact suggestions, quarantine
  reasons and durable quarantine visibility.
- `apps/billing/models.py` — `NativeStatementImport` (operation idempotency
  record), `NativeStatementQuarantine` (durable opaque-id quarantine evidence)
  and the three D7 TEST permissions.
- `apps/billing/native_financial_register.py` — D6 register/export include
  durable quarantine evidence, preserving existing reporting semantics; only
  EUR quarantine values are reported.
- `apps/core/models.py` — `NATIVE_STATEMENT_IMPORTED` audit action.
- `fk_cesis_mms/settings.py` — default-off
  `NATIVE_INVOICE_TEST_STATEMENT_IMPORT_ENABLED` and empty
  `NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS`.
- Migrations: `apps/billing/migrations/0024_nativestatementimport_nativestatementquarantine.py`,
  `apps/core/migrations/0019_alter_auditevent_action.py`.

New unit tests

- `tests/billing/test_native_statement_import.py` (19 tests): preview
  read-only/confirm idempotency, view form/confirm, rejected files,
  mixed-account rejection, quarantine identity/amount/conflict and D6
  reconciliation/as-of, known conflict/missing ID/debit, reversal and multiple
  details, exact/eligible/ambiguous/paid suggestions, manual overlap and stale
  preview, expiry/tamper/size limits, audit failure rollback and retry,
  separate permissions/gate/bank details, strict UTF-8/encoding rejections,
  non-EUR quarantine excluded from D6 EUR totals, capability checked before
  POST parsing.

## Verification commands and observed results

Run with isolated PostgreSQL 18, `W2_STRICT_ACCEPTANCE=1` and
`W2_CHROME_HEADLESS_SHELL` pointing at Chromium headless shell.

- `uv run --python 3.14 pytest -q tests/billing/test_native_statement_import.py`
  → **19 passed**.
- `uv run --python 3.14 pytest -q tests/billing/test_native_financial_register.py`
  → **52 passed**.
- `uv run --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py::test_upload_size_csrf_and_retention`
  → **1 passed**.
- `uv run --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py`
  → **30 passed** (frozen D7 suite; PostgreSQL 18 + headless Chromium).
- `uv run --python 3.14 ruff check .` → **All checks passed!**
- `uv run --python 3.14 mypy apps/billing/native_statement_import.py apps/admin_hub/statement_import_views.py apps/billing/native_financial_register.py apps/billing/models.py apps/core/models.py`
  → **Success: no issues found**.
- `uv run --python 3.14 python manage.py makemigrations --check --dry-run`
  → **No changes detected**.
- D5/D6 acceptance regression command to run independently:
  `uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation tests/acceptance/w2_register`
  (earlier run during development: 106 passed; lead runs final independent
  D5/D6 and full-suite checks after this candidate).

# W2 D7 review repair (candidate 506d170 review)

Repair for the frozen supplemental review regressions in commit `029c946` and
the security/review logs:

- POST pre-parse boundary: a narrowly CSRF-exempt outer dispatch checks the D7
  gate and `import_native_statement` capability, then the total
  `Content-Length` (1 MiB multipart request cap including overhead), before any
  Django multipart parsing. Every authorized POST then installs a bounded
  memory-only upload handler and calls the CSRF-protected inner dispatcher.
  Both preview and confirm forms carry CSRF tokens; unauthorized/oversized
  requests never reach `MultiPartParser.parse` or the temporary upload handler.
- Preview confidentiality: preview tokens are Fernet-encrypted (authenticated
  confidential tokens derived from `SECRET_KEY`), preserving actor binding,
  expiry, integrity, stale-state fingerprints and operation idempotency.
  Raw/malformed identifiers are never displayed, stored in quarantine or
  placed in decoded tokens; untrusted quarantine rows use deterministic opaque
  `quarantine-<key-prefix>` display references. Valid synthetic `fixture:`
  identities remain visible where trusted.
- Durable quarantine deduplication: added unique `dedup_key` (migration
  `billing/0025`) derived deterministically from trusted identity or, for
  missing IDs, the stable file digest plus row index. Fresh previews, replays
  and concurrent confirmations reuse existing rows without updating them while
  distinct bad rows in the same file remain distinct.
- Present invalid `ValDt` is quarantined as an invalid date instead of falling
  back to a valid `BookgDt`.
- Added discoverable Admin Hub navigation link gated by the same D7 boundary
  and permissions.
- Preview/confirm unexpected failures return a generic redacted `no-store` 500
  after service transaction rollback; unexpected errors are not swallowed
  inside atomic writes.
- Unit coverage extended to 23 tests in `tests/billing/test_native_statement_import.py`.

Verification on the repair candidate (isolated PostgreSQL 18 + headless Chromium):

- `uv run --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_security_supplement.py` → **5 passed**.
- `uv run --python 3.14 pytest -q tests/acceptance/w2_statement_import` → **35 passed**.
- `uv run --python 3.14 pytest -q tests/billing/test_native_statement_import.py` → **23 passed**.
- `uv run --python 3.14 ruff check .` → **All checks passed!**
- `uv run --python 3.14 mypy apps/billing/native_statement_import.py apps/admin_hub/statement_import_views.py apps/admin_hub/templatetags/hub_tags.py apps/billing/models.py` → **Success: no issues found**.
- `uv run --python 3.14 python manage.py makemigrations --check --dry-run` → **No changes detected**.

# W2 D7 second review repair (candidate e26dbde security follow-up)

Scoped repair for the confidentiality findings:

- Extended the generic redacted `no-store` 500 error boundary across the whole
  preview/confirm view path, including successful-parse `_base_context()`
  construction and template rendering/redirect work as well as parser
  exceptions and the outer protected dispatcher. Unexpected errors no longer
  propagate under `DEBUG`, so raw XML and exception strings cannot appear in
  Django technical error pages or logs; service transaction failures still
  roll back before the view catches them.
- Tightened D7 `fixture:` reference validation: ordinary synthetic fixture
  IDs remain unchanged for D5 overlap, but IBAN/account-like suffixes (including
  configured or alternate credible synthetic IBANs and long digit account-like
  strings) are rejected for both matching identities and disclosed/persisted
  references. Such entries are quarantined with opaque references and never
  copied into views, receipts, tokens or durable evidence.
- Added focused unit coverage for fixture-prefixed IBAN-like identities and
  DEBUG context-failure redaction (now 26 unit tests).

Final verification on this repair candidate (isolated PostgreSQL 18 + headless
Chromium):

- Focused new acceptance regressions (`debug_downstream` and
  `fixture_prefixed`) → **3 passed**.
- Full D7 acceptance suite (`tests/acceptance/w2_statement_import`) → **38 passed**.
- `tests/billing/test_native_statement_import.py` → **26 passed**.
- Focused `ruff check` and migration check are recorded in the final report.
