# W2 D3 — local native synthetic delivery recovery (implementation report)

Local synthetic / TEST-only increment; review and independent acceptance are pending.
No real mail, provider, worker/scheduler change, batch sending, live approval, payment
state, invoice numbering, production access, deployment or activation is included.
`ACCEPTANCE.md` and `tests/acceptance/w2_recovery/test_recovery.py` are unchanged.

## What changed

### Product code

1. **`apps/billing/models.py` — durable history and recovery state.**
   - `NativeInvoiceDeliveryAttempt.Status` gains `rejected` (proven pre-acceptance
     refusal) and `closed` (staff acknowledgement without another send); `failed`
     and `unknown` remain the ambiguous outcomes.
   - `NativeInvoiceDeliveryAttempt` gains `reserved_at` (when the *current*
     reservation was committed; set on the initial intent and re-set on the one
     permitted retry) and `retried_at` (set once, in the same committed
     reservation as that retry, so the original rejection can never invoke a
     second send even when the retry itself is rejected).
   - New append-only `NativeInvoiceDeliveryEvent` (attempt FK, `kind`,
     `outcome_code`, `actor`) records one row per transition. Its `token`
     property exposes the English history tokens (`reserved`, `rejected`,
     `synthetic accepted`, `failed`, `unknown`, `closed`).
   - `NativeInvoiceDocument.Meta.permissions` adds
     `recover_native_invoice_delivery`.
   - Migration `apps/billing/migrations/0019_alter_nativeinvoicedocument_options_and_more.py`
     is additive (choices/labels, two nullable intent fields, one history table,
     one permission).

2. **`apps/billing/native_delivery.py` — recovery service.**
   - `RECOVERY_PERMISSION = "billing.recover_native_invoice_delivery"`;
     `STRANDED_PENDING_DAYS = 30`; `VerifiedSinkRejection` (deterministic sink
     seam, `outcome_code = "sink_verified_rejection"`);
     `user_can_recover` / `user_can_use_delivery_surface`.
   - `deliver()` keeps its single-send contract and now distinguishes, from the
     sink seam, a *proven* pre-acceptance refusal (`rejected`) from any other
     exception (`failed`) and an uncertain result (`unknown`). Only `rejected`
     is retryable; a legacy `failed` row is never retryable.
   - `reserve_intent()` now stamps `reserved_at` and records a `reserved`
     history row in the same committed transaction as the audit.
   - `retry_attempt()`: requires recovery *and* delivery capability, the
     default-off gate and the TEST series; under
     `select_for_update()` + `transaction.atomic(durable=True)` it re-reads the
     attempt by `attempt_id` and document, refuses unless
     `retry_allowed(attempt)` (`rejected` and `retried_at is None`), re-derives
     every cleared input (`prepare()`: verified `.invalid` recipient, approved
     `SITE_URL` link, hash-verified canonical PDF), sets `retried_at` and
     `reserved_at`, records a history row and the redacted `retry_reserved`
     audit, and only after that commit calls the sink once. The original
     `requested_by` is never overwritten. A failed reservation audit rolls the
     whole reservation back.
   - `close_attempt()`: requires the recovery capability, gate and TEST series;
     under the same row lock it refuses `accepted`, `closed` and a fresh
     `pending`, and closes `failed` / `unknown` / `rejected` or a stranded
     `pending`. Records `closed_without_send` and a `closed` history row plus the
     redacted `closed` audit in one committed transaction. A legacy row without
     history first records its prior classification (`failed`/`unknown`/
     `reserved`/… with its original outcome code) so closing never erases it.
   - `is_stranded()` / `reservation_moment()`: the 30-day threshold ages the
     **current** reservation (`reserved_at`, falling back to `created_at` for
     legacy rows), so a fresh retry of an old intent cannot be closed.
   - `_settle()`: runs under the same attempt row lock in a transaction, commits
     state and history together, never reopens a `closed` attempt or downgrades
     an `accepted` one with a late ambiguous/rejected outcome, preserves a
     genuine late acceptance (upgrading `closed` → `accepted` while keeping the
     closure event), and never duplicates an acceptance event.
   - `recovery_actions()` is the single capability/state-gated source for the
     rendered actions. Logs stay redacted (no recipient, link, PII, free text or
     raw exception).

