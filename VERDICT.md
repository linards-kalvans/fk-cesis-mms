# W2 native TEST batch — final acceptance

Candidate: `989c135` on `hh/w2-native-invoice-batch`. Commands ran sequentially in this worktree using disposable PostgreSQL at `127.0.0.1:32776/w2_batch`, `W2_STRICT_ACCEPTANCE=1`, `W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell`, and `UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv`. Outputs are trimmed; all pytest runs had zero failures and skips. Warnings included the absent staticfiles directory and a WeasyPrint dependency deprecation.

1. **PASS — Preview, confirmation and replay**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_preview_confirm_replay_browser_and_no_egress
   1 passed, 2 warnings in 11.67s
   exit=0

   ```

2. **PASS — Authorization and configuration**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_permission_csrf_and_series
   1 passed, 2 warnings in 4.69s
   exit=0

   ```

3. **PASS — Stale and failed rows recover safely**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_stale_and_failure_recovery
   1 passed, 2 warnings in 5.95s
   exit=0

   ```

4. **PASS — Concurrent individual issuance**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_concurrent_individual_and_batch_postgresql
   1 passed, 2 warnings in 4.69s
   exit=0

   $ psql "$DATABASE_URL" -Atc 'SHOW server_version'
   18.6
   exit=0

   ```

5. **PASS — Existing individual, synthetic delivery and owner privacy**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_native tests/acceptance/w2_delivery tests/acceptance/w2_hub tests/acceptance/w2_portal_polish
   32 passed, 30 warnings in 36.86s
   exit=0

   ```

6. **PASS — Quality and scope**

   ```text
   $ uv run --no-sync ruff check .
   All checks passed!
   exit=0

   $ uv run --no-sync python manage.py makemigrations --check --dry-run
   No changes detected
   exit=0

   ```

   Scope review against `BRIEF.md` used `git diff de07126..HEAD` and the following changed-path list. The product changes add batch issuance and Hub presentation; no new scheduler, batch sending, legal numbering, real mail, payment reconciliation, Invoice Ninja removal, or provider migration was found.

   ```text
   $ git diff --name-status de07126..HEAD
   M	ACCEPTANCE.md
   M	IMPLEMENTATION.md
   M	apps/admin_hub/native_views.py
   M	apps/admin_hub/urls.py
   M	apps/admin_hub/views.py
   A	apps/billing/native_batch.py
   A	docs/superpowers/plans/2026-12-14-w2-native-batch-issuance.md
   M	templates/admin_hub/invoices.html
   A	templates/admin_hub/native_batch_preview.html
   A	templates/admin_hub/native_batch_result.html
   A	tests/acceptance/w2_batch/test_batch.py
   A	tests/admin_hub/test_hub_native_batch.py
   ```

7. **PASS — Real browser form journey**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_browser_submits_selection_and_confirmation
   1 passed, 2 warnings in 6.65s
   exit=0

   ```

8. **PASS — Baseline authentication**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_baseline_hub_entry_authenticated
   1 passed, 2 warnings in 4.11s
   exit=0

   ```

9. **PASS — Browser harness baseline and CSRF**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_batch/test_batch.py::test_browser_baseline_authenticated_and_csrf
   1 passed, 2 warnings in 5.10s
   exit=0

   ```

OVERALL: PASS
