# W2 D3 local synthetic delivery recovery final acceptance

Product candidate `7076473` on `hh/w2-d3-delivery-recovery`. The checked-out commit `d0aafde` adds only the independent evidence in `TEST-REPORT.md` relative to the product candidate. I read that report and the frozen `ACCEPTANCE.md` and ran the commands below independently from the task worktree. The report's 4,047-test full-suite run applies to `60df259`. This round covers the frozen acceptance commands and the focused regression on `7076473`.

The launcher supplied the disposable PostgreSQL container `mms-w2-d3-final-acceptance` (`postgres:18-alpine`), with `DATABASE_URL` targeting `127.0.0.1:32778/w2_accept`. It also supplied `W2_STRICT_ACCEPTANCE=1`, `UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv`, and `W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell`. No primary `.env` was used.

The host lacks `psql`, so the version command used the container client. The second command independently confirmed the server version over the launcher-exported connection.

```text
$ docker exec mms-w2-d3-final-acceptance sh -c 'export DATABASE_URL="postgresql://$POSTGRES_USER:$POSTGRES_PASSWORD@127.0.0.1:5432/$POSTGRES_DB"; psql "$DATABASE_URL" -Atc "SHOW server_version"'
18.6
$ uv run --no-sync python -c 'import os, psycopg; c=psycopg.connect(os.environ["DATABASE_URL"]); print(c.execute("SHOW server_version").fetchone()[0]); print(c.info.host, c.info.port, c.info.dbname); c.close()'
18.6
127.0.0.1 32778 w2_accept
$ "$W2_CHROME_HEADLESS_SHELL" --version
Google Chrome for Testing 158.0.8127.18
```

The pytest excerpts retain the result summaries and omit warning details. Full command output is in the temporary run log `/tmp/w2-d3-resumed-acceptance.FosINa`.

Every command below exited 0. Every pytest command completed with zero failures and zero skips.

1. **PASS — Known rejection, retry and privacy**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_recovery/test_recovery.py::test_known_rejection_retry_owner_and_replay
   1 passed, 2 warnings in 5.25s
   ```

2. **PASS — Audit precondition**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_recovery/test_recovery.py::test_audit_failure_rolls_back_before_sink
   1 passed, 2 warnings in 5.21s
   ```

3. **PASS — Ambiguity and redaction**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_recovery/test_recovery.py::test_ambiguity_close_and_legacy_no_resend
   1 passed, 2 warnings in 5.34s
   ```

4. **PASS — Stranded pending and late acknowledgement**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_recovery/test_recovery.py::test_stranded_pending_threshold_and_late_ack
   1 passed, 2 warnings in 5.04s
   ```

5. **PASS — Authorization and execution-time gates**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_recovery/test_recovery.py::test_permissions_csrf_gate_series_and_revalidation
   1 passed, 2 warnings in 5.05s
   ```

   I inspected `apps/admin_hub/native_views.py`, `apps/billing/native_views.py`, `apps/billing/native_delivery.py`, and the configured CSRF middleware. The views require the delivery gate and a staff capability. Recovery-only requests require an in-scope TEST invoice with a durable attempt before dispatch. Retry requires both recovery and delivery permissions, and close requires recovery permission. The service rechecks the gate and TEST series. Retry re-derives an active recipient on a `.invalid` domain with verification for its current address, the validated HTTPS `SITE_URL` origin, and the canonical PDF with a matching SHA-256 digest before reserving or sending.

6. **PASS — Concurrent retry**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_recovery/test_recovery.py::test_concurrent_retry_postgresql
   1 passed, 2 warnings in 5.01s
   ```

   The test asserts the Django connection is PostgreSQL and checks that two simultaneous requests retain one durable intent and call the sink once.

7. **PASS — Real browser journey**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_recovery/test_recovery.py::test_browser_hub_recovery_journey
   1 passed, 3 warnings in 6.41s
   ```

   The pinned Chromium subprocess exited successfully. The test verifies the authenticated Hub journey submits the CSRF-protected close form, displays closure, and sends no message.

8. **PASS — Existing behavior and local quality**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_native tests/acceptance/w2_delivery tests/acceptance/w2_hub tests/acceptance/w2_portal_polish tests/acceptance/w2_batch
   39 passed, 36 warnings in 48.24s
   $ uv run --no-sync ruff check .
   All checks passed!
   $ uv run --no-sync python manage.py makemigrations --check --dry-run
   No changes detected
   ```

   I reviewed the product diff and the W2 plan and status documentation. The freeze comparison `git diff --name-only 16abb2b..7076473 -- ACCEPTANCE.md BRIEF.md tests/acceptance/w2_recovery` produced no output. `git diff --check 16abb2b..7076473` also produced no output. The plan documents the 30-day threshold measured from the current reservation and the local synthetic boundary. The delivery sink still uses in-memory mail. The diff contains no live delivery, scheduler, batch sending, payment mutation, production activation or deployment change. DEC-7 remains open.

9. **PASS — Combined acceptance and independent reviews**

   ```text
   $ uv run --no-sync pytest -q tests/acceptance/w2_recovery
   7 passed, 8 warnings in 13.94s
   ```

   I read both independent follow-up logs. Each exited 0 and approved the final delta `0faea58..7076473`. They confirm the uniform recovery-only 404 before dispatch and preserve the existing sender and PDF permission boundaries. [Code review](../../tasks/w2-d3-delivery-recovery/logs/review-followup-20261214-211024.log) · [Security review](../../tasks/w2-d3-delivery-recovery/logs/security-followup-20261214-211035.log)

10. **PASS — Additional DEBUG-enabled recovery-only regression**

   ```text
   $ env DJANGO_DEBUG=True uv run --no-sync pytest -q tests/billing/test_native_delivery_recovery.py::test_recovery_only_history_get_is_limited_to_test_documents_with_attempts
   1 passed, 1 warning in 5.20s
   ```

   With Django DEBUG enabled, the test verifies the same plain 404 on both routes for recovery-only GET and CSRF-valid POST when the document is missing, is outside the TEST series, or has no attempt. It also checks in-scope history and closure, PDF denial for recovery-only staff, and the existing sender and issuer behavior. The prior direct URL finding is resolved.

OVERALL: PASS
