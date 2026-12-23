# Admin Hub Agreement PDF Implementation Plan

**Goal:** Staff prepare and download local agreement PDFs without refreshing or marking them sent. Staff email PDFs themselves.

**Architecture:** Keep the existing registration admin review action as the sole writer; enhance generation and retry forms with JavaScript and read current PDF status through a permissioned Hub GET. Reuse the existing worker, frozen snapshots, and authorized download route.

**Tech stack:** Django templates and admin, django-q2, WeasyPrint, vanilla JavaScript, pytest.

## Constraints

- Change the default backend for newly created agreements to `local`; preserve explicit overrides and stored backend on existing agreements. No backfill, provider shutdown, or deployment.
- Remove the Hub send action for all backends. Preserve historical sent data and legacy Django admin workflows. A ready local agreement can go directly from generated to signed after staff upload the signed artifact and meet existing billing guards.
- Generation and retry never send mail, change agreement lifecycle state, or bill. Existing signing notifications are outside this change.
- Do not add a queue, dependency, migration, public document URL, or sensitive status payload.

## 1. Regression coverage (TDD)

- [ ] Add failing tests under `tests/admin_hub/` for no Hub send action, generation starting from the existing action without notification, status moving from pending to ready, and failure/retry. Cover denied access, stale/replaced agreement identity, and private/no-store status responses. Verify focused tests fail for missing behavior.
- [ ] Add a test of the unset/blank setting default and explicit override. Pin legacy-specific test fixtures to `docuseal` where a prior implicit default was part of setup, not the behavior under test.

## 2. Implement and verify

- [ ] `apps/registrations/admin.py`: for existing CSRF- and change-permission-protected `generate_pdf`/`retry_pdf` actions, accept explicit AJAX requests and return success or a localized safe error. Bind enhanced requests to the agreement ID rendered in the form. Preserve normal form redirects and messages.
- [ ] `apps/admin_hub/views.py`, `urls.py`: expose permission-checked GET for local status, scoped to current application and agreement ID; return no-store status/control data, no PDF contents or private metadata. Share presentation logic with initial rendering. Do not fetch or hash PDF bytes on each poll; existing download endpoint remains authoritative.
- [ ] `templates/admin_hub/agreement.html`, scoped Hub JS/CSS: show `Sagatavot PDF`, a localized accessible spinner while pending, a retryable failure state, and an enabled `Lejupielādēt` link automatically on completion. Start polling for existing pending jobs on load; stop on ready, failure, stale pending, timeout, or request error and provide recovery guidance. Retain normal POST fallback. Staff instructions say to email the PDF manually.
- [ ] `apps/admin_hub/pipeline.py` and consumers: for local rows, step 4 reflects PDF readiness instead of handover; do not make manual send a prerequisite. Preserve legacy step history and offer existing legacy admin workflow without a Hub send form.
- [ ] `fk_cesis_mms/settings.py` and `.env.example`: default to `local` without changing deploy settings. Check for additional active code fallback defaults; do not change persisted model defaults for historical ORM records or migrations.
- [ ] Run focused tests plus a JS behavioral check for pending → ready without navigation and failure/retry. Run full suite and lint/type/migration checks. Review permissions, state changes, and unchanged legacy delivery independently.

## 3. Docs

- [ ] Update `docs/local-agreement-pdfs.md` and relevant active guidance. Distinguish code default from rollout authorization and preserve existing operational gates.
