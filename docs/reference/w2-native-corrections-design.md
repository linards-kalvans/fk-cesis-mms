# W2 D4 — native invoice corrections and termination

## Local billing

The [local procedure](../local-billing.md#invoice-corrections) uses a separate permission, a staff payment check bound to the signed preview, the local allocation ledger and the recorded agreement discontinuation event. TEST evidence cannot establish local eligibility. Billing 0038 stores the local series on each new local correction so a cancellation without an invoice still has a profile. Existing rows keep a blank series and cannot authorize local changes. No grants are assigned.

Confirmation checks the same staff member, series, selection and financial evidence under the existing financial and lifecycle locks. A changed allocation or reversal invalidates the preview even if the net amount returns to zero. A recorded exact bank reference also invalidates a prior preview. Suggestions never allocate funds. The financial audit records the actor, linked event, series and payment confirmation without copying the reason. Local termination resolves a selected month to a unique stored installment when present. The legacy discontinuation form records the lifecycle change separately.

The existing TEST rules below continue to apply in the synthetic profile. Live accounting policy, separate tax documents and refunds remain open under DEC-2 and DEC-4.

## Proposed local TEST correction policy

- **Payment evidence is explicit and fail-closed.** A D4 credit or void requires `verified_zero` synthetic payment evidence created only through the TEST-only, process-allowlisted `record_synthetic_zero_evidence(document, actor, source_id)` boundary. The allowlist `NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES` defaults empty, is never writable by HTTP and is not inferred from defaults, an empty ledger or provider mirrors. Missing, unknown, contradictory or stale evidence blocks all corrections. `record_synthetic_payment_evidence` records synthetic non-zero/unknown evidence only through the same allowlist.
- **Void is narrow.** A TEST void is allowed only for an explicitly verified unpaid, positive, uncredited issued TEST invoice with no delivery attempt (any status, including rejected/closed), no allocation and no conflicting/unresolved evidence. Confirm, under lock, preserves the original document, number, snapshot, PDF and hash, and appends one linked, actor-linked, reason-bearing correction event and one redacted audit. Any prior correction, active allocation or delivery attempt blocks void; an existing void blocks D3 delivery reservation and every sink call.
- **Credits are positive linked events up to verified outstanding.** Multiple fresh credits are allowed while outstanding remains; any positive valid allocation or other paid-payment evidence blocks all D4 credits, even an affordable partial credit. Exact full credit leaves zero; outstanding never goes negative. No refund is implied.
- **Synthetic termination evidence.** Every termination selection (derived, materialized or issued) requires both a durable record-bound `NativeInvoiceTerminationEvidence` row and the current process-owned `NATIVE_INVOICE_TEST_TERMINATION_FIXTURES[str(record.pk)] == source_id` mapping. The internal-only `record_synthetic_termination_evidence(*, record, actor, source_id)` boundary requires the correction gate, a valid configured TEST series, the dedicated correction permission, a confirmed local record and the exact allowlist match, and runs under the billing-record self-lock. There is no HTTP evidence-write endpoint. Absent, revoked, removed, changed, contradictory and conflicting legacy/provider states fail closed at preview and under locks at confirmation; attestation identity is bound into the actor-bound preview fingerprint.
- **Payment state remains fail-closed.** Provider/mirrored paid, partially paid, positive-payment or legacy-provider record/installment states are rejected as unsafe; legacy fields are never proof of zero. Missing/conflicting/stale evidence never shows a numeric balance. Unknown or negative allocation-hook values are rejected, and corrupt negative balances are not clamped. Raw amount and reason are length/format bounded before Decimal conversion or signing.
- **Termination.** After recorded termination, the member must be discontinued, the effective date saved and reached at both preview and confirmation, and the linked agreement must still be the same current discontinued agreement. Only explicitly selected covered months strictly later than the effective month may be canceled (unissued materialized installment or derived month without materializing a `BillingInvoice`) or fully credited (issued TEST document, one verified full outstanding credit). Unselected months, snapshots, plan values, PDFs and hashes remain untouched. Legacy discontinuation rejects a selected `BillingInvoice` matching an issued native document before any mutation using the typed `NativeInvoiceIssuedSelected` controlled exception and a Latvian staff message; legacy choosers bulk-match covered months and mark native-issued targets unselectable with that reason.

## Shared D4/D5 lock order and outstanding invariant

Both D4 and the future D5 ledger must use one transaction and one global lock order:

1. affected `BillingRecord` rows in ascending primary key;
2. issued `NativeInvoiceDocument` rows in ascending primary key;
3. payment receipt rows in ascending primary key (D5; none in D4);
4. associated correction/allocation rows in ascending primary key after their parent locks.

The billing-record and document locks serialize inserts, including the first allocation or credit. D3 delivery reservation, D4 correction/void and legacy discontinuation's native-target check/mutation share the BillingRecord self-lock in this order; D3 delivery reservation and D4 void also acquire the document lock, hold them through the durable write, and each rechecks the other under lock. A prior void blocks reservation and sink calls; a prior reservation blocks void. Recovery of existing non-void attempts and authorized original PDF retrieval remain available.

Outstanding is computed once as:

`original issued amount + effective signed opening adjustments − net valid allocations − effective approved credits`

and a voided receivable contributes zero. The integrated TEST implementation of `apps.billing.native_corrections.net_valid_allocations(document)` sums durable D5 allocations without a reversal. A positive allocation blocks both credit and void, including a legacy allocation before its receipt value date. The [recognition rule](../w2-dec-6-operations.md#staff-workflow) defers visible payment status while preserving this reservation. D5 rechecks capacity under financial locks. A reversal releases its allocation exactly once.

## Signed previews and replay safety

Preview tokens sign the actor, scope, kind, canonical amount, reason and a SHA-256 fingerprint of the complete financial/selection state. Confirmations revalidate the actor binding, gate, permission, evidence, selection, agreement, prior effects, balances, allocation hook and preview version under the shared locks; changed state or financial activity is rejected as stale. Replays create no second event or audit. Audit metadata omits free-text reason, names, personal identifiers and PDF content.

## Lifecycle lock extension and writer audit

The shared hierarchy is:

1. affected `BillingRecord` rows in ascending primary key;
2. affected `NativeInvoiceDocument` rows in ascending primary key;
3. affected existing `Agreement` rows in ascending primary key;
4. affected `Member` rows in ascending primary key;
5. D5 payment receipt rows in ascending primary key;
6. dependent correction/allocation rows in ascending primary key.

Any path needing both financial and lifecycle locks acquires the financial parents first and never acquires a `BillingRecord` or `NativeInvoiceDocument` while holding an `Agreement` or `Member` lock. Multi-row writers use deterministic ascending primary-key order; a writer that discovers a changed parent/agreement set releases its transaction and retries from the beginning rather than acquiring an earlier lock out of order.

### Termination confirmation

`confirm_termination_correction` locks the billing record, affected issued documents, all existing agreements for the member (plus the record's linked agreement) in ascending primary-key order, then the member row, then associated correction rows. The linked agreement must be present in the locked Agreement set and the authoritative current agreement must also be inside that set; otherwise confirmation fails closed as stale and never acquires an Agreement lock after Member. It re-reads and assigns the locked member/agreement before revalidating evidence, discontinued status, reached effective date, current-agreement identity/state and the signed preview fingerprint, and uses only already-held parent locks for post-lock document/installment reads; those locks are held through correction and audit commit. A committed lifecycle writer that wins first makes confirmation reject stale/ineligible state; a writer arriving after these locks serializes or is rejected. The current agreement identity is bound into the preview state as well.

### Audited writers

- **Current-agreement replacement (`create_agreement_for_member`, `regenerate_agreement`)** locks any existing current agreement first, then the member, re-reads the current row under the member lock, retries from the start if the discovered row changed, archives a void current and inserts the replacement while still holding the member lock. Concurrent inserts cannot both bypass the single-current check.
- **Material amendment (`start_material_amendment`)** locks the existing agreement then the member, re-reads signed state under lock, then supersedes and creates the replacement and lifecycle events in one transaction.
- **Discontinuation (`discontinue_agreement`)** first runs `create_discontinuation_adjustments` (which locks selected billing records then matching documents ascending around the native-target check and legacy mutations), then locks the agreement and member in ascending hierarchy order, re-reads signed membership, writes state/events/adjustments atomically, and preserves the existing email/audit ordering after commit.
- **Legacy discontinuation / billing draft writers**: `create_discontinuation_adjustments` locks only self rows in financial order; draft reassignment updates its record before its agreement in the same transaction (record-before-agreement order); single-agreement transitions (`mark_agreement_sent`, `mark_agreement_signed`, `void_agreement`, signing-path/billing-setup, artifact upload) update one agreement row only and do not subsequently acquire a record or document lock.
- **Member effective-date edits** (service `discontinue_agreement` and direct/admin writers) update the member row after agreement locks where applicable; termination confirmation holds the member row lock and re-reads effective date/status, so a concurrent edit cannot be missed. Raw SQL/direct queryset updates serialize on the same PostgreSQL row locks.

D4/D5 record → document → receipt order and D3 delivery reservation/void serialization are preserved unchanged.
