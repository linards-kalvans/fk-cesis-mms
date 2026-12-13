# W2 native issuance final acceptance — 2026-12-13

Candidate: `84f3422` (implementation `7296fcd`), task base `f0e9577`. This is the standalone local test-only candidate. Commands ran in this worktree using the existing disposable local PostgreSQL connection supplied in `DATABASE_URL` (credentials omitted); pytest created and dropped its dedicated test database. The commands below show the environment assignments exported once before the runs in their equivalent expanded form. All listed pytest commands exited 0.

Full acceptance verification:

```sh
TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv uv run --no-sync pytest -q tests/acceptance/w2_native
13 passed, 14 warnings in 16.75s
```

Frozen input verification:

```sh
sha256sum tests/acceptance/w2_native/test_native_issuance.py ACCEPTANCE.md
c0d3f68236b04077aa0cc1d38f2135b3d2049f2222b4d6a43a7e24ed5f7d87ce  tests/acceptance/w2_native/test_native_issuance.py
d9697283a05d78cbc2c592817dd05942a75694e09e4c345027c3420ee93ad79e  ACCEPTANCE.md
```

The native test digest matches ACCEPTANCE.md. The recorded document digest matches the latest recheck report.

## 1. Covered installment and date — PASS

```sh
TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv uv run --no-sync pytest -q tests/acceptance/w2_native -k coverage_due_dates_and_snapshot
6 passed, 7 deselected, 7 warnings in 9.56s
```

## 2. Eligibility and zero — PASS

```sh
TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv uv run --no-sync pytest -q tests/acceptance/w2_native -k zero_and_excluded_month
1 passed, 12 deselected, 2 warnings in 4.86s
```

## 3. Duplicate, stale and evidence — PASS

```sh
TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv uv run --no-sync pytest -q tests/acceptance/w2_native -k duplicate_stale_immutable_and_private
1 passed, 12 deselected, 2 warnings in 4.52s
```

## 4. Permissions and audited access — PASS

```sh
TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv uv run --no-sync pytest -q tests/acceptance/w2_native -k access_post_csrf_and_audit
1 passed, 12 deselected, 2 warnings in 4.62s
```

## 5. Failure and retry — PASS

```sh
TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv uv run --no-sync pytest -q tests/acceptance/w2_native -k failure_retry_is_atomic
1 passed, 12 deselected, 2 warnings in 4.34s
```

## 6. Isolation and logs — PASS

```sh
TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv uv run --no-sync pytest -q tests/acceptance/w2_native -k external_boundaries_and_logs
1 passed, 12 deselected, 2 warnings in 4.57s
```

## 7. Browser UI — PASS

```sh
TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv uv run --no-sync pytest -q tests/acceptance/w2_native -k preview_browser_dom
1 passed, 12 deselected, 2 warnings in 4.50s
```

## 8. Concurrent confirmation — PASS

```sh
TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv uv run --no-sync pytest -q tests/acceptance/w2_native -k parallel_confirmation_postgresql
1 passed, 12 deselected, 2 warnings in 4.79s
```

The concurrency selection ran on PostgreSQL, not SQLite; its database-vendor guard passed.

## 9. Approved layout and sample contract — PASS

```sh
TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv uv run --no-sync pytest -q tests/acceptance/w2_example
21 passed, 1 warning in 20.53s
```

Independently inspected the lead-provided one-page images `/data/applications/home/linards/.hermes/cache/scratch/mms-w2-plan-review-2n_oxmal/invoice.png` and `/data/applications/home/linards/.hermes/cache/scratch/mms-w2-native-review-hjsb2s3s/native-invoice.png`. Both show matching structural placement for the club logo and issuer block, invoice metadata, child field, item table, totals and bank-transfer block. Sample and native test-series notices intentionally differ. This is a structural visual comparison, not legal or accounting approval.

## 10. Migration overlap and scope — PASS for the standalone candidate

Commands and trimmed observations:

```sh
git diff --stat f0e9577
git diff f0e9577 --name-status
# 19 files changed, 3557 insertions(+), 2 deletions(-); billing, audit,
# configuration, templates, tests and task documentation.

cat /data/applications/home/linards/projects/fk-cesis-mms/apps/billing/migrations/0016_billinginvoice_covered_month.py
# 0016 depends on 0015; adds nullable BillingInvoice.covered_month DateField
# and backfills it from due_date.

TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv uv run --no-sync python manage.py shell -c 'from django.db.migrations.loader import MigrationLoader; g=MigrationLoader(None).graph; print("\n".join(str(x) for x in g.forwards_plan(("billing", "0017_native_issuance")) if x[0] == "billing"))'
# ... ('billing', '0015_billingrecord_scheduled_installment_count')
# ('billing', '0017_native_issuance')
```

A separate `TIME_ZONE=Europe/Riga PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv uv run --no-sync python manage.py showmigrations billing --plan` exited 1: `FATAL: database "w2_accept" does not exist`; the offline graph above provides the standalone migration order. Pytest successfully created and dropped its own test database.

Read-only inspection of the owner migration and schedule writer and of `/tmp/opencode/w2-combined` confirms the reported disposable arrangement: owner 0016 plus its model field, with 0017 depending on 0016. The latest dated TEST-REPORT.md recheck at 7296fcd reports no migration drift, four passing database-level covered-month probes, and 437 passing combined-schema tests. Those combined tests are prior tester evidence, not rerun here. Its recheck supersedes and closes the earlier BUG-1 failure. The owner's schedule writer and complete uncommitted changes were not part of that limited rehearsal: separately combine and review the full owner work on dev, make 0017 depend on 0016, coordinate with the owner, and rerun migrations, covered-month regressions and full integration checks before any integration. No merge was performed.

The base diff and settings review show a blank-by-default test series and local billing/audit/UI changes; no delivery or production activation, provider retirement, payment, parent portal, infrastructure change, or provider data migration is included. The test report's remaining observations on conventional evidence immutability and silently ambiguous obligations remain review limitations; the contract does not establish every mutation path, direct socket blocking or legal readiness.

OVERALL: PASS