3. **`apps/billing/native_views.py` — shared staff surface.**
   - `delivery_response()` POST accepts only `action=deliver|retry|close` (absent
     = `deliver`, preserving old callers) plus `attempt_id` for recovery; an
     unknown action is 400, a mismatched/absent attempt is 409 from the service.
     GET passes the history rows and action flags to the template.
   - Only a viewer with the delivery capability receives the synthetic recipient
     in context; a recovery-only viewer gets it redacted
     (`recipient_redacted`).
   - `native_invoice_delivery` (direct staff endpoint) accepts either the
     delivery or the recovery capability; the service re-checks both.

4. **`apps/admin_hub/native_views.py`, `apps/admin_hub/native.py`,
   `templates/admin_hub/billing.html`.** The Hub delivery route allows the
   delivery-or-recovery surface; the Hub billing row always links to the
   delivery page ("Piegādes vēsture") when the viewer has either capability, so
   the issued invoice's durable history is reachable in every state.

5. **`templates/admin_hub/native_delivery.html`, `templates/billing/native_delivery.html`.**
   Show the attempt status, the durable history tokens, the single retry form
   (`action=retry`, CSRF, `attempt_id`) when permitted and the explicit close
   form (`action=close`, CSRF, `attempt_id`) when closable, the stranded-pending
   explanation, and a redacted recipient for recovery-only viewers. A CSRF token
   is always present for an existing attempt.

### Tests and docs

6. **`tests/billing/test_native_delivery_recovery.py` (new, 29 tests).**
   Capability split; retryable/closable state matrix; 30-day stranded threshold;
   verified rejection recorded and never auto-retried; retry reserves → audits →
   sends the same canonical PDF to the verified synthetic recipient → replay
   never resends; audit failure rolls reservation back; ambiguous `failed`/
   `unknown` never retried; legacy `failed` never retryable; execution-time
   revalidation (series, tampered PDF, `SITE_URL`, recipient); both capabilities
   and the gate; ambient-transaction refusal; closure is explicit/no-send/no
   acceptance and redacted; fresh vs stranded pending; late acknowledgement
   preserved and never resends; close audit failure rollback; unknown action /
   attempt refusal; Hub billing link in every state; regression tests for the
   three review findings: at most one retry with original `requested_by`
   preserved even when the retry rejects, reservation-aged stranded threshold
   after a retry, atomic settlement with no reopen/downgrade and preserved late
   acceptance, legacy prior classification on closure, and recovery-only
   recipient redaction.

7. **Docs.** `docs/w2-native-billing-delivery-plan.md` (D3 local recovery
   behavior, threshold, evidence, limits, DEC-7 open) and `AGENTS.md` Current
   Status entry updated; this `IMPLEMENTATION.md` rewritten (the previous D2
   batch report remains in Git history).

## Follow-up (candidate delta after independent review)

The independent review approved the candidate and found a normal-path usability
gap: recovery-only staff (the `billing.recover_native_invoice_delivery`
capability without delivery/issuance) had no discoverable path to an issued
TEST invoice's delivery history.

- **Hub billing page** (`apps/admin_hub/native.py`, `templates/admin_hub/billing.html`):
  when the viewer has the recovery capability and the local delivery gate is
  on, a narrow "Piegādes vēsture" card lists only issued **TEST** documents that
  already have a delivery attempt, each linking to the existing application-
  scoped delivery history page. It shows no issuance preview form, no PDF
  download link, no initial-send button and never non-TEST documents or
  documents without an attempt. Issue-capable viewers keep the unchanged full
  panel (and do not get a duplicate card). With the gate off the card is
  absent; a staff member without the recovery capability sees nothing.
