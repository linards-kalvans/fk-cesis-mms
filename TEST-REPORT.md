# W2 D4 native TEST invoice corrections — independent test report

## Final candidate `f684751` (current verified candidate)

Candidate: `f684751` (`fix(billing): block native-issued targets in legacy discontinuation`). Ran local synthetic TEST-only verification sequentially on the supplied disposable PostgreSQL instance. No product code, `ACCEPTANCE.md`, or `tests/acceptance/**` files were edited by this test stage. Only `TEST-REPORT.md` was written; nothing was staged. DEC-2 and DEC-4 remain open.

### Environment

- Candidate: `f684751`
- PostgreSQL: `SHOW server_version` → `18.6` on `127.0.0.1:32779/d4_independent`
- `DATABASE_URL=postgresql://d4_fixture:d4_fixture@127.0.0.1:32779/d4_independent` (disposable test database; not production)
- `W2_STRICT_ACCEPTANCE=1`
- `W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell`
- Chromium: `Google Chrome for Testing 158.0.8127.18`
- Python: `3.14` via `uv run --python 3.14`

### 1. Frozen acceptance criterion 12 (exact combined strict W2 command)

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections tests/acceptance/w2_native tests/acceptance/w2_hub tests/acceptance/w2_batch tests/acceptance/w2_delivery tests/acceptance/w2_portal_polish tests/acceptance/w2_recovery
........................................................................ [ 67%]
..................................                                       [100%]
106 passed, 99 warnings in 124.91s (0:02:04)
```

- Exit status: `0`
- **106 passed, 0 failed, 0 errors, 0 skipped.**
- Failure output: none.

### 2. Full repository suite (unit + acceptance)

```text
$ uv run --python 3.14 pytest -q --junitxml=/tmp/w2-d4-harness.PpW7n8/hybrid-harness/tasks/w2-d4-native-corrections/logs/independent-full-final.xml .
........................................................................ [  1%]
...
........................................................................ [ 99%]
............................                                             [100%]
4132 passed, 1824 warnings in 632.04s (0:10:32)
```

- Exit status: `0`
- **4132 passed, 0 failed, 0 errors, 0 skipped.**
- JUnit XML summary: `tests=4132 failures=0 errors=0 skipped=0 time=631.995 timestamp=2026-12-15T07:02:48.443884+02:00`
- JUnit path: `/tmp/w2-d4-harness.PpW7n8/hybrid-harness/tasks/w2-d4-native-corrections/logs/independent-full-final.xml`
- Failure output: none.

### 3. Static and migration checks

```text
$ uv run ruff check .
All checks passed!
```

- Exit status: `0`

```text
$ uv run --python 3.14 python manage.py makemigrations --check --dry-run
No changes detected
```

- Exit status: `0`

```text
$ uv run --python 3.14 python manage.py check
System check identified no issues (0 silenced).
```

- Exit status: `0`

### Current status

- Candidate commit: `f684751`
- PostgreSQL: `18.6` (disposable `d4_independent`)
- Full suite: **4132 passed**, **0 skipped**, **0 failed/errors**
- Criterion 12 combined acceptance: **106 passed**, **0 skipped**, **0 failed/errors**
- Chromium: **Google Chrome for Testing 158.0.8127.18**
- Ruff: **passed** (`All checks passed!`)
- Migration drift: **none** (`No changes detected`)
- Django check: **no issues**
- Frozen inputs unchanged: `git diff --name-only HEAD -- ACCEPTANCE.md tests/acceptance` returned empty
- Failure output: none

---

## Historical evidence — candidate `976ebf8` (superseded, not current candidate)

Prior independent stage on candidate `976ebf8` (`fix(billing): fail closed on unacquired lifecycle locks`) on the same disposable PostgreSQL `18.6` instance (`127.0.0.1:32779/d4_independent`) and Chromium `Google Chrome for Testing 158.0.8127.18`. This evidence is historical and must not be attributed to final candidate `f684751`.

### Historical criterion 12 exact command

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections tests/acceptance/w2_native tests/acceptance/w2_hub tests/acceptance/w2_batch tests/acceptance/w2_delivery tests/acceptance/w2_portal_polish tests/acceptance/w2_recovery
106 passed, 99 warnings in 121.98s (0:02:01)
```

- `976ebf8` result: **106 passed, 0 failed, 0 skipped.**

### Historical full suite

```text
$ uv run --python 3.14 pytest -q --junitxml=/tmp/w2-d4-harness.PpW7n8/hybrid-harness/tasks/w2-d4-native-corrections/logs/independent-full.xml .
4128 passed, 1821 warnings in 624.11s (0:10:24)
```

- `976ebf8` result: **4128 passed, 0 failed, 0 errors, 0 skipped.**
- Historical JUnit path: `/tmp/w2-d4-harness.PpW7n8/hybrid-harness/tasks/w2-d4-native-corrections/logs/independent-full.xml`
- `976ebf8` JUnit summary: `tests=4128 failures=0 errors=0 skipped=0 time=624.063 timestamp=2026-12-15T06:46:26.752231+02:00`
- `976ebf8` static/migration: Ruff `All checks passed!`; `makemigrations --check --dry-run` → `No changes detected`; `manage.py check` → no issues.
