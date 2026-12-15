# W2 D5 manual TEST reconciliation — independent test report

## Candidate `aab45a3`

Candidate: `aab45a3` (`fix(billing): recheck receipt-wide scope under confirmation locks`), exact clean worktree at `aab45a3bc3b4b6b69f8478a639cec1e715a44cc1`. Ran local synthetic TEST-only verification sequentially on a new isolated disposable PostgreSQL 18 instance with real Chromium and no Python shim. No product code, `ACCEPTANCE.md`, or `tests/acceptance/**` files were edited by this test stage. Only `TEST-REPORT.md` was written; nothing was staged or committed. DEC-4 and DEC-6 remain open.

### Environment

- Candidate: `aab45a3`
- PostgreSQL: `SHOW server_version` → `18.6` on `postgresql://d5_fixture:d5_fixture@127.0.0.1:33817/d5_fixture` (new disposable container; not production)
- `W2_STRICT_ACCEPTANCE=1`
- `W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell`
- Chromium: `Google Chrome for Testing 158.0.8127.18`
- Python: `3.14.4` via `uv run --python 3.14`
- Environment injected with `--env-file /tmp/opencode/d5-candidate-aab45a3.env` containing the `DATABASE_URL`, `W2_STRICT_ACCEPTANCE=1`, and `W2_CHROME_HEADLESS_SHELL=...` values above; pytest commands are otherwise the exact frozen commands.
- Working tree before verification: clean (`git status --short` empty); `git diff --name-only HEAD -- ACCEPTANCE.md tests/acceptance` empty.

### Frozen acceptance criteria

#### Criterion 1 — Environment

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_entry.py::test_postgresql_18_required
.                                                                        [100%]
1 passed in 3.78s
```

- Exit status: `0`
- **1 passed, 0 failed, 0 errors, 0 skipped.**
- Failure output: none.

#### Criterion 2 — Authenticated Hub journey (Chromium)

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_browser.py
.                                                                        [100%]
1 passed, 3 warnings in 8.62s
```

- Exit status: `0`
- **1 passed, 0 failed, 0 errors, 0 skipped.**
- Failure output: none.

#### Criterion 3 — Receipt identity and validation

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_entry.py -k 'receipt_identity or invalid_receipt'
............                                                             [100%]
12 passed, 10 deselected, 13 warnings in 29.35s
```

- Exit status: `0`
- **12 passed, 0 failed, 0 errors, 0 skipped.**
- Failure output: none.

#### Criterion 4 — Staff access and write boundaries

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_entry.py -k 'default_off or distinct_permissions or missing_csrf or boundary_rechecked'
.........                                                                [100%]
9 passed, 13 deselected, 9 warnings in 25.46s
```

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k revoking
..                                                                       [100%]
2 passed, 20 deselected, 3 warnings in 9.08s
```

- Exit statuses: `0`, `0`
- **9 passed and 2 passed, 0 failed, 0 errors, 0 skipped.**
- Failure output: none.

#### Criterion 5 — Financial limits, scope and atomicity

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k 'multiple_receipts or split_preview or scope_rechecked'
.............                                                            [100%]
13 passed, 9 deselected, 14 warnings in 33.76s
```

- Exit status: `0`
- **13 passed, 0 failed, 0 errors, 0 skipped.**
- Failure output: none.

#### Criterion 6 — Signed confirmation and reversal

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k 'signed_replay or stale_actor'
..                                                                       [100%]
2 passed, 20 deselected, 3 warnings in 9.85s
```

- Exit status: `0`
- **2 passed, 0 failed, 0 errors, 0 skipped.**
- Failure output: none.

#### Criterion 7 — Private audit and rollback

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k 'audit_failure or redacted_audit'
....                                                                     [100%]
4 passed, 18 deselected, 5 warnings in 14.32s
```

- Exit status: `0`
- **4 passed, 0 failed, 0 errors, 0 skipped.**
- Failure output: none.

