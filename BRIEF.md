# W2 Hub and parent portal UAT fixes

Owner reported the basics work on the local demo. Base is committed dev at
d1b62c1. Leave the primary checkout and all its pending changes alone. Use the
single isolated harness worktree.

1. On the per-application Hub payment page, once the existing valid native TEST
   series is enabled, remove the Invoice Ninja card entirely: badge, older
   invoice table or schedule preview, and provider push/confirm button from the
   screenshot. This must not depend on issue permission, delivery permission or
   having a record: staff in the native pilot should never be offered the legacy
   action in that view. Preserve existing behavior with native mode off. Do not
   retire provider services or touch the global legacy queue or related data.
   Make the native card use the invoice step cleanly with no duplicate number.
2. On /portal/, display invoice number, child, covered month, issue date, due
   date, amount and currency prominently in the visible card for each accepted
   native test delivery, with the same PDF link and payment status unverified.
   Use persisted issued facts, avoid internal/debug details and duplicate "no
   invoices" copy when native invoices exist. Keep delivery/ownership/integrity
   gates and existing legacy rows exactly as before. No new settings or schema.
3. No batch implementation. FIN-01 plans a staff-reviewed issue batch and
   treats sending separately. Unattended scheduling is not in this UAT slice.
   No real emails, credentials, production data, push or deployment.

First freeze a fresh ACCEPTANCE.md and executable tests under
tests/acceptance/w2_portal_polish/. Keep all existing W2 acceptance tests
unchanged. Test mode on (including staff without issuance capability, persisted
provider rows, and preview case), mode off, authenticated parent visible facts,
and a separate account that gets neither invoice details nor the PDF. Include
headless Chromium invoked by pytest subprocess for the actual staff and parent
rendered HTML. Reuse existing W2 synthetic fixtures and settings, with no business
mocking for the change. Focus regressions on existing W2 tests and affected Hub
and parent portal checks, with Ruff and migration drift; evidence must use
disposable PostgreSQL 18 and real Chromium, no skips. Use uv run --no-sync with
UV_PROJECT_ENVIRONMENT pointing to the existing primary .venv when set. Never
read the primary .env. The harness must use the explicitly pinned role model.
Lead owns integration and can re-point the demo only after acceptance, preserving
its synthetic data and excluding other local checkout changes.
