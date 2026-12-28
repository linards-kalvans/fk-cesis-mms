# Reconciliation intelligence in local TEST

The owner accepted reassessment and excess detection on LAN TEST on 2026-12-18 and the one-click allocation and payer consent walkthrough on 2026-12-19. On 21 December the owner confirmed direct allocation and passed all nine [financial integrity checks](w2-readiness.md#financial-integrity-candidate) on the candidate committed as `35f1856`. The 2026-12-18 DEC-6 sign-off covers the earlier worklist. Use synthetic files only. Live bank field validation, retention approval, accountant review and deployment remain separate.

## Setup and authority

Start with the [DEC-6 setup](w2-dec-6-operations.md#access-and-setup) and a disposable PostgreSQL 18 database. Pause all receipt writers before upgrading. Run `uv run python manage.py migrate --noinput` through billing 0036 and core 0024. Migration 0035 leaves earlier camt bindings blank. The first new import for a source requires verification of its unbound history against retained, unexpired originals. Migration 0036 backfills distinct EUR source identifiers in a separate table without changing receipts or creating payer links. Run `uv run python manage.py check` and restart all processes on the same release before resuming receipt entry. Existing TEST gates, configured sources and series still apply.

- Staff with `allocate_native_payment_receipt` can refresh, inspect suggestions and explain discrepancies. Recording, classification, reversal and export still have separate grants.
- Reading bank evidence and remembering payers also require the statement import boundary, `import_native_statement` and `retain_native_statement`. Existing account masking applies. Bank search stays in POST bodies. Original reads are audited. Reconciliation, link and decision actions do not grant portal or document rights.
- For synthetic recognition set a dedicated random secret of at least 32 random bytes encoded as hex in `W2_PAYER_KEY` outside Git. Restart all application processes with the same secret. Empty disables learning and recognition. Never reuse the transaction key. Only checksum-valid LV and GB IBANs from FiDAViSta CPartySet/AccNo or camt debtor DbtrAcct/Id/IBAN qualify. Name, BankRef, Othr/Id and masked digits cannot identify an account. Unknown, changed or shared accounts require staff judgement.
- A source-scoped HMAC-SHA256 link records one staff choice for a member and receipt. Only unreversed eligible allocations present at consent with no subsequent invoice correction support suggestions. Count distinct supporting receipts per member. Multiple supported children are alternatives. A known account alone never establishes dues. A different child on an explicit reference warrants review.
- Keep links only while needed for the synthetic exercise. Use **Saglabātie maksātāji → Atsaukt** for each supporting receipt when correcting a link or ending the exercise. Revocation clears the digest immediately. Redacted audit events and the receipt/member decision history remain. To rotate, revoke all active links before replacing the secret, restart all processes and destroy the previous key. A key change alone prevents recognition but leaves old digests stored. Relearn only from verified allocations with fresh explicit consent. This lifecycle is independent of the six-month original purge. Purging originals removes the ability to identify that payment's account from the file. No account copy is retained by this feature.

## Reassessment and review

A future-valued receipt appears immediately. Staff can allocate it from the bank value date in Europe/Riga. An earlier allocation made under a previous build reserves invoice capacity until that date. Check the displayed reservation before confirming another payment.

**Saskaņošana → Nesadalītie** keeps its all-date default. **Atjaunot izvērtējumu** rebuilds the review list. **Jāpārbauda** is an advisory worklist separate from technical quarantine in **Izraksts**. Opening a payment shows current balances, suggestions and manual search. Use the linked reversal preview and confirmation to undo a mistake, then allocate again. **Atzīmēt avansu** and **Noraidīt** record an explanation only. Neither changes D6 balances, sends a message or posts money.

Import and reassessment recognise the complete invoice number alone or as the first whitespace-delimited token. The optional description may include a personal ID. Keep raw text in restricted original evidence only. Conflicts with structured references, a supplied child ID, known payer evidence or an existing agreement number prevent a confident suggestion. A supplied personal code is compared in memory with the issued snapshot or, if absent, the linked member’s ID. Duplicate BankRef rows with differing payer accounts are quarantined. A match never allocates funds or grants consent to remember a payer.

A verified exact match with no review flags and enough invoice balance offers **Sadalīt** directly on the receipt. **Sadalīt un atcerēties maksātāju** also links the verified account to the displayed child. A partial payment reduces the invoice balance by the amount received. For a different invoice or split, use **Meklēt rēķinu**, enter the amounts and check the total and remainder. The optional **Atcerēties maksātāju** checkbox covers the children shown for the new selection. Changing the selection clears consent. Use separate allocations to remember only one child. Corrected invoices cannot support a new payer link.

For an unallocated receipt with a verified exact reference, a positive invoice balance and excess funds, the list offers **Apstiprināt sadalījumu** when the excess is the only issue and there is no recorded decision in effect. Check the child, invoice number, amount on the button and **Nesadalīti paliks**. One click allocates only the outstanding amount. The remainder stays on the receipt for separate review. This action neither remembers the payer nor records an advance. For other discrepancies, including a flagged sibling invoice, use **Meklēt rēķinu**.

**Apstiprināt sadalījumu** saves immediately. Both paths recheck the signed balances under lock. If consent evidence changes or either write fails, reload and review the selection before trying again. There is no separate payer form after allocation.

The process keeps a short-lived membership index of receipt IDs. It rebuilds on evidence version changes (including invoices, credits, allocations, reversals, classifications, links, decisions and expiring originals), actor or configuration changes, a new Riga day, process restart, explicit refresh or after five minutes. Refresh after changing name data. A rebuild scans scoped receipts in value date and ID order and reads each eligible original once for that scan. The page and details independently recheck visible rows. Decisions rescan before taking affected parent and receipt locks, then recheck signed facts and the version. Another write may require refreshing and retrying. This synchronous scan is intended for TEST volumes. Measure larger histories before live use.

The original row must match the source, transaction reference, currency, date and amount. Recovered quarantine text alone cannot establish identity. With missing or expired evidence only durable classification and ledger facts remain. Manually excluded receipts stay excluded. Exact references take precedence over account history. Purpose and family hints remain advisory. No automatic allocation follows refresh.

- For an exact invoice, expected amount equals current corrected outstanding plus this receipt's own active allocations to that invoice. Compare with remaining funds plus those same allocations. Amounts applied elsewhere are excluded. Both `W2_EXCESS_MIN` (10 EUR) and `W2_EXCESS_RATIO` (0.25 of expected) must be reached. A zero expected balance with remaining funds triggers immediate review. Smaller overpayments still warn at import.
- Conflicts include an explicit reference allocated entirely to another child, even when no money remains. Related open invoices help staff investigate sibling errors. Reversals release funds and remove unsupported payer evidence.
- Review likely invoice funds still open at `W2_REVIEW_DAYS` (14 calendar days from value date in Europe/Riga), or the second consecutive unexplained invoice remainder for a recognised account. A settled payment, other income or acknowledged remainder breaks that sequence. A single receipt can show several reasons. An explanation suppresses the same finding until material evidence changes. No explanation is needed for ordinary donations, sponsorships, grants or unrelated club transfers.

## Owner LAN walkthrough

**2026-12-21 · Staff LAN TEST passed.** The owner confirmed the receipt reassessment and direct allocation walkthrough. After issuance of TEST-W2-0005, an ordinary reload matched the earlier €125 receipt. Staff confirmed €100 directly from the receipt row, leaving €25 unallocated. This sign-off covers the synthetic TEST workflow only.

The 2026-12-19 sign-off covers the step 3 walkthrough using the €70 synthetic payment for TEST-W2-0002. The owner approved the remaining LAN TEST walkthrough on 2026-12-19, covering sibling splits, reversals, discrepancy handling and mobile usability.

1. **Passed — reassessment.** Open **Saskaņošana**, refresh older payments with **Atjaunot izvērtējumu** and inspect the updated suggestions.
2. **Passed — excess.** Check the €125 receipt against the €100 outstanding invoice in **Jāpārbauda**. Expect high confidence, €100 applicable and €25 possible excess. Refresh alone leaves the invoice unpaid.
3. **Passed — one-click allocation and payer consent.** Use two synthetic receipts with distinct transaction references and the same valid counterparty account. Use **Sadalīt un atcerēties maksātāju** on the exact match.
   For follow-up verification, check recognition on the next training payment. Verify that a donation and a tournament payment from the same account do not suggest dues. Revoke the link and check the change.
4. **Passed — siblings.** Use **Meklēt rēķinu** for a two-child split. Verify the children and total, opt in if appropriate and confirm once. Check the saved allocations after reload. Review a wrong-child allocation, reverse it and verify reassessment.
5. **Passed — discrepancy resolution.** Review an already paid invoice. Acknowledge one advance and dismiss another finding with a reason. Reload, then change a balance and confirm reassessment.
6. **Passed — mobile usability.** Check reconciliation, the financial register and batch invoicing on a phone.

**Supporting technical checks.** Separate LAN and automated checks covered CSV consistency, pagination, expired evidence and access controls. To reproduce them, compare D6 CSV with identical date and as-of bounds before and after advice-only actions. Search beyond row 50 and check the same receipt on desktop and phone. Check manual search after expiry and with a missing pointer. Verify read-only users cannot change links or decisions.

## Local verification and review

Run these checks against disposable PostgreSQL 18 with isolated private storage, stub providers, Python Playwright and Chromium. The full suite discovers the intelligence browser tests. The DEC-6 browser filename needs explicit selection.

```sh
uv run pytest -q tests/billing tests/acceptance/w2_reconciliation tests/acceptance/w2_register tests/acceptance/w2_statement_import tests/acceptance/dec6_browser.py tests/acceptance/test_intelligence_browser.py
uv run pytest -q
uv run ruff check .
uv run mypy apps/billing/receipt_review.py apps/billing/receipt_intelligence.py apps/billing/payer_memory.py apps/billing/statement_details.py apps/billing/native_statement_import.py apps/billing/models.py apps/admin_hub/receipt_list.py apps/admin_hub/reconciliation_views.py
uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
```

Local Chromium checks exercised 390 and 1440 pixel layouts, search across 52 review items and 55 DEC-6 receipts, acknowledgement, payer consent, persistence and revocation. Synthetic PostgreSQL checks covered concurrent decisions, rollback on audit failure, D6 CSV invariance and migration of a populated legacy invoice. The forward migration test creates a rollback-only PostgreSQL schema to avoid reversing the irreversible bank-role migration.

Independent review found an overly broad lock scope. Review decisions now discover relevant invoice dependencies before locking, then lock affected parents and the receipt in ledger order and check for changed evidence. The review also checked duplicate pointer handling. Each directly imported receipt has a single pointer, and a replay cannot replace it. Reused instances discard previously attached details, and conflicting rows lose advisory context. These local checks do not establish bank compatibility or authorise live operation.
