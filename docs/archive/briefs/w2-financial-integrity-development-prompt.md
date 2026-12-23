# W2 — Financial integrity and first-cycle eligibility

Work in FK Cēsis MMS on local dev, starting from b8d8a65 or
its explicitly identified successor.

Follow AGENTS.md and the repository MMS skills. Inspect the
actual working tree, existing changes, recent commits and
applicable documentation before editing.

Use native subagents for independent bounded investigation,
test development and fresh independent review where useful.
The lead remains responsible for integration and verification.

## Objective

Resolve demonstrated financial-integrity defects before
implementing production-native issuance or delivery.

Deliver a TEST-only candidate that consistently determines
eligible obligations and preserves correct invoice, receipt
and register balances.

## Read first

- AGENTS.md
- docs/w2-native-billing-delivery-plan.md
- docs/w2-readiness.md
- docs/w2-dec-6-operations.md
- docs/w2-reconciliation-intelligence.md
- docs/w2-parent-overview.md
- docs/w2-legacy-fence.md
- docs/w2-recovery.md
- docs/w2-d9-rehearsal.md
- docs/testing.md

Preserve the owner LAN TEST approvals through 21 December
2026, including direct confirmation of a €100 invoice
against a previously imported €125 receipt, leaving €25
unallocated.

Formal F1, accountant approval, deployment and live activation
remain outstanding.

## Independently reproduced defects

1. A confirmed installment record can still issue after its
   member becomes discontinued between preview and confirmation.

2. A materialized July installment is excluded from preflight
   but the writer can issue it despite the plan skipping July
   and December.

3. A materialized negative installment can produce a numbered
   negative invoice and stored PDF.

   The equal-installment rounding path can also generate
   €0.01, €0.01, €0.01, €0.01, -€0.01 when dividing €0.03
   into five installments.

4. A €100 receipt recorded on 2 January 2027 with value date
   3 January can be allocated immediately. The 2 January
   register shows €0 received, €100 allocated and -€100
   unallocated.

5. Two configured FiDAViSta source aliases representing the
   same account with the same key can each import the same
   statement and create two receipts.

6. A staff download returns the original PDF with HTTP 200
   when its stored SHA-256 digest is blank. The parent and
   delivery helper correctly rejects the same condition.

Reproduce each defect with regression tests before repair.
Document any difference in the actual starting candidate.

## Primary source locations

- apps/billing/services.py
- apps/billing/models.py
- apps/billing/native_issuance.py
- apps/billing/native_preflight.py
- apps/billing/native_batch.py
- apps/billing/native_views.py
- apps/billing/native_delivery.py
- apps/billing/native_reconciliation.py
- apps/billing/native_statement_import.py
- apps/billing/native_financial_register.py
- apps/billing/native_balances.py
- apps/billing/parent_portal.py
- apps/admin_hub/native_views.py
- apps/admin_hub/register_views.py
- apps/agreements/services.py
- tests/acceptance/w2_d9

## Work package A — Issuance

Create or consolidate an authoritative domain eligibility
decision shared by preflight, individual preview, batch
preview and final issuance.

Validate the applicable member and agreement lifecycle,
billing record, schedule, covered month, amount, currency,
historical provider evidence and existing issued evidence.

Revalidate eligibility during confirmation using a reviewed
PostgreSQL locking order compatible with agreement changes,
member updates, corrections and allocations.

Ensure lifecycle changes invalidate stale previews.

Distinguish ordinary charges from historical arrears.
Do not silently discard existing obligations or invent an
arrears policy. Route unresolved cases to explicit review.

Prevent negative ordinary invoices and negative derived
installments. Preserve the exact agreed total and genuine
zero-value installments.

Preserve standard July and December exclusions and the
owner-approved explicit next-month selection.

Do not rewrite historical issued documents or silently
replace materialized obligations.

Review duplicate member/month obligations across multiple
billing records and define safe ambiguity handling without
inventing a universal uniqueness rule.

Use the shared canonical PDF integrity check for authorized
staff, Hub and parent retrieval. Reject absent, mismatched
or invalid evidence consistently.

Review safety of actionable bank instructions on ordinary
TEST PDFs. Keep any historical issued bytes immutable.

## Work package B — Receipt and ledger integrity

