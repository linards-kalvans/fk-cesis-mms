# W2 Hub and parent portal UAT final acceptance

Candidate: `b7fa2a8` on `hh/w2-invoice-uat-polish`, in this worktree. Strict acceptance was enabled (`W2_STRICT_ACCEPTANCE=1`); `UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv`. Browser: `/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell`. Database: disposable PostgreSQL, separate Django test database. No primary `.env` was read. Outputs below are trimmed; all reported pytest results have zero failures and skips.

1. **PASS**
   ```text
   uv run --no-sync pytest -q tests/acceptance/w2_portal_polish/test_polish.py::test_native_hub_preview_and_legacy_rows
   1 passed, 2 warnings in 4.76s
   ```
   Chromium was invoked by the test with `check=True`.

2. **PASS**
   ```text
   uv run --no-sync pytest -q tests/acceptance/w2_portal_polish/test_polish.py::test_native_mode_without_issue_permission_or_record
   1 passed, 2 warnings in 4.04s
   ```

3. **PASS**
   ```text
   uv run --no-sync pytest -q tests/acceptance/w2_portal_polish/test_polish.py::test_legacy_mode_preserves_preview_and_persisted_rows
   1 passed, 2 warnings in 3.88s
   ```
   Repeated in isolation after an overlapping, interrupted regression attempt produced a database teardown warning.

4. **PASS**
   ```text
   uv run --no-sync pytest -q tests/acceptance/w2_portal_polish/test_polish.py::test_parent_issued_facts_visibility_and_ownership
   1 passed, 2 warnings in 5.19s
   ```
   Chromium was invoked by the test with `check=True`.

5. **PASS**
   ```text
   uv run --no-sync pytest -q tests/acceptance/w2_portal_polish/test_polish.py::test_legacy_parent_rows_remain_visible
   1 passed, 2 warnings in 4.56s
   ```

6. **PASS**
   ```text
   uv run --no-sync pytest -q tests/acceptance/w2_portal_polish tests/acceptance/w2_native tests/acceptance/w2_delivery tests/acceptance/w2_example tests/acceptance/w2_hub tests/admin_hub tests/billing tests/registrations
   2214 passed, 1154 warnings in 333.04s (0:05:33)
   exit=0

   psql "$DATABASE_URL" -Atc 'SHOW server_version'
   18.6
   ```
   Strict mode was enabled and the PostgreSQL 18 assertion and concurrency checks ran. An earlier overlapping regression attempt was interrupted; the result above is the complete standalone rerun.

7. **PASS**
   ```text
   uv run --no-sync ruff check .
   All checks passed!

   uv run --no-sync python manage.py makemigrations --check --dry-run
   No changes detected

   git diff --stat d1b62c1 HEAD
   10 files changed, 403 insertions(+), 222 deletions(-)

   git diff --name-status d1b62c1 HEAD
   M ACCEPTANCE.md
   M BRIEF.md
   M IMPLEMENTATION.md
   M apps/admin_hub/native.py
   M apps/billing/parent_portal.py
   M templates/admin_hub/billing.html
   M templates/registrations/parent_portal.html
   A tests/acceptance/w2_portal_polish/test_polish.py
   M tests/admin_hub/test_hub_native.py
   M tests/billing/test_native_delivery.py

   git diff d1b62c1 HEAD -- apps/admin_hub/native.py apps/billing/parent_portal.py templates/admin_hub/billing.html templates/registrations/parent_portal.html
   [trimmed: native-series visibility, issued member name and due date, portal facts and empty-state presentation]
   ```
   Inspection found no changes to existing W2 acceptance tests, settings, schema, batch or scheduling, delivery, credentials or provider retirement. No production data was accessed, and no push or deployment was performed during acceptance. Integration and demo changes remain subject to the separate lead-owned gate.

OVERALL: PASS
