# W2 native invoicing in Admin Hub

Baseline: committed local dev 111f2ff. The developer's checkout has independent
uncommitted work. Leave it alone and make changes only in this harness worktree.

## Outcome

Staff can operate the existing TEST-only native issuance and delivery flow entirely
from Admin Hub. From an application payment page under /hub/, staff select an
eligible monthly installment, preview, confirm, download the stored test PDF,
request synthetic delivery, see its outcome and return to Hub billing. Use normal
Hub navigation and Latvian UI. Existing Django billing configuration and settings
remain available in Django admin and environment variables. Parents use the
existing /portal/ flow.

## Scope

- Keep the existing single-installment workflow and reuse the native billing
  services, financial transaction, already-existing permissions, CSRF, audit,
  eligibility rules and gates. Hub must not be a second implementation of billing.
  Do not merely link staff to a Django-admin or standalone confirmation page.
  Reuse views/templates through shared helpers or Hub presentation where appropriate.
  Use a server-derived Hub return route. Authorize the requested record in the
  context of its application. Downloads remain no-store, permissioned and audited.
- Show a PDF link for a stored issued document and a delivery status or action
  using the same persisted state and distinct permissions. Repeated confirmation
  must use the existing PDF and repeated delivery must not enqueue a second attempt.
  The parent should still retrieve the same PDF after synthetic delivery.
- Keep default-off gates, the TEST series, verified .invalid recipients and
  hardwired locmem delivery. No new config surface, live mail, payment service,
  migrations, batch flow, provider retirement, production access, push or deploy.
  Invoice Ninja was never used in production; no import, migration or history work.
  Preserve existing legacy workflows and direct staff URLs.
- Make the native Hub entry/context discoverable on the existing application
  billing surface. A native global work queue is outside the scope of this
  single-record slice. Prefer a small change that fits both committed dev and the
  checkout's pending Hub changes.

## Acceptance and execution

First produce a fresh ACCEPTANCE.md and executable tests under
tests/acceptance/w2_hub/ before product changes. Keep pre-existing frozen W2
acceptance folders untouched. Include a headless Chromium pytest subprocess
covering the actual Hub entry and rendered confirmation/action UI, plus an
end-to-end Django HTTP test from Hub entry through the PDFs, synthetic delivery
and parent portal with synthetic data. Cover gate/permission denial, prohibited
cross-application access, and duplicate protection. Avoid synthetic mocks of
business behavior under test. Retain the existing W2 strict suites and run the
relevant Hub/billing regression and Ruff checks. Record actual observed evidence.

Run from the task worktree using uv run pytest, or set UV_PROJECT_ENVIRONMENT to
the existing primary repo .venv and use uv run --no-sync. Use only disposable
PostgreSQL 18 (an isolated loopback Docker container if needed, explicit
DATABASE_URL, unique Django test database, no simultaneous runners on that DB).
W2_STRICT_ACCEPTANCE=1 and W2_CHROME_HEADLESS_SHELL should be used for final
acceptance. The installed browser is available under the Playwright cache.
Do not read the primary checkout's .env or production data. Before writing any
final acceptance verdict confirm the commands ran on PostgreSQL, Chromium was
exercised, and test skips are zero. The lead owns integration.
