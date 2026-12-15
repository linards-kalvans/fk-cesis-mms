# W2 D5 manual TEST reconciliation — final acceptance verdict

Candidate: `aab45a3bc3b4b6b69f8478a639cec1e715a44cc1` (HEAD verified before the run). Frozen acceptance inputs had no changes relative to HEAD.

Commands were run independently from this worktree using Python 3.14 via `uv`, a new disposable PostgreSQL 18.6 container with a synthetic role and database, and real Chromium `Google Chrome for Testing 158.0.8127.18`. The environment exported `DATABASE_URL=postgresql://d5_final_fixture:d5_final_fixture@127.0.0.1:32786/d5_final_fixture`, `W2_STRICT_ACCEPTANCE=1`, and `W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell`. No deployed database, provider credentials or browser shims were used. The disposable container is removed after verification.

The separately maintained `TEST-REPORT.md` recorded independent 213-pass acceptance and static checks at the time of this verdict; its full repository run was still being appended and is not asserted here. The lead must check that completed report before integration. Security re-review PASS was reported in harness `logs/security-followup-20261215-140844.log`; this verdict does not independently rerun that review.

## 1. Environment — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_entry.py::test_postgresql_18_required
1 passed in 3.79s
EXIT: 0
```

## 2. Authenticated Hub journey — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_browser.py
1 passed, 3 warnings in 10.58s
EXIT: 0
```

## 3. Receipt identity and validation — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_entry.py -k 'receipt_identity or invalid_receipt'
12 passed, 10 deselected, 13 warnings in 28.61s
EXIT: 0
```

## 4. Staff access and write boundaries — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_entry.py -k 'default_off or distinct_permissions or missing_csrf or boundary_rechecked'
9 passed, 13 deselected, 9 warnings in 24.66s
EXIT: 0
```

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k revoking
2 passed, 20 deselected, 3 warnings in 8.72s
EXIT: 0
```

## 5. Financial limits, scope and atomicity — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k 'multiple_receipts or split_preview or scope_rechecked'
13 passed, 9 deselected, 14 warnings in 32.81s
EXIT: 0
```

## 6. Signed confirmation and reversal — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k 'signed_replay or stale_actor'
2 passed, 20 deselected, 3 warnings in 9.43s
EXIT: 0
```

## 7. Private audit and rollback — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k 'audit_failure or redacted_audit'
4 passed, 18 deselected, 5 warnings in 14.06s
EXIT: 0
```

## 8. D4, provider and parent semantics — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k 'd4_hook or effective_credit'
2 passed, 20 deselected, 3 warnings in 10.00s
EXIT: 0
```

## 9. Shared PostgreSQL concurrency — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_races.py
5 passed, 6 warnings in 16.23s
EXIT: 0
```

## 10. Regression and repository gates — PASS

```text
$ uv run --python 3.14 pytest --collect-only -q tests/acceptance/w2_reconciliation
86 tests collected in 0.54s
EXIT: 0
```

```text
$ uv run --python 3.14 pytest -q tests/acceptance
213 passed, 183 warnings in 355.00s (0:05:55)
EXIT: 0
```

```text
$ uv run ruff check .
All checks passed!
EXIT: 0
```

```text
$ uv run --python 3.14 python manage.py makemigrations --check --dry-run
No changes detected
EXIT: 0
```

## 11. Read authorization and TEST visibility — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_read_scope.py
15 passed, 16 warnings in 41.35s
EXIT: 0
```

## 12. Supplemental POST scope gate — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_post_scope.py
14 passed, 15 warnings in 41.15s
EXIT: 0
```

## 13. Receipt scope under confirmation locks — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_locked_scope.py
7 passed, 7 warnings in 21.84s
EXIT: 0
```

All pytest runs above completed with zero failures, errors or skips. Warning counts are shown in the trimmed output; pytest reported Django staticfiles-directory warnings among them.

OVERALL: PASS
