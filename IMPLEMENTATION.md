# W2 D4 — native TEST invoice corrections and termination (implementation report)

Local synthetic / TEST-only increment. DEC-2 and DEC-4 remain open; no live legal, tax, refund, provider, email, deployment or activation behavior is included. Frozen `ACCEPTANCE.md` and `tests/acceptance/` were not modified in this fix iteration.

## Fix-iteration changes on top of candidate e71af7d (frozen base 1d1621c)

1. **Durable synthetic termination evidence.**
   - Added `NativeInvoiceTerminationEvidence` (`record`, `actor`, `source_id`, unique `(record, source_id)`) and additive migration `apps/billing/migrations/0021_nativeinvoiceterminationevidence.py`.
   - Added default-empty process-owned setting `NATIVE_INVOICE_TEST_TERMINATION_FIXTURES: dict[str, str]`.
   - Added internal `record_synthetic_termination_evidence(*, record, actor, source_id)` requiring correction gate, valid configured TEST series, dedicated `billing.correct_native_invoice` permission, confirmed local record (no conflicting legacy/provider state), exact allowlist match and the billing-record self-lock; preserves record, actor and source.
   - Termination preview and confirmation require both current mapping and durable evidence under lock; absent/revoked/removed/changed/conflicting evidence and legacy/provider conflicts fail closed. Attestation identity and state are bound into the preview fingerprint.
   - Reached effective date is now enforced at both preview and confirmation.
2. **Document access fencing.**
   - Correction-only direct (`billing:native-download`) and Hub (`admin_hub:native-download`) original PDF access and correction GET require the enabled D4 gate and a validated TEST document, with existing application scope and no-store preserved. Issuer original PDF access stays independent of the D4 gate/series. D3 recovery behavior remains unchanged.
3. **Balance, provider-state and validation hardening.**
   - No numeric balance presentation while payment evidence is missing/conflicting/stale; previews show verified current balance plus resulting balance/action; confirmation responses recompute fresh committed balance/state rather than reusing stale context.
   - Record/installment paid, partially paid, positive-payment, balance or legacy-provider mirror states are rejected as unsafe; legacy fields are never proof of zero. Materialized cancellation now rejects local paid/partial/positive-payment mirrors even with blank external fields.
   - Unknown/invalid/negative allocation hook values are rejected rather than coerced to zero; corrupt negative outstanding balances are returned unclamped and rejected by correction validation.
   - Raw amount and reason length/format are bounded before Decimal conversion, hashing or signing.
4. **Hub discoverability and termination form scope.**
   - Normal Hub billing surface now exposes correction and termination links to correction-only staff under the D4 gate (and correction links on issuer rows) without granting issue/send; hidden when the gate is off.
   - Termination entry lists selectable derived months as repeated `covered_month` checkboxes alongside materialized installment controls, uses plan/document currency and localized action labels/results; preview/result avoid stale context and keep reasons out of URLs/audits.
5. **Locking.**
   - Legacy discontinuation now takes the shared BillingRecord self-lock (records ascending, then matching documents ascending) around the native-target check and mutation; ordinary legacy targets and empty selection behavior remain unchanged.
   - Service locks use `select_for_update(of=("self",))`; termination confirmation locks only affected documents and associated correction rows after the record lock; correction and audit remain one append-only transaction.

## Files touched in this fix iteration

- Product: `apps/billing/models.py`, `apps/billing/migrations/0021_nativeinvoiceterminationevidence.py` (new), `apps/billing/native_corrections.py`, `apps/billing/native_views.py`, `apps/billing/native_issuance.py`, `apps/billing/services.py`, `apps/admin_hub/native.py`, `apps/admin_hub/native_views.py`, `fk_cesis_mms/settings.py`, `templates/admin_hub/billing.html`, `templates/admin_hub/native_correction.html`, `templates/admin_hub/native_termination_correction.html`, `docs/w2-native-corrections-design.md`, `IMPLEMENTATION.md`.
- Tests: `tests/billing/test_native_corrections.py` (expanded to 18 focused tests).

## Exact commands and actual results (sequential, disposable PostgreSQL 18.6 + pinned Chromium)

Prerequisites exported: `DATABASE_URL` disposable PostgreSQL 18.6, `W2_STRICT_ACCEPTANCE=1`, `W2_CHROME_HEADLESS_SHELL` pinned executable.

### Targeted frozen acceptance (criterion 12, includes new security boundary tests)

```bash
uv run --python 3.14 pytest -q tests/acceptance/w2_corrections tests/acceptance/w2_native tests/acceptance/w2_hub tests/acceptance/w2_batch tests/acceptance/w2_delivery tests/acceptance/w2_portal_polish tests/acceptance/w2_recovery
```

- **104 passed, 0 failed/errors/skips** (includes all 58 `tests/acceptance/w2_corrections` tests: 26 corrections + 16 native boundaries + 16 security boundary; browser preview/confirm and D3 recovery pass).

### Focused and affected unit tests