#### Criterion 8 — D4, provider and parent semantics

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k 'd4_hook or effective_credit'
..                                                                       [100%]
2 passed, 20 deselected, 3 warnings in 10.47s
```

- Exit status: `0`
- **2 passed, 0 failed, 0 errors, 0 skipped.**
- Failure output: none.

#### Criterion 9 — Shared PostgreSQL concurrency

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_races.py
.....                                                                    [100%]
5 passed, 6 warnings in 16.63s
```

- Exit status: `0`
- **5 passed, 0 failed, 0 errors, 0 skipped.**
- Failure output: none.

#### Criterion 10 — Regression and repository gates

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest --collect-only -q tests/acceptance/w2_reconciliation
...
86 tests collected in 0.55s
```

- Exit status: `0`
- **86 tests collected.**

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest -q tests/acceptance
........................................................................ [ 33%]
........................................................................ [ 67%]
.....................................................................    [100%]
213 passed, 183 warnings in 356.08s (0:05:56)
```

- Exit status: `0`
- **213 passed, 0 failed, 0 errors, 0 skipped.**
- Failure output: none.

```text
$ uv run ruff check .
All checks passed!
```

- Exit status: `0`

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 python manage.py makemigrations --check --dry-run
No changes detected
```

- Exit status: `0`

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 python manage.py check
System check identified no issues (0 silenced).
```

- Exit status: `0`

#### Criterion 11 — Read authorization and TEST visibility

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_read_scope.py
...............                                                          [100%]
15 passed, 16 warnings in 42.49s
```

- Exit status: `0`
- **15 passed, 0 failed, 0 errors, 0 skipped.**
- Failure output: none.

#### Criterion 12 — Supplemental POST scope gate (14 cases)

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_post_scope.py
..............                                                           [100%]
14 passed, 15 warnings in 42.48s
```

- Exit status: `0`
- **14 passed, 0 failed, 0 errors, 0 skipped.**
- Failure output: none.

#### Criterion 13 — Receipt scope under confirmation locks

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_locked_scope.py
.......                                                                  [100%]
7 passed, 7 warnings in 22.26s
```

- Exit status: `0`
- **7 passed, 0 failed, 0 errors, 0 skipped.**
- Failure output: none.

### Acceptance/static status

- Candidate commit: `aab45a3`
- PostgreSQL: `18.6` (new disposable instance)
- Collection: **86 tests collected**
- Full D5 frozen suite: criteria 1–13 all passed (1 + 1 + 12 + 9 + 2 + 13 + 2 + 4 + 2 + 5 + 15 + 14 + 7, including 14-case criterion 12 and 7-case criterion 13)
- All acceptance suites (`tests/acceptance`): **213 passed, 0 skipped, 0 failed/errors**
- Ruff: **passed** (`All checks passed!`)
- Migration drift: **none** (`No changes detected`)
- Django check: **no issues**
- Failure output: none

### Full repository suite (appended after acceptance/static report)

```text
$ uv run --env-file /tmp/opencode/d5-candidate-aab45a3.env --python 3.14 pytest -q .
........................................................................ [  1%]
...
........................................................................ [100%]
4233 passed, 1919 warnings in 846.16s (0:14:06)
```

- Exit status: `0`
- **4233 passed, 0 failed, 0 errors, 0 skipped.**
- Failure output: none.
- Full repository suite includes the 213 frozen acceptance tests and all 86 D5 reconciliation tests, including criterion 12 (14 passed) and criterion 13 (7 passed).

### Cleanup

- Disposable PostgreSQL containers created for this verification were removed (`docker rm -f`); `docker ps` filter for `mms-w2-d5-acceptance-pg` returned none.
- Candidate remained `aab45a3bc3b4b6b69f8478a639cec1e715a44cc1`; `git diff --name-only HEAD -- ACCEPTANCE.md tests/acceptance` remained empty.
