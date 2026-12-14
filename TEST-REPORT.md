# W2 D3 local synthetic delivery recovery — test verification report

Independent test execution for worktree `w2-d3-delivery-recovery` at candidate
`60df259` (`fix(billing): expose delivery history to recovery-only staff on Hub and admin`),
with frozen acceptance inputs unchanged. All documented unit and acceptance
suites pass with zero failures and zero skips. No product or test mutation was
made; this report is the only repository file written. This section records the
complete 4047-pass verification of `60df259`; the appended section records the
focused independent verification of final candidate `35e831b`.

## Environment

- Disposable PostgreSQL 18 container: `mms-w2-d3-recovery-pg-6091`
  (`postgres:18-alpine`, created only for this test run, removed afterwards).
- `DATABASE_URL=postgresql://w2_recovery:w2recovery@127.0.0.1:46401/w2_recovery`
  (not the primary database; no local `.env`).
- `W2_STRICT_ACCEPTANCE=1`
- `W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell`
- `UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv`
- PostgreSQL check:
  - `docker exec mms-w2-d3-recovery-pg-6091 psql -U w2_recovery -d w2_recovery -Atc "SHOW server_version"` → `18.6` (major `18`)
  - `python /tmp/opencode/w2_d3_version.py` (psycopg `SHOW server_version` / `SHOW server_version_num`) → `18.6` / `180006`

## Acceptance criteria commands

All commands were run sequentially from the repository root with
`uv run --no-sync`, with the environment above supplied by the helper runner
`/tmp/opencode/w2_d3_run.py`.

### 1. Known rejection, retry and privacy

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_recovery/test_recovery.py::test_known_rejection_retry_owner_and_replay
.                                                                        [100%]
...
1 passed, 2 warnings in 5.74s
EXIT_CODE=0
```

**PASS — 1 passed, 0 failed, 0 skipped.** Browser-independent; Chromium not used.

### 2. Audit is a precondition

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_recovery/test_recovery.py::test_audit_failure_rolls_back_before_sink
.                                                                        [100%]
...
1 passed, 2 warnings in 5.34s
EXIT_CODE=0
```

**PASS — 1 passed, 0 failed, 0 skipped.**

### 3. Ambiguity and redaction

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_recovery/test_recovery.py::test_ambiguity_close_and_legacy_no_resend
.                                                                        [100%]
...
1 passed, 2 warnings in 5.04s
EXIT_CODE=0
```

**PASS — 1 passed, 0 failed, 0 skipped.**

### 4. Stranded pending and late acknowledgement

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_recovery/test_recovery.py::test_stranded_pending_threshold_and_late_ack
.                                                                        [100%]
...
1 passed, 2 warnings in 5.00s
EXIT_CODE=0
```

**PASS — 1 passed, 0 failed, 0 skipped.**

### 5. Authorization and execution-time gates

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_recovery/test_recovery.py::test_permissions_csrf_gate_series_and_revalidation
.                                                                        [100%]
...
1 passed, 2 warnings in 5.09s
EXIT_CODE=0
```

**PASS — 1 passed, 0 failed, 0 skipped.**

Independent static inspection performed alongside the test:

- Service capability checks in `apps/billing/native_delivery.py`:
  `retry_attempt` requires `delivery_enabled()`, `user_can_recover(actor)`
  (`billing.recover_native_invoice_delivery`) and `user_can_deliver(actor)`
  (`billing.deliver_native_invoice`); `close_attempt` requires
  `delivery_enabled()` and `user_can_recover`; both require non-ambient
  durable transactions and TEST-series documents (`is_test_document`).
- View capability checks in `apps/billing/native_views.py`:
  `delivery_response` accepts only `action=deliver|retry|close`; the service
  re-checks every capability and gate. Direct delivery endpoint accepts either
  delivery or recovery capability; GET redacts the synthetic recipient unless
  the viewer has delivery capability. Preview/confirm/download `_gate` still
  requires `user_can_issue`, so recovery-only viewers cannot issue or download.
- Recipient verification: `recipient_for` requires active account, `.invalid`
  domain, and durable verification evidence (`recipient_verified` via consumed
  `EmailVerificationCode` or account-bound claimed-email `MagicLinkToken`).
- Approved `SITE_URL` revalidation: `site_origin` validates full HTTPS URL,
  rejects credentials/query/fragment/path/blank port/out-of-range port and
  rebuilds origin from validated host/port.
- Canonical PDF revalidation: `canonical_pdf` rejects empty bytes, absent
  digest, or SHA-256 mismatch; `retry_attempt` re-derives all inputs via
  `prepare(document)` inside the locked reservation transaction.
- Reservation order: `retry_attempt` uses `transaction.atomic(durable=True)` +
  `select_for_update()`, stamps `retried_at`/`reserved_at`, appends history and
  redacted audit, and only after commit calls `_send_and_record`; failed audit
  raises and rolls the reservation back before the sink.
- Row lock and settlement: concurrent retries serialize on the attempt row lock;
  `_settle` uses the same row lock and preserves accepted/closed outcomes.

### 6. Concurrent retry

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_recovery/test_recovery.py::test_concurrent_retry_postgresql
.                                                                        [100%]
...
1 passed, 2 warnings in 4.56s
EXIT_CODE=0
```

