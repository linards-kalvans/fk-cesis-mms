# W2 D2 — staff-confirmed native TEST batch issuance (implementation report)

Local synthetic/TEST-only increment. No new scheduler, batch sending, legal
numbering, real mail, payment reconciliation, Invoice Ninja change, provider
migration, schema change or migration. `ACCEPTANCE.md` and
`tests/acceptance/w2_batch/test_batch.py` are unchanged.

## What changed

### Product code

1. **`apps/billing/native_batch.py` (new) — the batch service.**
   - `build_preview(month, record_ids, series)` is read-only. For each selected
     record it first looks up the existing document for that covered month and,
     when one exists, describes the row from the **immutable evidence snapshot**
     (`document_facts`: member/guardian names, season, amount, currency, issue
     date, due date, number). Only rows without evidence are resolved through the
     existing `native_issuance.build_state` (the same eligibility, covered-month
     and amount rules the single writer validates). Totals are kept **per
     currency** (`CurrencyTotal`), never summed across currencies.
   - `sign_preview` / `load_preview` sign a versioned token carrying only record
     ids, per-row state hashes, the month and the series — no names or personal
     ids. `load_preview` revalidates structure, hash shape and id range.
   - `confirm_batch` revalidates each row (evidence first, then the previewed
     state hash) and delegates the write to
     `native_issuance.issue_native_invoice`. Outcomes are `issued`,
     `already_issued`, `stale`, `skipped`, `failed`. A row whose document exists
     is reported from the document snapshot before any live state is derived; a
     changed/now-ineligible live record therefore never rewrites issued evidence.
     The writer stays the race authority: its duplicate path
     (`created=False`) is also reported from the returned document snapshot.
     Stale is only reported for **unissued** changed rows.
   - Rows are isolated: one failure never aborts the batch or consumes a number
     (the writer's transaction rolls back). Unexpected failures are logged as a
     fixed classification with only the record id — no exception text and no
     traceback (the renderer's input carries names/identity data).
   - `parse_record_ids` accepts ASCII digits only and bounds the value to the
     positive 64-bit range; malformed input raises `InvalidSelection` so the
     view flags it instead of failing on a query/overflow.
2. **`apps/admin_hub/native_views.py` — Hub batch routes.**
   - `native_batch_preview` (GET): unparameterized → selection form; parameterized
     → read-only preview + signed confirmation form; partial/invalid selection
     and invalid month → the selection form with an error (400 for rejected
     input). Selector rows are loaded **only** when the selection form renders,
     so an explicit preview does not load every billing record.
   - `native_batch_confirm` (POST): CSRF-protected, `staff_member_required`,
     `_require_issue`, explicit TEST series required. Only the signed token
     selects rows (posted `records`/`month` are ignored). A changed configured
     series invalidates the batch (409). Renders one result row per selection row.
   - Both responses are `Cache-Control: no-store`.
3. **`apps/admin_hub/urls.py`** — `admin_hub:native-batch-preview` and
   `admin_hub:native-batch-confirm` (`/hub/rekini/partija/...`).
4. **`apps/admin_hub/views.py` + `templates/admin_hub/invoices.html`** — the Hub
   invoice queue links to the preview when the staff user holds
   `billing.issue_native_invoice` **and** a valid TEST series is configured.
5. **`templates/admin_hub/native_batch_preview.html` (new)** — selection form
   (month control + `records` checkboxes; draft rows disabled; **no CSRF field in
   the GET form**) and preview table (per-row facts/status/reason, per-currency
   totals, CSRF-protected POST confirmation with the signed token).
6. **`templates/admin_hub/native_batch_result.html` (new)** — per-row result:
   child, guardian, status (issued / already issued / stale / skipped / failed),
   stored amount, due date, number + download, and explanation.

### Developer unit tests

`tests/admin_hub/test_hub_native_batch.py` (new, 14 tests):
selection form (month, enabled/disabled checkboxes, no CSRF in GET);
preview facts/total and zero writes; confirmation issues once per row with
issuance audits and no delivery attempt; replay reuses documents and reports
`already`; immutable-evidence preview/replay after live changes and
ineligibility; per-currency totals; stale-before-issue; render-failure isolation
and safe retry; permission/CSRF/disabled-series gates; tampered token and
invalid month; malformed (Arabic-Indic and out-of-range) ids rejected without a
crash; posted selection ignored; redacted failure log; no provider/mail/queue
boundary.

### Documentation

`docs/superpowers/plans/2026-12-14-w2-native-batch-issuance.md` (plan/scope) and
this report.

## Files touched

Product code:
- `apps/billing/native_batch.py` (new)
- `apps/admin_hub/native_views.py`
- `apps/admin_hub/urls.py`
- `apps/admin_hub/views.py`
- `templates/admin_hub/native_batch_preview.html` (new)
- `templates/admin_hub/native_batch_result.html` (new)
- `templates/admin_hub/invoices.html`

Developer tests:
- `tests/admin_hub/test_hub_native_batch.py` (new)

Docs:
- `docs/superpowers/plans/2026-12-14-w2-native-batch-issuance.md` (new)
- `IMPLEMENTATION.md`

Frozen artifacts (unchanged, committed as received):
- `ACCEPTANCE.md`
- `tests/acceptance/w2_batch/test_batch.py`

## Exact commands and observed results

Environment (`W2_STRICT_ACCEPTANCE=1`, disposable PostgreSQL 18.6, real headless
Chromium, shared project venv):

```bash
export DATABASE_URL='postgresql://w2_batch:w2_batch_disposable@127.0.0.1:32776/w2_batch'
export W2_STRICT_ACCEPTANCE=1
export UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv
export W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell
```

Focused developer unit tests:

```bash
uv run --no-sync pytest -q tests/admin_hub/test_hub_native_batch.py
```
Observed: `14 passed`.

Focused regression of the existing individual/delivery/issuance surfaces:

```bash
uv run --no-sync pytest -q tests/admin_hub/test_hub_native.py \
  tests/admin_hub/test_hub_native_batch.py \
  tests/billing/test_native_issuance.py tests/billing/test_native_delivery.py
```
Observed: `126 passed`.

Frozen acceptance (whole module):

```bash
uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py
```
Observed: `7 passed`.

Frozen acceptance, per criterion:

```bash
uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_preview_confirm_replay_browser_and_no_egress      # 1 passed
uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_permission_csrf_and_series                          # 1 passed
uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_stale_and_failure_recovery                         # 1 passed
uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_concurrent_individual_and_batch_postgresql          # 1 passed
uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_browser_submits_selection_and_confirmation           # 1 passed
uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_baseline_hub_entry_authenticated                    # 1 passed
uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_browser_baseline_authenticated_and_csrf             # 1 passed
psql "$DATABASE_URL" -Atc 'SHOW server_version'                                                                             # 18.6
```
No skips in any run. The Chromium subprocesses ran with `check=True`.

Existing individual / synthetic delivery / Hub / portal acceptance:

```bash
uv run --no-sync pytest -q tests/acceptance/w2_native tests/acceptance/w2_delivery \
  tests/acceptance/w2_hub tests/acceptance/w2_portal_polish
```
Observed: `32 passed`.

Quality:

```bash
uv run --no-sync ruff check .                              # All checks passed!
uv run --no-sync python manage.py makemigrations --check --dry-run   # No changes detected
```

`uv run --no-sync mypy .` reports **two pre-existing** errors in the untouched
`tests/admin_hub/test_hub_native.py` (`url()` helper returns `Any`); the new and
changed files are clean. They predate this task and were left untouched.

## Risks / limits

- The batch is issuance only. Nothing is delivered, emailed, queued or pushed;
  provider and payment state are untouched. Synthetic delivery stays the
  separate individual staff action.
- The result page is rendered directly on the confirmation POST (the accepted
  "returns … a per-row result" contract). Replaying is idempotent, so a refresh
  re-posts safely and reports `already issued`.
- The signed token uses Django's signing key (`SECRET_KEY`) and the shared
  24-hour preview age; an expired token is rejected with 400 and must be
  re-previewed.
- Selector rows list every billing record; selectability is the month-independent
  capability (confirmed + installments) because the month is chosen in the same
  form. Per-month exclusions are explained in the preview.
- Disposable synthetic PostgreSQL 18.6 and Chromium were used only. No primary
  database, production access, deployment, credentials, commit to another
  branch, or frozen-test change.

## Next action

Independent acceptance/verdict on this worktree: run the frozen
`tests/acceptance/w2_batch` module plus the existing W2 suites on disposable
PostgreSQL 18 and record `VERDICT.md`. Then the lead decides local integration.

## Follow-up: review finding (row that became unavailable after preview)

Independent review approved `9496104` and noted one minor UX gap: a row that
the signed preview listed as issuable (non-empty state hash) but that is
ineligible or missing at confirmation was reported as skipped. It is now
reported as **stale** with its reason (ineligibility code, or "Ieraksts nav
atrasts" when the record disappeared). Rows the preview already excluded
(empty hash) and that are still excluded remain **skipped**. Existing-document-
first handling and the exact eligibility rules are unchanged. The same mapping
covers the writer's post-revalidation `IneligibleInstallment` /
`DoesNotExist` race results.

Changed files: `apps/billing/native_batch.py`,
`tests/admin_hub/test_hub_native_batch.py` (5 new focused tests: stale after
becoming ineligible, stale after disappearing, excluded-stays-skipped
contrast, writer ineligibility race + safe retry, and the result page PDF
download link including replay), this report.

Focused verification on disposable PostgreSQL 18.6 `w2_batch_lead`:

```bash
export DATABASE_URL='postgresql://w2_batch:w2_batch_disposable@127.0.0.1:32776/w2_batch_lead'
export UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv
uv run --no-sync pytest -q tests/admin_hub/test_hub_native_batch.py   # 19 passed
UNSET/changed: W2_STRICT_ACCEPTANCE=1 + W2_CHROME_HEADLESS_SHELL=...
uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py    # 7 passed
uv run --no-sync ruff check .                                         # All checks passed!
uv run --no-sync python manage.py makemigrations --check --dry-run    # No changes detected
```

`TEST-REPORT.md` and the frozen acceptance artifacts were not touched.
