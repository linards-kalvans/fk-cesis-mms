# W2 Admin Hub native invoicing — final acceptance

Candidate: `fe53c1a`, branch `hh/w2-hub-native-invoicing`, base `111f2ff`. Commands were run sequentially in this worktree using `UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv`, `W2_STRICT_ACCEPTANCE=1`, and the dedicated disposable loopback PostgreSQL instance; `uv run --no-sync` is permitted by ACCEPTANCE.md. Pytest used its test database. Browser: `/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell`; `"$W2_CHROME_HEADLESS_SHELL" --version` produced `Google Chrome for Testing 158.0.8127.18`. All commands below exited 0. No product code was changed during acceptance.

1. **PASS — Hub journey and persisted evidence**
   ```text
   uv run --no-sync pytest -q tests/acceptance/w2_hub/test_hub_native.py::test_hub_journey_and_duplicate_protection
   1 passed, 2 warnings in 4.87s
   ```
2. **PASS — actual rendered browser UI**
   ```text
   uv run --no-sync pytest -q tests/acceptance/w2_hub/test_hub_native.py::test_browser_hub_entry_and_confirmation
   1 passed, 2 warnings in 4.77s
   ```
   The test launches the configured headless shell with `subprocess.run(..., check=True)`; its successful exit verifies the subprocess completed successfully.
3. **PASS — authorization, CSRF, gates and application isolation**
   ```text
   uv run --no-sync pytest -q tests/acceptance/w2_hub/test_hub_native.py::test_gates_permissions_csrf_and_application_scope
   1 passed, 2 warnings in 4.69s
   ```
4. **PASS — database prerequisite**
   ```text
   uv run --no-sync pytest -q tests/acceptance/w2_hub/test_hub_native.py::test_strict_database
   1 passed in 3.22s
   psql "$DATABASE_URL" -Atc 'SHOW server_version'
   18.6
   ```
5. **PASS — existing W2 behavior and regressions**
   ```text
   uv run --no-sync pytest -q tests/acceptance/w2_native tests/acceptance/w2_delivery tests/acceptance/w2_example tests/acceptance/w2_hub tests/admin_hub tests/billing
   995 passed, 530 warnings in 212.77s (0:03:32)
   ```
   Zero failures and zero skips. Warnings included the absent collected `staticfiles/` directory and a WeasyPrint HarfBuzz-Subset deprecation warning.
6. **PASS — static quality, schema drift and scope**
   ```text
   uv run --no-sync ruff check .
   All checks passed!
   uv run --no-sync python manage.py makemigrations --check --dry-run
   No changes detected
   git diff --name-only
   [no output]
   git diff --name-only 111f2ff..HEAD
   ACCEPTANCE.md
   BRIEF.md
   IMPLEMENTATION.md
   apps/admin_hub/native.py
   apps/admin_hub/native_views.py
   apps/admin_hub/urls.py
   apps/admin_hub/views.py
   apps/billing/native_views.py
   templates/admin_hub/billing.html
   templates/admin_hub/native_delivery.html
   templates/admin_hub/native_preview.html
   tests/acceptance/w2_hub/test_hub_native.py
   tests/admin_hub/test_hub_native.py
   ```
   Reviewed the implementation diff against BRIEF.md: no migration, settings surface, live mail, external payment integration, production access, deployment or provider retirement in the changes; Hub uses existing billing services, and direct staff URLs remain available.

Acceptance is local and test-only; it does not authorize integration or deployment.

OVERALL: PASS
