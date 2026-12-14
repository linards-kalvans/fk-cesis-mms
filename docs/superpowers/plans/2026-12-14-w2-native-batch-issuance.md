# W2 D2 — staff-confirmed native TEST batch issuance (Admin Hub)

Status: implemented locally; independent acceptance/verdict pending.
Frozen contract: `ACCEPTANCE.md` + `tests/acceptance/w2_batch/test_batch.py`
(unchanged).

## Scope

One batch = one covered month + an explicit list of selected `BillingRecord` rows.
Preview is read-only; confirmation revalidates every row and reuses
`apps.billing.native_issuance.issue_native_invoice` (series fence, state
fingerprint, row lock, number counter, immutable evidence, issuance audit).
No delivery, provider, mail, queue or payment-state change. No new scheduler, no
schema change.

## Work items

1. `apps/billing/native_batch.py` — preview builder, signed selection token
   (record ids + state hashes only), per-row confirmation outcomes
   (issued / already issued / stale / skipped / failed), per-currency totals.
2. Hub routes `admin_hub:native-batch-preview` (GET) and
   `admin_hub:native-batch-confirm` (POST) in `apps/admin_hub/native_views.py`,
   gated by the existing `billing.issue_native_invoice` capability and the
   explicit TEST series; CSRF on the confirmation POST only.
3. Templates: selection form (month + `records` checkboxes, no CSRF in the GET
   form), preview with confirm form, per-row result. Hub invoice queue links to
   the preview.
4. Unit tests `tests/admin_hub/test_hub_native_batch.py` (TDD).

## Safety properties asserted by tests

- Preview writes no document, no audit event, no billing-record mutation.
- One document per (record, covered month) even under replay, stale preview and
  concurrent individual issuance; numbers never reused.
- Issued evidence wins over live rows: preview, confirmation and replay describe
  the stored snapshot (amount, dates, currency, names, number) even after the
  live record/member changes or becomes ineligible; the writer's duplicate path
  is reported from the same snapshot.
- Stale is reported only for unissued rows whose previewed facts changed.
- Render failure leaves no document, consumes no number and logs only a
  redacted classification (no exception text, no traceback); retry succeeds.
- Amounts are totalled per currency, never across currencies.
- Malformed (non-ASCII digit) or out-of-range record ids are rejected with a
  400 selection error, not a 500.
- Confirmation ignores posted `records`/`month`; only the signed token selects.
- No delivery attempt, provider, mail or queue boundary is reached.