```bash
uv run --python 3.14 pytest -q tests/billing/test_native_corrections.py tests/billing/test_native_issuance.py tests/billing/test_native_delivery.py tests/billing/test_native_delivery_recovery.py tests/billing/test_discontinuation_adjustments.py tests/billing/test_materialize_installments.py tests/admin_hub/test_hub_native.py tests/admin_hub/test_hub_billing.py tests/admin_hub/test_hub_native_batch.py
```

- **214 passed, 0 failed/errors/skips** (18 in `tests/billing/test_native_corrections.py`).

### Static / schema checks

```bash
uv run ruff check .
uv run mypy apps/billing/native_corrections.py apps/admin_hub/native_views.py apps/admin_hub/native.py apps/billing/native_views.py apps/billing/native_delivery.py apps/billing/native_issuance.py apps/billing/services.py tests/billing/test_native_corrections.py
uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
```

- Ruff: `All checks passed!`
- Touched-file mypy: `Success: no issues found in 8 source files` (full-repo mypy retains only pre-existing baseline test annotation errors).
- Django check: no issues; migration drift: `No changes detected`.

## Risks / limits

- Local synthetic TEST-only behavior; live policy (DEC-2/DEC-4), legal/tax/VAT, paid-invoice adjustments, refunds, D5 receipt/allocation workflow, bank import, provider writes, live email and deployment remain open/out of scope.
- Full independent suite and review remain the next phase; this iteration ran targeted strict acceptance and affected unit tests only as instructed.

## Second fix iteration (frozen base `bb4a4e1`)

- Termination confirmation now locks the shared lifecycle hierarchy after the financial parents/documents: affected existing `Agreement` rows ascending, then `Member` row, then associated correction rows. It re-reads/assigns the locked member and agreement before revalidating evidence, termination status, reached effective date, current-agreement identity/state and signed preview fingerprint, and holds those locks through correction and audit commit. Current-agreement identity is included in the preview state.
- Brought current-agreement replacement and lifecycle writers into compatible order: `create_agreement_for_member`/`regenerate_agreement` lock existing agreement then member, re-read current and retry on changed row; `start_material_amendment` locks agreement then member and re-reads signed state; `discontinue_agreement` runs financial record/document locking first and then locks agreement/member with stale revalidation. Legacy billing/discontinuation behavior and D3/D4/D5 lock ordering remain preserved.
- Termination confirmation never re-acquires Agreement/Document/Installment locks after locking Member: linked Agreement must be present in the pre-Member locked Agreement set and the authoritative current Agreement must also be inside that set, otherwise the transaction fails closed with stale-state rejection; post-lock document/installment reads use the already-held locks.
- Added two focused lifecycle-staleness unit tests; frozen `test_lifecycle_race.py` passes both parameterized PostgreSQL races.
- Updated `docs/w2-native-corrections-design.md` with the extended hierarchy and audited writer table.

### Second-iteration verification (sequential, PostgreSQL 18.6 + pinned Chromium)

- `uv run --python 3.14 pytest -q tests/acceptance/w2_corrections/test_lifecycle_race.py`: **2 passed, 0 skipped**.
- Focused lifecycle regressions (`tests/agreements/test_agreement_services.py`, `test_lifecycle_services.py`, `test_document_backend.py`, `test_local_lifecycle.py`, `tests/billing/test_discontinuation_adjustments.py`, `tests/billing/test_native_corrections.py`, `tests/admin_hub/test_hub_native.py`, `tests/admin_hub/test_hub_billing.py`): **170 passed, 0 failed/errors/skips** (20 in `test_native_corrections.py`).
- Strict combined W2 acceptance (criterion 12 command, includes all 60 `w2_corrections` tests including lifecycle race/boundary/security): **106 passed, 0 failed/errors/skips**.


## Legacy discontinuation native-target UX/error refinement (post-976ebf8)

- `discontinuation_candidates` now bulk-fetches matching `NativeInvoiceDocument` rows using the shared `invoice_month` covered-month matching and annotates `native_issued`, `selectable`/`selectable_reason` and `proposed_action`. Native-issued installment rows are visibly unselectable with a Latvian reason pointing to the TEST invoice correction workflow; reused by registration admin, Admin Hub and member family hub choosers.
- `create_discontinuation_adjustments` now raises `NativeInvoiceIssuedSelected(DiscontinuationInvoiceError)` instead of plain `ValueError`; registration admin and member family-hub POST routes catch the typed exception and show the native-specific Latvian staff message (no HTTP 500), while preserving existing locks and ordinary legacy behavior.
- Added `tests/registrations/test_native_issued_discontinuation.py` proving chooser disablement/reason and crafted/stale POST refusal on both routes with no billing, agreement or audit side effects.
- Focused verification: `tests/registrations/test_native_issued_discontinuation.py`, `test_admin_agreement_lifecycle.py`, `tests/admin_hub/test_hub_agreement.py`, `test_family_hub_billing.py`, `test_family_hub_actions.py`, `tests/billing/test_discontinuation_adjustments.py`, `test_native_corrections.py`: **144 passed, 0 failed/skipped**; plus frozen `test_legacy_discontinuation_refuses_issued_native_target` and lifecycle race tests pass; Ruff/migration checks clean.