- **Django billing-record admin page** (`apps/billing/admin.py`,
  `templates/admin/billing/billingrecord/change_form.html`): a recovery-only
  viewer who can view that admin page (Django admin permission check) gets the
  same narrow TEST-with-attempt delivery-history list (`billing:native-delivery`
  links). `BillingRecordAdmin.get_fields` now omits the `native_issuance`
  fieldset field for non-issuers — view-only admin users receive every fieldset
  field as read-only, so filtering the fieldset (not just `readonly_fields`) is
  what keeps issuance preview/download links from rendering for a
  recovery-only or other non-issuing viewer. No new permission is granted to
  anyone; every service/view check is unchanged.
- **Focused regression tests added** in
  `tests/billing/test_native_delivery_recovery.py` (now 32 tests):
  recovery-only Hub discovery is narrow/gated/does not widen issuance or PDF
  download and leaves the issuer panel unchanged; recovery-only Django admin
  discovery is narrow/gated and the admin page stays 403 without the
  billing-record view permission; a retry/close posted with an attempt ID that
  belongs to another invoice is refused (`unknown_attempt`, 409) at the view and
  service with no sink call and no change to the other invoice's attempt.

### Candidate-delta evidence (2026-12-14 follow-up, disposable PostgreSQL 18.6)

Same disposable setup (`127.0.0.1:32791/w2_recovery`, `W2_STRICT_ACCEPTANCE=1`,
pinned Chromium 1254). Zero failures/skips.

```text
$ uv run --no-sync pytest -q tests/billing/test_native_delivery_recovery.py
32 passed, 22 warnings in 20.63s

$ uv run --no-sync pytest -q tests/billing/test_native_delivery_recovery.py tests/billing/test_native_delivery.py tests/billing/test_native_issuance.py tests/admin_hub/test_hub_native.py tests/billing/test_billing_admin.py tests/acceptance/w2_recovery
165 passed, 106 warnings in 84.69s

$ uv run --no-sync pytest -q tests/acceptance/w2_native tests/acceptance/w2_delivery tests/acceptance/w2_hub tests/acceptance/w2_portal_polish tests/acceptance/w2_batch
39 passed, 36 warnings in 48.27s

$ uv run --no-sync ruff check .
All checks passed!

$ uv run --no-sync python manage.py makemigrations --check --dry-run
No changes detected

$ uv run --no-sync mypy .
Only the two pre-existing tests/admin_hub/test_hub_native.py:65,69 reverse() errors (baseline); no new errors.
```

Frozen acceptance (`ACCEPTANCE.md`, `tests/acceptance/**`) is unchanged. The
full project suite was not run in this follow-up; independent testing and final
acceptance run separately.

## Files touched

- `apps/billing/models.py`
- `apps/billing/native_delivery.py`
- `apps/billing/native_views.py`
- `apps/billing/migrations/0019_alter_nativeinvoicedocument_options_and_more.py` (new)
- `apps/admin_hub/native.py`
- `apps/admin_hub/native_views.py`
- `apps/billing/admin.py`
- `templates/admin_hub/native_delivery.html`
- `templates/admin_hub/billing.html`
- `templates/billing/native_delivery.html`
- `templates/admin/billing/billingrecord/change_form.html`
- `tests/billing/test_native_delivery_recovery.py` (new)
- `docs/w2-native-billing-delivery-plan.md`
- `AGENTS.md`
- `IMPLEMENTATION.md`

Untouched: `ACCEPTANCE.md`, `tests/acceptance/**` (frozen), `VERDICT.md`,
existing acceptance suites and expected assertions.

## Local behavior summary

- Statuses: `pending`, `accepted`, `rejected`, `failed`, `unknown`, `closed`.
- Retry is allowed only for `rejected` **and** `retried_at is None` (at most one
  explicit retry of the original rejection). Retry needs
  `billing.recover_native_invoice_delivery` **and** `billing.deliver_native_invoice`.
- Close needs `billing.recover_native_invoice_delivery`; allowed for `failed`,
  `unknown`, `rejected`, and `pending` only when older than **30 days** from the
  current reservation (`reserved_at`). Refused for `accepted`, `closed` and a
  fresh `pending`.
