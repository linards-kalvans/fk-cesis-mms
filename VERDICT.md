# W2 integration candidate final acceptance — 2026-12-13

Candidate `9eb842d` (product integration `53fac39`), task base `f0e9577`. The verdict is PASS after rerunning with the restored loopback network profile against the supplied disposable PostgreSQL fixture. The test runner inherited the supplied `DATABASE_URL`; credentials and URL are omitted. Environment assignments shown below were exported before execution; commands are expanded to show the equivalent invocation. All commands ran from this worktree. No acceptance or product inputs were altered.

Strict full suite:

```sh
W2_STRICT_ACCEPTANCE=1 TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv W2_CHROME_HEADLESS_SHELL=/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell uv run --no-sync pytest -q tests/acceptance/w2_native
15 passed, 15 warnings in 18.47s
```

The earlier attempt under a restricted network profile failed during database setup with `django.db.utils.OperationalError: connection is bad: no error details available`; socket creation returned `PermissionError: [Errno 1] Operation not permitted`. After the profile was restored, the configured disposable local fixture accepted loopback connections and all strict checks below were rerun successfully. The earlier failure was environmental, not an observed product failure.

## 1. Covered installment and date — PASS

```sh
W2_STRICT_ACCEPTANCE=1 TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv W2_CHROME_HEADLESS_SHELL=/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell uv run --no-sync pytest -q tests/acceptance/w2_native -k coverage_due_dates_and_snapshot
6 passed, 9 deselected, 7 warnings in 9.70s
```

## 2. Eligibility and zero — PASS

```sh
W2_STRICT_ACCEPTANCE=1 TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv W2_CHROME_HEADLESS_SHELL=/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell uv run --no-sync pytest -q tests/acceptance/w2_native -k zero_and_excluded_month
1 passed, 14 deselected, 2 warnings in 4.85s
```

## 3. Duplicate, stale and evidence — PASS

```sh
W2_STRICT_ACCEPTANCE=1 TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv W2_CHROME_HEADLESS_SHELL=/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell uv run --no-sync pytest -q tests/acceptance/w2_native -k duplicate_stale_immutable_and_private
1 passed, 14 deselected, 2 warnings in 4.67s
```

## 4. Permissions and audited access — PASS

```sh
W2_STRICT_ACCEPTANCE=1 TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv W2_CHROME_HEADLESS_SHELL=/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell uv run --no-sync pytest -q tests/acceptance/w2_native -k access_post_csrf_and_audit
1 passed, 14 deselected, 2 warnings in 4.84s
```

## 5. Failure and retry — PASS

```sh
W2_STRICT_ACCEPTANCE=1 TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv W2_CHROME_HEADLESS_SHELL=/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell uv run --no-sync pytest -q tests/acceptance/w2_native -k failure_retry_is_atomic
1 passed, 14 deselected, 2 warnings in 4.70s
```

## 6. Isolation and logs — PASS

```sh
W2_STRICT_ACCEPTANCE=1 TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv W2_CHROME_HEADLESS_SHELL=/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell uv run --no-sync pytest -q tests/acceptance/w2_native -k external_boundaries_and_logs
1 passed, 14 deselected, 2 warnings in 4.99s
```

## 7. Browser UI — PASS

```sh
W2_STRICT_ACCEPTANCE=1 TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv W2_CHROME_HEADLESS_SHELL=/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell uv run --no-sync pytest -q tests/acceptance/w2_native -k preview_browser_dom
1 passed, 14 deselected, 2 warnings in 4.16s
```

## 8. Concurrent confirmation — PASS

```sh
W2_STRICT_ACCEPTANCE=1 TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv W2_CHROME_HEADLESS_SHELL=/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell uv run --no-sync pytest -q tests/acceptance/w2_native -k parallel_confirmation_postgresql
1 passed, 14 deselected, 2 warnings in 4.61s
```

## 9. Approved layout and sample contract — PASS

```sh
W2_STRICT_ACCEPTANCE=1 TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv W2_CHROME_HEADLESS_SHELL=/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell uv run --no-sync pytest -q tests/acceptance/w2_example
21 passed, 1 warning in 21.48s
```

The prior independent visual comparison applies: the approved sample and native test-series render share the one-page logo, issuer, invoice metadata, child field, item table, totals and bank-transfer structure; test notices intentionally differ. `git diff 7296fcd HEAD -- templates/billing/native_invoice.html templates/billing/native_preview.html apps/billing/native_issuance.py` produced no output, confirming those files are unchanged since that comparison.

## 10. Migration compatibility and integration scope — PASS

```sh
W2_STRICT_ACCEPTANCE=1 TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv W2_CHROME_HEADLESS_SHELL=/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell uv run --no-sync pytest -q tests/acceptance/w2_native -k 'migration_chain or stored_covered_month'
2 passed, 13 deselected, 2 warnings in 5.61s
```