Establish consistent effective-date treatment for receipt
recording, allocations, register calculations, staff views
and parent balances.

Preserve imported evidence. Obtain a material accounting
decision if the existing owner record does not establish
when future-valued funds become eligible for allocation.

Prefer a conservative closed allocation path while that
decision is unresolved.

Prevent duplicate economic receipts through source aliases,
renaming and unreviewed account reconfiguration.

Preserve historical register visibility and existing
transaction identities.

Keep transaction identity independent from payer recognition.
Preserve explicit payer consent and revocation.

Assess register-page versus CSV consistency when an earlier
timestamped transaction commits between the two requests.
Add a PostgreSQL reproduction and distinguish any required
accounting decision from a software defect.

Preserve existing correction, allocation, reversal and
receipt locking guarantees.

## Acceptance criteria

1. Discontinuation or material agreement supersession after
   preview cannot silently issue an ordinary invoice.

2. Missing, mismatched or uncertain eligibility fails closed
   with a clear staff-facing reason.

3. Preflight and all issuance paths agree on eligibility
   for the same selected obligation and issue date.

4. Negative ordinary invoice amounts never consume a number
   or create a PDF, issued row or successful issuance audit.

5. Zero-value eligible installments remain issuable.

6. Every nonnegative installment schedule preserves the total
   exactly without negative installments.

7. Calendar exclusions apply consistently to derived and
   previously materialized schedules.

8. Missing or invalid PDF integrity evidence is refused by
   every relevant retrieval path.

9. Future-valued receipts cannot produce an unexplained
   negative unallocated balance or premature payment status.

10. Reimport of one economic transaction through aliases
    cannot produce duplicate receipts.

11. Existing duplicate, stale, rollback, race, recovery and
    authorization guarantees continue to pass.

12. The €125 receipt and €100 invoice reassessment journey
    still leaves exactly €25 unallocated after explicit
    confirmation, including replay protection.

13. No existing owner-accepted TEST workflow regresses.

## Verification

Use the locked uv environment, Python 3.14+, isolated
PostgreSQL 18, synthetic fixtures, private storage,
disabled root dotenv loading and stub providers.

Use independent database connections for meaningful races.

Run focused tests during development, including the billing
domains, native-only legacy fence, parent finances,
reconciliation races and D9 acceptance.

Explicitly run the browser modules outside ordinary
discovery where applicable.

```bash
uv run pytest -q tests/acceptance/dec6_browser.py
uv run pytest -q tests/acceptance/test_reassessment_browser.py
uv run pytest -q tests/acceptance/test_invoice_actions.py
uv run pytest -q tests/acceptance/w2_reconciliation/test_races.py
```

Run D9 with its documented isolated native-only switches.

Verify desktop and mobile layouts at 1440 and 390 pixels.
Exercise submissions, invalid requests, reloads, downloads,
permissions and persisted financial outcomes.

Run the integrated checks.

```bash
uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
uv run ruff check .
uv run mypy .
uv run pytest -q
```

Apply any required migrations to a disposable database and
verify populated-schema upgrade behaviour.

Repeat the network-isolated recovery rehearsal.

```bash
bash -n scripts/w2_rehearse.sh
bash scripts/w2_rehearse.sh
```

Obtain fresh independent security, privacy, financial
integrity, concurrency and operational review.

Reproduce actionable findings, repair them within scope,
rerun affected checks and obtain independent recheck.

Update the affected readiness and operational documents.
Correct stale batch acceptance, payer-memory and correction
descriptions. Preserve historical evidence and distinguish
current test counts from earlier candidates.

## Exclusions

- No production access or DEC-5 production inventory.
- No changes to either LAN TEST instance.
- No real bank statements or private attachments.
- No live issuance, real delivery or provider credentials.
- No grants, retention-policy or operational configuration
  changes.
- No Invoice Ninja financial migration.
- No historical financial record rewrites.
- No D10 automation or activation.
- No deployment, commits, merges or pushes without separate
  authorization.

## Deliverables

Return the baseline, reproduced defects, root causes,
changes, regression evidence, PostgreSQL and browser results,
independent review findings, remaining accounting decisions,
updated D0–D10 readiness assessment and recommended next
increment.

Keep formal F1, owner acceptance, accountant approval and
live authorization separate.
