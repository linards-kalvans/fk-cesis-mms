# W2 native TEST batch — test verification report

Independent test execution for worktree `w2-native-invoice-batch` at `989c135`
(`fix(w2): report post-preview ineligible rows as stale`), with frozen acceptance
inputs unchanged. All documented unit and acceptance suites pass with zero
failures and zero skips. No product or test mutation was made; this report is
the only file written.

## Environment

- `DATABASE_URL=postgresql://w2_batch:w2_batch_disposable@127.0.0.1:32776/w2_batch`
  (disposable PostgreSQL 18.6, not the primary database; no local `.env`)
- `W2_STRICT_ACCEPTANCE=1`
- `W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell`
- `UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv`
- Server version command `psql "$DATABASE_URL" -Atc 'SHOW server_version'` → `18.6`

## Acceptance criteria commands

All commands were run sequentially from the repository root with
`uv run --no-sync`.

### 1. Preview, confirmation and replay

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_preview_confirm_replay_browser_and_no_egress
.                                                                        [100%]
1 passed, 2 warnings in 6.36s
```

**PASS — 1 passed, 0 failed, 0 skipped.** Chromium subprocess uses `check=True`.

### 2. Authorization and configuration

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_permission_csrf_and_series
.                                                                        [100%]
1 passed, 2 warnings in 4.08s
```

**PASS — 1 passed, 0 failed, 0 skipped.**

### 3. Stale and failed rows recover safely

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_stale_and_failure_recovery
.                                                                        [100%]
1 passed, 2 warnings in 5.03s
```

**PASS — 1 passed, 0 failed, 0 skipped.**

### 4. Concurrent individual issuance

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_concurrent_individual_and_batch_postgresql
.                                                                        [100%]
1 passed, 2 warnings in 4.53s
```

**PASS — 1 passed, 0 failed, 0 skipped.** `psql "$DATABASE_URL" -Atc 'SHOW
server_version'` returned `18.6`.

### 5. Existing individual, synthetic delivery and owner privacy

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_native tests/acceptance/w2_delivery tests/acceptance/w2_hub tests/acceptance/w2_portal_polish
................................                                         [100%]
32 passed, 30 warnings in 36.84s
```

**PASS — 32 passed, 0 failed, 0 skipped.**

Whole frozen batch module also run:

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py
.......                                                                  [100%]
7 passed, 7 warnings in 13.71s
```

### 6. Quality and scope

```text
$ uv run --no-sync ruff check .
All checks passed!
```

```text
$ uv run --no-sync python manage.py makemigrations --check --dry-run
No changes detected
```

Frozen inputs unchanged after freeze commit `297b4de` (no commits touching
`ACCEPTANCE.md`, `BRIEF.md`, or `tests/acceptance/w2_batch/test_batch.py` after
freeze). Scope diff review found only the documented batch product files,
templates, tests, plan and report; no scheduler, delivery, mail, provider,
Invoice Ninja or payment-reconciliation changes:

```text
$ git diff --name-status de07126..HEAD
M ACCEPTANCE.md
M IMPLEMENTATION.md
M apps/admin_hub/native_views.py
M apps/admin_hub/urls.py
M apps/admin_hub/views.py
A apps/billing/native_batch.py
A docs/superpowers/plans/2026-12-14-w2-native-batch-issuance.md
M templates/admin_hub/invoices.html
A templates/admin_hub/native_batch_preview.html
A templates/admin_hub/native_batch_result.html
A tests/acceptance/w2_batch/test_batch.py
A tests/admin_hub/test_hub_native_batch.py
```

### 7. Real browser form journey

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_browser_submits_selection_and_confirmation
.                                                                        [100%]
1 passed, 2 warnings in 6.59s
```

**PASS — 1 passed, 0 failed, 0 skipped.**

### 8. Baseline authentication

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_baseline_hub_entry_authenticated
.                                                                        [100%]
1 passed, 2 warnings in 4.08s
```

**PASS — 1 passed, 0 failed, 0 skipped.**

### 9. Browser harness baseline and CSRF

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_browser_baseline_authenticated_and_csrf
.                                                                        [100%]
1 passed, 2 warnings in 4.91s
```

**PASS — 1 passed, 0 failed, 0 skipped.**

## Documented developer unit and regression commands

```text
$ uv run --no-sync pytest -q tests/admin_hub/test_hub_native_batch.py
..............                                                           [100%]
14 passed, 15 warnings in 15.42s
```

```text
$ uv run --no-sync pytest -q tests/admin_hub/test_hub_native.py tests/admin_hub/test_hub_native_batch.py tests/billing/test_native_issuance.py tests/billing/test_native_delivery.py
........................................................................ [ 57%]
......................................................                   [100%]
126 passed, 85 warnings in 71.91s (0:01:11)
```

## Full repository suite (unit + acceptance)

```text
$ uv run --no-sync pytest -q
4003 passed, 1725 warnings in 504.39s (0:08:24)
```

**PASS — 4003 passed, 0 failed, 0 skipped.**

## Type-check observation (documented in IMPLEMENTATION.md, not an acceptance gate)

```text
$ uv run --no-sync mypy .
tests/admin_hub/test_hub_native.py:65: error: Returning Any from function declared to return "str"  [no-any-return]
tests/admin_hub/test_hub_native.py:69: error: Returning Any from function declared to return "str"  [no-any-return]
Found 2 errors in 1 file (checked 581 source files)
Exit code: 1
```

These are the two pre-existing errors reported in `IMPLEMENTATION.md` in the
untouched `tests/admin_hub/test_hub_native.py`; no new/changed file errors.

## Harness sequencing incident (not a product defect)

I initially launched criteria 1 and 2 concurrently against the same disposable
database; Django test-database creation collided. I waited for the first process,
dropped the leftover test database if any (none remained), and reran criterion 2
exactly as documented above (pass). The failed concurrent command produced:

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_permission_csrf_and_series
E                                                                        [100%]
==================================== ERRORS ====================================
______________ ERROR at setup of test_permission_csrf_and_series _______________
...
E           django.db.utils.IntegrityError: duplicate key value violates unique constraint "pg_database_datname_index"
E           DETAIL:  Key (datname)=(test_w2_batch) already exists.
...
ERROR tests/acceptance/w2_batch/test_batch.py::test_permission_csrf_and_series
1 error in 0.27s

Exit code: 1
```

This was caused solely by concurrent pytest database setup, not by the
application or test contract; the subsequent isolated run passed.

## Findings

- No product defects observed.
- No test-side defects required fixing in tests owned by this task.
- All acceptance criteria 1–9 pass with zero failures and zero skips.
- Full suite (unit + acceptance) passes: 4003 passed, zero failures/skips.
- Ruff and migration drift checks pass.
- Mypy reports only the two pre-existing errors in untouched
  `tests/admin_hub/test_hub_native.py` documented by `IMPLEMENTATION.md`.
- Scope review matches `BRIEF.md`: no new scheduler, batch sending, legal
  numbering, real mail, payment reconciliation, Invoice Ninja removal or
  provider migration.