- Settlement is atomic under the attempt row lock; late ambiguous/rejected
  outcomes never reopen `closed` or downgrade `accepted`; a genuine late
  acceptance is preserved. Closing a legacy row with no history records its
  prior classification first.
- Audit: existing `native_invoice_delivery` action with redacted outcomes
  (`reserved`, `rejected`, `retry_reserved`, `accepted`, `failed`, `unknown`,
  `closed`) and metadata keys `series`, `number`, `covered_month`, `outcome`.
- Limits: local synthetic in-memory sink only; no real mail/provider/worker/
  scheduler/batch/live approval/payment/numbering/deployment; DEC-7 live policy
  remains open.

## Exact commands to run tests

All commands are run from the repository root with a disposable PostgreSQL 18
database (never the primary `.env` / root DB). Example disposable database used
in this session: `postgres://w2_recovery:w2recovery@127.0.0.1:32790/w2_recovery`
(`psql "$DATABASE_URL" -Atc 'SHOW server_version'` → `18.6`).

```bash
export UV_PROJECT_ENVIRONMENT=/data/applications/home/linards/projects/fk-cesis-mms/.venv
export DATABASE_URL=postgres://<user>:<password>@127.0.0.1:<port>/<disposable_db>
export W2_STRICT_ACCEPTANCE=1
export W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell

# Focused unit tests (new recovery tests + existing delivery and Hub native tests)
uv run --no-sync pytest -q tests/billing/test_native_delivery_recovery.py
uv run --no-sync pytest -q tests/billing/test_native_delivery.py
uv run --no-sync pytest -q tests/admin_hub/test_hub_native.py

# Frozen D3 recovery acceptance (criterion 9 combined)
uv run --no-sync pytest -q tests/acceptance/w2_recovery

# Criterion 8 regression acceptance suites
uv run --no-sync pytest -q tests/acceptance/w2_native tests/acceptance/w2_delivery tests/acceptance/w2_hub tests/acceptance/w2_portal_polish tests/acceptance/w2_batch
uv run --no-sync ruff check .
uv run --no-sync python manage.py makemigrations --check --dry-run
```

Individual frozen criterion commands are listed in `ACCEPTANCE.md` (e.g.
`uv run --no-sync pytest -q tests/acceptance/w2_recovery/test_recovery.py::test_known_rejection_retry_owner_and_replay`).

## Evidence from this implementation session (2026-12-14)

Disposable PostgreSQL 18.6 at `127.0.0.1:32790/w2_recovery`; `W2_STRICT_ACCEPTANCE=1`;
pinned `chromium_headless_shell-1254`. Zero failures and zero skips in every run below.

```text
$ psql "$DATABASE_URL" -Atc 'SHOW server_version'   (via docker exec psql)
18.6

$ uv run --no-sync pytest -q tests/billing/test_native_delivery.py tests/billing/test_native_delivery_recovery.py tests/admin_hub/test_hub_native.py tests/acceptance/w2_recovery
99 passed, 82 warnings in 68.18s   (exit=0)
  = 47 existing delivery unit tests + 29 recovery unit tests
    + 16 Hub native unit tests + 7 frozen recovery acceptance tests

$ uv run --no-sync pytest -q tests/acceptance/w2_native tests/acceptance/w2_delivery tests/acceptance/w2_hub tests/acceptance/w2_portal_polish tests/acceptance/w2_batch
39 passed, 36 warnings in 54.41s   (exit=0)

$ uv run --no-sync ruff check .
All checks passed!   (exit=0)

$ uv run --no-sync python manage.py makemigrations --check --dry-run
No changes detected   (exit=0)

$ uv run --no-sync mypy .
2 errors: pre-existing tests/admin_hub/test_hub_native.py:65 and :69 (reverse() return Any), identical to baseline commit 16abb2b; no new errors introduced.
```

Not run in this implementation session: the full project suite (deliberately
deferred to the independent testing round) and any real mail/provider/browser
tunnel/deployment. Independent testing, code review, security review and final
`VERDICT.md` remain the next step; no push was performed.
