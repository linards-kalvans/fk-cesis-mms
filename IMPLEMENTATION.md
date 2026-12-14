# W2 D4 — native TEST invoice corrections and termination (implementation report)

Local synthetic / TEST-only increment. DEC-2 and DEC-4 remain open; no live legal, tax, refund, provider, email, deployment or activation behavior is included. Frozen `ACCEPTANCE.md` and `tests/acceptance/` were not modified.

## What changed

1. **Models and migrations**
   - `NativeInvoiceCorrection` (`credit` / `void` / `cancel`) stores billing record, covered month, optional issued document or materialized installment, positive amount, actor and required free-text reason. A partial unique constraint enforces one durable `cancel` event per `(billing_record, covered_month)`.
   - `NativeInvoicePaymentEvidence` stores immutable, document-bound synthetic payment-state attestations (`source_id`, `state`, actor).
   - `NativeInvoiceDocument.Meta.permissions` adds `billing.correct_native_invoice`.
   - `AuditEvent.Action` adds `native_invoice_correction`.
   - Additive migrations: `apps/billing/migrations/0020_alter_nativeinvoicedocument_options_and_more.py`, `apps/core/migrations/0016_alter_auditevent_action.py`.
2. **Correction service — `apps/billing/native_corrections.py`** (new)
   - `outstanding(document)`, `net_valid_allocations(document)` D5 hook, `effective_signed_opening_adjustments(document)` hook, one shared outstanding calculation.
   - TEST-only process-allowlisted evidence boundaries: `record_synthetic_zero_evidence`, `record_synthetic_payment_evidence`; both require the open correction gate and authorized actor; missing/conflicting/stale evidence fails closed.
   - Document correction preview/confirm with signed, actor-bound state fingerprint; credits up to outstanding, conservative void policy, stale/replay rejection, shared lock order (billing record ascending → issued documents ascending → correction rows ascending), and `append_correction_audit` transaction failure-injection point.
   - Termination preview/confirm for explicitly selected unissued materialized installments, derived covered months (no `BillingInvoice` materialized), and issued TEST documents (one verified full outstanding credit); requires discontinued member, saved/reached effective date, current discontinued linked agreement, and months strictly after the effective month.
   - Redacted audit metadata excludes free-text reasons, party names, personal identifiers, PDF bytes/hashes as content, and never logs reasons.
   - Shared D4/D5 lock order and void/credit policy documented in `docs/w2-native-corrections-design.md`.
3. **Issuance / obligations — `apps/billing/native_issuance.py`, `apps/billing/services.py`**
   - `installment_obligations` excludes durable derived `cancel` events for both single and batch issuance without materializing, erasing or rewriting unselected months.
   - `materialize_installments` snapshots `covered_month` on new rows; legacy rows with no snapshot keep due-month fallback while rows with a snapshot (including rolled dates) use the snapshot.
   - `create_discontinuation_adjustments` rejects selected `BillingInvoice` rows matching an issued native document before any mutation; empty selection and ordinary legacy targets continue unchanged.
4. **Delivery compatibility — `apps/billing/native_delivery.py`**
   - Initial reservation and retry acquire billing-record then document locks in the shared order and recheck absence of a void under lock before reserving intent/audit; a prior void blocks reservation and sink calls, while existing non-void recovery/original PDF access remains.
5. **Views, URLs, templates, settings**
   - Hub routes `admin_hub:native-correction` (application ID, document ID) and `admin_hub:native-termination-correction` (application ID, billing record ID); GET renders CSRF-protected forms (`data-d4-preview`), POST `intent=preview` returns a signed preview and POST `intent=confirm` consumes `preview_token`. Preview/confirm forms carry explicit action URLs, CSRF tokens, `data-d4-confirm`, amount/month/reason/expected-result details. Responses use `Cache-Control: no-store`.
   - Correction permission grants narrow read-only original facts/PDF access (Hub and direct download) without issuance permission.
   - New templates: `templates/admin_hub/native_correction.html`, `templates/admin_hub/native_termination_correction.html`.
   - Settings: `NATIVE_INVOICE_TEST_CORRECTIONS_ENABLED=False` default; `NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES={}` default.
