# W2 Hub and parent portal UAT fixes — implementation report

Local synthetic UAT polish only. No new settings, no migration, no provider
service changes, no batch issuance/scheduling, no real delivery, no credentials,
no production data, and no push/deployment.

## What changed

1. **Admin Hub billing page in native TEST mode.**
   - `apps/admin_hub/native.py::native_panel` now exposes
     `native_series_enabled`, true whenever a valid explicit `TEST-` series is
     configured. It is independent of the staff user's issuance capability,
     delivery capability, or whether a `BillingRecord` exists.
   - `templates/admin_hub/billing.html` renders the legacy Invoice Ninja card
     (badge, provider table or schedule preview, and provider push footer) only
     when `native_series_enabled` is false. With native mode on, staff never
     see the legacy card in this per-application view; the native invoice card
     owns step 6 once, with no duplicate step number. The global legacy queue
     and persisted provider rows are untouched.
2. **Parent portal native issued facts.**
   - `apps/billing/parent_portal.py::parent_native_deliveries` reads issued
     snapshot facts from `NativeInvoiceDocument`: `member_name`, currency,
     amount, covered month, issue date, and now due date. Live member/plan edits
     after issuance do not change the displayed card.
   - `templates/registrations/parent_portal.html` shows the invoice number,
     child, covered month, issue date, due date, amount, and currency together
     in the visible PDF-linked card, with the existing unverified payment-status
     copy. When native deliveries exist, the legacy "no invoices" empty state is
     suppressed. Legacy invoice rows, ownership checks, delivery-gate checks,
     and integrity/download behavior are unchanged.

## Files touched

Product code:
- `apps/admin_hub/native.py`
- `apps/billing/parent_portal.py`
- `templates/admin_hub/billing.html`
- `templates/registrations/parent_portal.html`

Developer unit tests:
- `tests/admin_hub/test_hub_native.py` — native-mode hides legacy card with
  preview, persisted provider row, no issuance capability, and no record;
  disabled series keeps the legacy preview/push card.
- `tests/billing/test_native_delivery.py` — portal native card uses issued
  snapshots after live name/currency changes, displays all required issued
  facts, keeps the PDF link and unverified copy, and omits the empty state and
  internal hash.

Documentation:
- `IMPLEMENTATION.md`

Frozen acceptance artifacts (pre-existing in the worktree, committed unchanged):
- `ACCEPTANCE.md`
- `tests/acceptance/w2_portal_polish/test_polish.py`

## Exact commands and observed results

Environment used:

```
export DATABASE_URL='postgresql://w2_polish:...@127.0.0.1:32775/w2_polish'
export UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv
export W2_STRICT_ACCEPTANCE=1
export W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell
```

Developer unit tests:

```
uv run --no-sync pytest -q tests/admin_hub/test_hub_native.py tests/billing/test_native_delivery.py
```

Observed: all passed on PostgreSQL; the three new tests were run first
(`3 passed, 60 deselected`).

Acceptance criteria:

```
uv run --no-sync pytest -q tests/acceptance/w2_portal_polish/test_polish.py::test_native_hub_preview_and_legacy_rows
uv run --no-sync pytest -q tests/acceptance/w2_portal_polish/test_polish.py::test_native_mode_without_issue_permission_or_record
uv run --no-sync pytest -q tests/acceptance/w2_portal_polish/test_polish.py::test_legacy_mode_preserves_preview_and_persisted_rows
uv run --no-sync pytest -q tests/acceptance/w2_portal_polish/test_polish.py::test_parent_issued_facts_visibility_and_ownership
uv run --no-sync pytest -q tests/acceptance/w2_portal_polish/test_polish.py::test_legacy_parent_rows_remain_visible
uv run --no-sync pytest -q tests/acceptance/w2_portal_polish/test_polish.py::test_postgresql_18
```

Observed: `6 passed` for the whole new acceptance module, no skips (real
Chromium subprocesses; PostgreSQL version from `SHOW server_version` was `18.6`).

Combined regression gate:

```
uv run --no-sync pytest -q tests/acceptance/w2_portal_polish tests/acceptance/w2_native tests/acceptance/w2_delivery tests/acceptance/w2_example tests/acceptance/w2_hub tests/admin_hub tests/billing tests/registrations
psql "$DATABASE_URL" -Atc 'SHOW server_version'
uv run --no-sync ruff check .
uv run --no-sync python manage.py makemigrations --check --dry-run
```

Observed:
- Combined regression: **2214 passed**, 0 failed, 0 skipped (337.82 s).
- `SHOW server_version`: **18.6**.
- `ruff check .`: **All checks passed!**
- `makemigrations --check --dry-run`: **No changes detected**.
