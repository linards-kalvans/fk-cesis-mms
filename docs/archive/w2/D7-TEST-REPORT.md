# W2 D7 independent test report

**PASS on exact candidate `5776b8c8ade8f5c8765c9c33fa537744155f7358` against D6 baseline `0a9c29f`.** The worktree HEAD was verified at this exact candidate. The lead-supplied synthetic TEST fixtures, dedicated disposable PostgreSQL 18.6 instance, and strict headless Chromium configuration from `/tmp/mms-w2-d7-test-5ap7qq8r.env` were used (`DATABASE_URL` loopback port `32793`, `W2_STRICT_ACCEPTANCE=1`, pinned Chromium headless shell). No live DEC-6 policy, real account data, activation, deployment, or production action is implied.

## Required commands and exact results

| Command | Observed result |
|---|---|
| `uv run --env-file /tmp/mms-w2-d7-test-5ap7qq8r.env --python 3.14 pytest -q .` | `4369 passed, 1995 warnings in 993.39s (0:16:33)` — exit 0; zero failures, errors or skips |
| `uv run --env-file /tmp/mms-w2-d7-test-5ap7qq8r.env --python 3.14 ruff check .` | `All checks passed!` — exit 0 |
| `uv run --env-file /tmp/mms-w2-d7-test-5ap7qq8r.env --python 3.14 python manage.py makemigrations --check --dry-run` | `No changes detected` — exit 0 |
| `uv run --env-file /tmp/mms-w2-d7-test-5ap7qq8r.env --python 3.14 python manage.py check` | `System check identified no issues (0 silenced).` — exit 0 |

## D7-focused evidence on exact candidate

| Command | Observed result |
|---|---|
| `uv run --env-file /tmp/mms-w2-d7-test-5ap7qq8r.env --python 3.14 pytest -q tests/acceptance/w2_statement_import` | `38 passed, 38 warnings in 84.25s (0:01:24)` — exit 0 |
| `uv run --env-file /tmp/mms-w2-d7-test-5ap7qq8r.env --python 3.14 pytest -q tests/billing/test_native_statement_import.py` | `26 passed, 5 warnings in 9.66s` — exit 0 |
| `uv run --env-file /tmp/mms-w2-d7-test-5ap7qq8r.env --python 3.14 pytest --collect-only -q tests/acceptance/w2_statement_import` | `38 tests collected in 0.67s` — exit 0 |
| `uv run --env-file /tmp/mms-w2-d7-test-5ap7qq8r.env --python 3.14 ruff check tests/acceptance/w2_statement_import` | `All checks passed!` — exit 0 |

## D6 evidence identity

- Committed `HEAD:VERDICT.md` hashes to `26284a486502b1c5174f1012ccd241887de5d741` (expected D6 identity).
- `D6-TEST-REPORT.md` hashes to `75ade1e35151d5f3b5cc75fedb15fb11b15c45a4` (expected D6 identity).
- At the time of this run, the worktree has `M VERDICT.md`: it contains an uncommitted D7 local TEST acceptance verdict (hash `66ac63d6f1c2c10c810469e22c951fdf2b804a09`), not the D6 verdict. I did not edit `VERDICT.md`, `D6-TEST-REPORT.md`, product code, or frozen tests. D6 verdict evidence remains preserved in Git at `0a9c29f:VERDICT.md` and in `HEAD:VERDICT.md`.

## Runner note

Sequential pytest invocations were used for database-backed suites because concurrent processes against the same `DATABASE_URL` share the `test_d7_test_fixture` database.

## Final acceptance and reviews

Final acceptance passed all 29 criteria, including 38 D7 tests and 106 D5/D6 regression tests on PostgreSQL 18 with headless Chromium. Code and security re-reviews passed.

The harness recorded these files under `tasks/w2-d7-statement-import/logs/`.

- Full-suite verification in `test-followup-20261216-120303.log`
- Final acceptance command output in `accept-followup-5776b8c-results.log`
- Code re-review in `review-followup-20261216-120143.log`
- Security re-review in `security-followup-20261216-120143.log`