6. **Focused developer tests**
   - New `tests/billing/test_native_corrections.py` (11 tests) covering evidence allowlist/gate/conflict, credit/void boundaries, replay/stale, allocation blocking, audit rollback, derived cancellation/obligations, issued full credit, stale/foreign termination selection, legacy discontinuation refusal, delivery-void ordering hook, permission/CSRF.

## Files touched

- Product: `apps/admin_hub/native_views.py`, `apps/admin_hub/urls.py`, `apps/billing/models.py`, `apps/billing/native_corrections.py` (new), `apps/billing/native_delivery.py`, `apps/billing/native_issuance.py`, `apps/billing/native_views.py`, `apps/billing/services.py`, `apps/core/models.py`, `fk_cesis_mms/settings.py`, `templates/admin_hub/native_correction.html` (new), `templates/admin_hub/native_termination_correction.html` (new), migrations `apps/billing/migrations/0020_...py` (new), `apps/core/migrations/0016_alter_auditevent_action.py` (new), `docs/w2-native-corrections-design.md` (new).
- Tests: `tests/billing/test_native_corrections.py` (new).
- Report: `IMPLEMENTATION.md`.

## Verification commands and actual results

Prerequisites exported: disposable PostgreSQL 18.6 (`DATABASE_URL`), `W2_STRICT_ACCEPTANCE=1`, pinned Chromium headless shell (`W2_CHROME_HEADLESS_SHELL`).

### Focused developer/unit tests

```bash
uv run --python 3.14 pytest -q tests/billing/test_native_corrections.py
uv run --python 3.14 pytest -q tests/billing tests/admin_hub tests/core
```

- `tests/billing/test_native_corrections.py`: **11 passed**, 0 skipped.
- `tests/billing tests/admin_hub tests/core`: **1083 passed**, 0 failures/skips.

### Frozen acceptance (criterion 12 + approved sample regression)

```bash
uv run --python 3.14 pytest -q tests/acceptance/w2_corrections tests/acceptance/w2_native tests/acceptance/w2_hub tests/acceptance/w2_batch tests/acceptance/w2_delivery tests/acceptance/w2_portal_polish tests/acceptance/w2_recovery tests/acceptance/w2_example
```

- **108 passed**, 0 failed/errors/skips on disposable PostgreSQL **18.6** and pinned Chromium (`tests/acceptance/w2_corrections` contributes 41 tests; all other frozen W2 regression suites pass unchanged).
- Criterion-12 command without `w2_example`: **87 passed**, 0 failed/errors/skips.
- Individual browser preview/confirm journey executed by frozen `test_browser_preview_has_amount_reason_and_confirmation` against live server and headless Chromium.

### Static / schema checks

```bash
uv run ruff check .
uv run mypy apps/billing/native_corrections.py apps/admin_hub/native_views.py apps/billing/native_views.py apps/billing/native_delivery.py apps/billing/native_issuance.py apps/billing/services.py tests/billing/test_native_corrections.py
uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
```

- Ruff: `All checks passed!`
- Mypy (touched files): `Success: no issues found in 7 source files` (full-repo mypy has pre-existing baseline annotation errors noted in prior reports).
- Django check: no issues; migration check: `No changes detected`.

## Risks / limits

- D4 is local synthetic TEST-only; live policy (DEC-2/DEC-4), legal numbering/tax/VAT, paid-invoice adjustments, refunds, receipt allocation/ledger (D5), bank import, provider writes, live email and deployment remain out of scope/open.
- Derived cancellation exclusion changes the common obligations calculation; existing legacy materialized rows keep stored amounts/due dates and snapshots are not rewritten.
- Termination effective-date-reached is enforced at confirmation; preview is read-only and enforces the current discontinued agreement and strictly-later-month rules (some frozen fixtures omit a pinned clock for stale-preview checks).
- Full repository mypy retains pre-existing baseline notes/errors unrelated to this change.

## Next action

Independent acceptance/review against frozen contract; commit on task branch; D5 will reuse the same lock order and outstanding/breakdown hooks (`net_valid_allocations`, `effective_signed_opening_adjustments`) and recheck both invoice outstanding and receipt unallocated amount on allocation/reversal.