**PASS — 1 passed, 0 failed, 0 skipped.** `connection.vendor == "postgresql"` asserted in test; disposable server `18.6`.

### 7. Real browser journey

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_recovery/test_recovery.py::test_browser_hub_recovery_journey
.                                                                        [100%]
...
1 passed, 3 warnings in 6.71s
EXIT_CODE=0
```

**PASS — 1 passed, 0 failed, 0 skipped.** Browser subprocess uses `check=True`; pinned Chromium 1254 headless shell executed successfully.

### 8. Existing behavior and local quality

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_native tests/acceptance/w2_delivery tests/acceptance/w2_hub tests/acceptance/w2_portal_polish tests/acceptance/w2_batch
.......................................                                  [100%]
...
39 passed, 36 warnings in 48.29s
EXIT_CODE=0
```

```text
$ uv run --no-sync ruff check .
All checks passed!
EXIT_CODE=0
```

```text
$ uv run --no-sync python manage.py makemigrations --check --dry-run
No changes detected
EXIT_CODE=0
```

Diff and documentation review:

```text
$ git diff --name-status 16abb2b..HEAD
M	AGENTS.md
M	IMPLEMENTATION.md
M	apps/admin_hub/native.py
M	apps/admin_hub/native_views.py
M	apps/billing/admin.py
A	apps/billing/migrations/0019_alter_nativeinvoicedocument_options_and_more.py
M	apps/billing/models.py
M	apps/billing/native_delivery.py
M	apps/billing/native_views.py
M	docs/w2-native-billing-delivery-plan.md
M	templates/admin/billing/billingrecord/change_form.html
M	templates/admin_hub/billing.html
M	templates/admin_hub/native_delivery.html
M	templates/billing/native_delivery.html
A	tests/billing/test_native_delivery_recovery.py
EXIT_CODE=0

$ git status --short
(empty)
EXIT_CODE=0
```

- Frozen acceptance inputs untouched: no diff from freeze commit `16abb2b` for
  `ACCEPTANCE.md`, `BRIEF.md`, or `tests/acceptance/w2_recovery/**`.
- `docs/w2-native-billing-delivery-plan.md` documents the local recovery
  behavior, the conservative **30 day** stranded-pending threshold
  (`STRANDED_PENDING_DAYS = 30`, aged from the current reservation
  `reserved_at`), local synthetic limits, and that DEC-7 live policy remains
  open. `AGENTS.md` current status matches.
- Scope review matches `BRIEF.md`: no real mail/provider, scheduler/worker,
  batch sending, live approval, payment mutation, numbering, production
  activation or deployment changes.
- `apps/admin_hub/native.py` recovery-only discovery is gate/capability limited
  to issued TEST documents with an existing attempt and exposes no issuance
  preview, PDF download or send link; `apps/billing/admin.py` narrow recovery
  list is likewise gated and `native_issuance` fieldset omission for non-issuers
  is implemented in `get_fields`.