Independent read-only migration and scope checks passed:

```sh
sha256sum apps/billing/migrations/0016_billinginvoice_covered_month.py /data/applications/home/linards/projects/fk-cesis-mms/apps/billing/migrations/0016_billinginvoice_covered_month.py
30451514549fbb221b8c6900c41b358a9a69c98beb5c63b37e946c5add74569b  apps/billing/migrations/0016_billinginvoice_covered_month.py
30451514549fbb221b8c6900c41b358a9a69c98beb5c63b37e946c5add74569b  /data/applications/home/linards/projects/fk-cesis-mms/apps/billing/migrations/0016_billinginvoice_covered_month.py

rg -n '0016_billinginvoice_covered_month|covered_month = models.DateField' apps/billing/migrations/0017_native_issuance.py apps/billing/models.py
apps/billing/models.py:216:    covered_month = models.DateField(null=True, blank=True)
apps/billing/migrations/0017_native_issuance.py:19:        ("billing", "0016_billinginvoice_covered_month"),

W2_STRICT_ACCEPTANCE=1 TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv W2_CHROME_HEADLESS_SHELL=/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell uv run --no-sync python manage.py shell -c 'from django.db.migrations.loader import MigrationLoader; g=MigrationLoader(None).graph; print("\n".join(str(x) for x in g.forwards_plan(("billing", "0017_native_issuance")) if x[0] == "billing"))'
# ... ('billing', '0015_billingrecord_scheduled_installment_count')
# ('billing', '0016_billinginvoice_covered_month')
# ('billing', '0017_native_issuance')

W2_STRICT_ACCEPTANCE=1 TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv W2_CHROME_HEADLESS_SHELL=/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell uv run --no-sync python manage.py makemigrations --check --dry-run
# RuntimeWarning: could not check migration history: named base database does not exist
No changes detected
```

The drift command checks model state but could not verify migration history because the disposable base database does not exist; pytest created and dropped its dedicated test database successfully. `git diff --stat f0e9577`, `git diff --name-status f0e9577`, `git show 53fac39`, and `git diff --check f0e9577` reviewed the integration scope: 0016 schema/backfill, native 0017 dependency, billing, audit, local UI, CI browser setup, tests and reports; no provider data migration, production activation, delivery, payment or parent portal changes. The owner-approved 0016 is byte-identical; its backfill concerns application installment rows. No merge or primary-checkout modification was made.

The latest independent integration recheck in TEST-REPORT.md reports 15 strict native tests and both compatibility tests passing, plus no migration drift, on both `53fac39` and a separately assembled full owner WIP combination containing 66 WIP paths. Those combined-tree checks are prior independent evidence and were not rerun by this acceptance owner. The lead reports the separate exact full combined suite passed on disposable PostgreSQL 18 with strict mode and Chrome Headless Shell 159.0.8154.6: **4030 passed, zero failures or skips, in 473.67s**. That is lead-reported evidence, not a run performed by this acceptance owner. The user reports pending type errors reproduced without W2 in legacy-document tools excluded from the integration commit; this session did not rerun or adjudicate them. Prior review observations about conventional evidence immutability and silently ambiguous obligations remain open.

## Input and browser verification

```sh
sha256sum tests/acceptance/w2_native/test_native_issuance.py ACCEPTANCE.md tests/acceptance/w2_example/{conftest.py,test_example_invoice.py,README.md}
09403125cc72235661078de287c8194fc064c302fd171f637f3dcf779c1d914e  tests/acceptance/w2_native/test_native_issuance.py
9a8bcb7c9848d8ae02232f887fa5dcaf6afc15657faa477052d1bcf5eea25380  ACCEPTANCE.md
4722558e6bf48f9011b182b034429e48645fb3bc1803f78e0bcde2abcbb21428  tests/acceptance/w2_example/conftest.py
9c857f2228990fb358c69f72c3ed5b1411e926685a123b5c2f94be38fd785401  tests/acceptance/w2_example/test_example_invoice.py
ea35ce35a9f021f65c942f1d915a15916c67858fd415f7e2544e7fe75e349599  tests/acceptance/w2_example/README.md

git diff e791bf8 HEAD -- ACCEPTANCE.md tests/acceptance
# no output

rg -n 'playwright@|chromium-headless' .github/workflows/ci.yml
89:          npx --yes playwright@1.65.1 install --with-deps chromium-headless-shell

/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell --version
Google Chrome for Testing 159.0.8154.6
```

The native digest matches ACCEPTANCE.md; all digests match the integration report. Local Playwright 1.65.1 `browsers.json` specifies chromium-headless-shell revision 1255 and browser version 159.0.8154.6. The browser DOM selection passed using that explicit executable.

OVERALL: PASS
