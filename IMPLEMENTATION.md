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

- `tests/billing/test_native_financial_register.py` (41 tests): bounds parsing
  and overflow/malformed refusal, receipt value-date/known-from-recording
  semantics, Riga event boundaries, linked reversal history, credit/void
  outstanding, cancel exclusion, opening/closing balances, quarantine
  separation/parsing/identifier-formula refusal/EUR-only, TEST/synthetic/EUR
  read-scope exclusion of linked rows, CSV columns and signed amounts, gate
  default-off, capability independence, private headers, one audit per
  download, invalid-range fail-closed, audit-failure blocking, the single
  `after_register_snapshot` call and a shared default as-of between the page
  form, its report and the export link.

No files under `tests/acceptance/` and no `ACCEPTANCE.md` were modified. The
frozen acceptance file was already present but uncommitted and is committed
unchanged with this slice.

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
uv run pytest -q tests/billing/test_native_financial_register.py   # 41 passed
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
# 15 passed, 0 failed/errors/skips.
# Observed warnings: WeasyPrint deprecation, missing local staticfiles dir, and
# a pytest-django teardown warning on the snapshot test (the acceptance test's
# writer thread leaves one idle session);
# acceptance allows varying warnings and requires no warnings to fail.

uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation
# D5 regression: 86 passed, 0 failed/errors/skips.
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
- The snapshot loads every evidence row known at `as_of` in order to keep
  opening/closing exact. That is fine at local TEST volume; live reporting
  should add bounded aggregation/indexes before accountant use.
- No provider, mail, queue, deployment or production action was performed.