### 9. Combined acceptance

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_recovery
.......                                                                  [100%]
...
7 passed, 8 warnings in 13.92s
EXIT_CODE=0
```

**PASS — 7 passed, 0 failed, 0 skipped.**

## Documented developer/focused unit commands

```text
$ uv run --no-sync pytest -q tests/billing/test_native_delivery_recovery.py
................................                                         [100%]
...
32 passed, 22 warnings in 20.81s
EXIT_CODE=0
```

```text
$ uv run --no-sync pytest -q tests/billing/test_native_delivery.py
...............................................                          [100%]
...
47 passed, 42 warnings in 28.56s
EXIT_CODE=0
```

```text
$ uv run --no-sync pytest -q tests/admin_hub/test_hub_native.py
................                                                         [100%]
...
16 passed, 16 warnings in 16.36s
EXIT_CODE=0
```

## Full repository suite (unit + acceptance)

```text
$ uv run --no-sync pytest -q
...
4047 passed, 1758 warnings in 542.57s (0:09:02)
EXIT_CODE=0
```

**PASS — 4047 passed, 0 failed, 0 skipped.**

## Type-check observation (not an acceptance gate)

```text
$ uv run --no-sync mypy .
...
tests/admin_hub/test_hub_native.py:65: error: Returning Any from function declared to return "str"  [no-any-return]
tests/admin_hub/test_hub_native.py:69: error: Returning Any from function declared to return "str"  [no-any-return]
Found 2 errors in 1 file (checked 584 source files)
EXIT_CODE=1
```

These two errors are the pre-existing baseline errors documented in
`IMPLEMENTATION.md`; `tests/admin_hub/test_hub_native.py` is not in the
`16abb2b..HEAD` diff. No new mypy errors introduced by this slice.

## Findings

- No product defects observed.
- No test-side defects required fixing.
- All acceptance criteria 1–9 pass with zero failures and zero skips on
  disposable PostgreSQL 18.6 and pinned Chromium 1254.
- Full suite (unit + acceptance) passes: 4047 passed, zero failures/skips.
- Ruff and migration drift checks pass.
- Frozen acceptance unchanged; diff scope matches `BRIEF.md`; W2 plan and
  status documentation record the 30-day threshold, local synthetic limits and
  open DEC-7.

# Final candidate `35e831b` — focused independent verification

Re-verification of final product fix
`35e831b` (`fix(billing): limit recovery-only delivery history reads to TEST attempts`)
on a fresh disposable PostgreSQL 18 database and pinned Chromium. No product or
frozen test edits were made. The complete 4047-pass full-repository evidence
above is explicitly attributed to candidate `60df259`; it was not rerun for
this small authorization delta.

## New-candidate environment

- Disposable PostgreSQL 18 container: `mms-w2-d3-recovery-pg-6091`
  (`postgres:18-alpine`, created only for this run, removed afterwards).
- `DATABASE_URL=postgresql://w2_recovery:w2recovery@127.0.0.1:57497/w2_recovery`
- `W2_STRICT_ACCEPTANCE=1`
- `W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell`
- `UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv`
- PostgreSQL check:
  - `docker exec mms-w2-d3-recovery-pg-6091 psql -U w2_recovery -d w2_recovery -Atc "SHOW server_version"` → `18.6` (major `18`)
  - `python /tmp/opencode/w2_d3_version.py` (psycopg `SHOW server_version` / `SHOW server_version_num`) → `18.6` / `180006`

## Focused recovery unit suite and new direct URL authorization cases

```text
$ uv run --no-sync pytest -q tests/billing/test_native_delivery_recovery.py
.................................                                        [100%]
...
33 passed, 23 warnings in 21.03s
EXIT_CODE=0
```

```text
$ uv run --no-sync pytest -q tests/billing/test_native_delivery_recovery.py::test_recovery_only_history_get_is_limited_to_test_documents_with_attempts
.                                                                        [100%]
...
1 passed, 2 warnings in 4.81s
EXIT_CODE=0
```

**PASS — 33 passed focused recovery unit suite (including new direct URL
authorization test); 1 passed standalone new authorization case; zero failures,
zero skips.**

## All W2 acceptance suites in the frozen contract

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_recovery
.......                                                                  [100%]
...
7 passed, 8 warnings in 14.08s
EXIT_CODE=0
```

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_native tests/acceptance/w2_delivery tests/acceptance/w2_hub tests/acceptance/w2_portal_polish tests/acceptance/w2_batch
.......................................                                  [100%]
...
39 passed, 36 warnings in 48.10s
EXIT_CODE=0
```

**PASS — all frozen W2 acceptance suites: 7 + 39 = 46 passed, zero failures,
zero skips, on disposable PostgreSQL 18.6 and pinned Chromium 1254.**

## Quality gates

```text
$ uv run --no-sync ruff check .
All checks passed!
EXIT_CODE=0
```

```text
$ uv run --no-sync python manage.py makemigrations --check --dry-run
No changes detected
EXIT_CODE=0
```

## Scope delta

```text
$ git diff --name-status 60df259..35e831b
M	TEST-REPORT.md
M	apps/billing/native_views.py
M	templates/admin_hub/native_delivery.html
M	templates/billing/native_delivery.html
M	tests/billing/test_native_delivery_recovery.py
EXIT_CODE=0
```

Frozen acceptance files (`ACCEPTANCE.md`, `tests/acceptance/**`) remain
unchanged. Final candidate `35e831b` passes all focused independent checks with
zero failures and zero skips.

# Final candidate `0faea58` — narrow HTTP guard move verification

Focused independent verification of final product commit
`0faea58` (`fix(billing): apply recovery-only scope before POST dispatch in delivery_response`)
on a fresh disposable PostgreSQL 18 database and pinned Chromium. No product,
frozen test or `VERDICT.md` edits were made. The complete 4047-pass evidence
remains attributed to `60df259`, and the focused evidence above remains
attributed to `35e831b`; no full-suite rerun was performed for this narrowly
scoped HTTP guard move.

## New-candidate environment

- Disposable PostgreSQL 18 container: `mms-w2-d3-recovery-pg-6091`
  (`postgres:18-alpine`, created only for this run, removed afterwards).
- `DATABASE_URL=postgresql://w2_recovery:w2recovery@127.0.0.1:36679/w2_recovery`
- `W2_STRICT_ACCEPTANCE=1`
- `W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell`
- `UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv`
- PostgreSQL check:
  - `docker exec mms-w2-d3-recovery-pg-6091 psql -U w2_recovery -d w2_recovery -Atc "SHOW server_version"` → `18.6` (major `18`)
  - `python /tmp/opencode/w2_d3_version.py` (psycopg `SHOW server_version` / `SHOW server_version_num`) → `18.6` / `180006`

## Existing recovery-only direct URL regression

```text
$ uv run --no-sync pytest -q tests/billing/test_native_delivery_recovery.py::test_recovery_only_history_get_is_limited_to_test_documents_with_attempts
.                                                                        [100%]
...
1 passed, 2 warnings in 4.86s
EXIT_CODE=0
```

**PASS — 1 passed, 0 failed, 0 skipped.**

## Frozen D3 recovery directory

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_recovery
.......                                                                  [100%]
...
7 passed, 8 warnings in 14.01s
EXIT_CODE=0
```

**PASS — 7 passed, 0 failed, 0 skipped on disposable PostgreSQL 18.6 and pinned Chromium 1254.**

## Quality gates

```text
$ uv run --no-sync ruff check .
All checks passed!
EXIT_CODE=0
```

```text
$ uv run --no-sync python manage.py makemigrations --check --dry-run
No changes detected
EXIT_CODE=0
```

## Scope delta

```text
$ git diff --name-status 35e831b..0faea58
M	apps/billing/native_views.py
M	tests/billing/test_native_delivery_recovery.py
EXIT_CODE=0
```

Frozen acceptance files (`ACCEPTANCE.md`, `tests/acceptance/**`) remain
unchanged. Final candidate `0faea58` passes the focused direct URL regression
and frozen D3 recovery directory with zero failures and zero skips.

# Final candidate `7076473` — updated direct URL regression with DEBUG=True

Independent focused verification of final product commit
`7076473` (`fix(billing): return one fixed plain 404 for recovery-only scope refusals`)
on a fresh disposable PostgreSQL 18 database and pinned Chromium, with
`DJANGO_DEBUG=True` supplied explicitly and the updated regression also setting
`settings.DEBUG = True`. No product, frozen test or `VERDICT.md` edits were
made. All earlier evidence remains attributed to its original candidate:
`4047`-pass full suite to `60df259`, focused verification to `35e831b`, and
narrow HTTP guard move verification to `0faea58`. No full-suite rerun.

## New-candidate environment

- Disposable PostgreSQL 18 container: `mms-w2-d3-recovery-pg-6091`
  (`postgres:18-alpine`, created only for this run, removed afterwards).
- `DATABASE_URL=postgresql://w2_recovery:w2recovery@127.0.0.1:40407/w2_recovery`
- `W2_STRICT_ACCEPTANCE=1`
- `DJANGO_DEBUG=True`
- `W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell`
- `UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv`
- PostgreSQL check:
  - `docker exec mms-w2-d3-recovery-pg-6091 psql -U w2_recovery -d w2_recovery -Atc "SHOW server_version"` → `18.6` (major `18`)
  - `python /tmp/opencode/w2_d3_version.py` (psycopg `SHOW server_version` / `SHOW server_version_num`) → `18.6` / `180006`

## Updated recovery-only direct URL regression (DEBUG=True)

```text
$ uv run --no-sync pytest -q tests/billing/test_native_delivery_recovery.py::test_recovery_only_history_get_is_limited_to_test_documents_with_attempts
.                                                                        [100%]
...
1 passed, 1 warning in 4.94s
EXIT_CODE=0
```

**PASS — 1 passed, 0 failed, 0 skipped.**

## Frozen D3 recovery directory

```text
$ uv run --no-sync pytest -q tests/acceptance/w2_recovery
.......                                                                  [100%]
...
7 passed, 8 warnings in 13.67s
EXIT_CODE=0
```

**PASS — 7 passed, 0 failed, 0 skipped on disposable PostgreSQL 18.6 and pinned Chromium 1254.**

## Quality gates

```text
$ uv run --no-sync ruff check .
All checks passed!
EXIT_CODE=0
```

```text
$ uv run --no-sync python manage.py makemigrations --check --dry-run
No changes detected
EXIT_CODE=0
```

## Scope delta

```text
$ git diff --name-status 0faea58..7076473
M	apps/admin_hub/native_views.py
M	apps/billing/native_views.py
M	tests/billing/test_native_delivery_recovery.py
EXIT_CODE=0
```

Frozen acceptance files (`ACCEPTANCE.md`, `tests/acceptance/**`) remain
unchanged. Final candidate `7076473` passes the updated DEBUG=True direct URL
regression and frozen D3 recovery directory with zero failures and zero skips.
