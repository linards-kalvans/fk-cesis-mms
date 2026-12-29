# DEC-6 staff reconciliation in TEST

This implements the [owner decisions](w2-native-billing-delivery-plan.md#dec-6-owner-decisions-recorded-2026-12-18). Use synthetic identities and files. Live use, deployment and accountant acceptance remain separate.

## LAN acceptance

**2026-12-21.** The owner accepted [automatic reassessment and direct confirmation of the invoice amount](w2-reconciliation-intelligence.md#owner-lan-walkthrough) on staff LAN TEST.

**Development signed off for local TEST on 2026-12-18.** Implementation commit `07273d4` builds on `059ba93`. It includes FiDAViSta import, retention, quarantine review, classification and suggestions, register defaults and the staff worklist. The [next development brief](archive/briefs/w2-reconciliation-intelligence-development-prompt.md) covers separate follow-up work.

The owner accepted the local TEST reconciliation worklist on 2026-12-18. This closes the current payment inspection, income classification, manual matching, bulk selection, search, date filter, sorting and pagination work. The focused suite passed 25 tests. Chromium verified page navigation and search across 55 synthetic receipts at 390 and 1440 pixels. The separate LAN check used the existing six open receipts.

Verification of the scoped implementation at `07273d4` used an isolated checkout of local `dev` with unrelated workspace changes excluded. PostgreSQL runs passed 143 focused billing and Chromium checks plus 58 register and statement-import acceptance tests. Ruff, targeted mypy across 17 files, Django system checks and migration checks passed. The full repository suite was outside this sign-off run.

The separate [reconciliation intelligence guide](w2-reconciliation-intelligence.md) covers refreshing older receipts, remembering additional payers and investigating discrepancies. The owner accepted reassessment and excess detection on 2026-12-18. The one-click allocation and payer consent walkthrough passed on 2026-12-19. The owner approved the financial register’s month and year shortcuts on LAN TEST on 2026-12-19. The owner approved the remaining LAN TEST walkthrough on 2026-12-19, covering sibling splits, reversals, discrepancy handling and mobile usability. Live use still requires evidence for overlapping club exports, approved retention operations and accountant validation.

## Access and setup

Apply all current migrations, through billing 0036 and core 0024, including billing 0034 for the [recovery hold](w2-recovery.md). Before migrating, pause manual receipt entry, statement imports and quarantine decisions. Keep all receipt writers paused through the backfill and restart every process on the same candidate before resuming. Migration 0027 creates the empty **TEST Bank Importers** group. Resolve any existing group of that name before migrating. The migration deliberately refuses to grant permissions to unknown members. No users are added.

Active staff need both billing permissions `import_native_statement` and `retain_native_statement` for preview, confirmation, listing and downloading originals. The group supplies both. Equivalent direct grants and Django superuser access work. Existing import-only staff lose import access until authorized for retention. The existing statement-view grant allows a read-only quarantine list. The account-detail grant alone shows configured account details only. Neither grants access to files or import forms. Grant account details, D5 reconciliation actions, register view and `export_native_financial_register` separately. Review all grants before enabling TEST.

Keep the existing TEST series, corrections, reconciliation and statement-import gates and account mappings. Configure a dedicated Swedbank source with its stable private FiDAViSta key. Never reuse that source for manual entry. Use a second configured D5 source for trusted manual receipts. Keep the existing register gate and D6 permissions.

Keep the original source identifier and account in the statement configuration once any import is confirmed, including an import with only quarantined entries. Keep the FiDAViSta key stable and retain the same source identifier in the reconciliation configuration so historical receipts and register entries remain visible. You can change the display label. Use one statement source per account. Preview and confirmation refuse an account with multiple source identifiers or a historical binding that the current configuration cannot verify. Restore the original mapping and restart the affected TEST processes with consistent settings. Ask the operator to review source retirement, account changes, key rotation or any historical duplicate separately. Preserve the existing receipt and import records.

Migration `0035_camt_account_binding` adds a keyed account binding to new camt imports. For earlier camt imports, the application checks the original configured source and account against each retained, unexpired statement with a valid digest. The first new import under that source records the binding and preserves the earlier rows. Missing, expired or invalid originals leave the import path closed for operator review. Keep the normal original expiry policy. Changing the application secret also requires review because the camt binding and original encryption depend on it.

Migration `0036_receipt_source_history` records existing EUR receipt source identifiers separately from the expiring general audit. New manual entries record their source in the same transaction. Keep these identifiers configured too. If a previously imported statement or a recorded manual receipt falls outside the configured source list at the selected cutoff, the register and CSV refuse an incomplete report with HTTP 409. Restore the authorized identifiers before reporting. This safeguard never grants visibility into another source.

## Staff workflow

1. Enter a manual receipt with source, reference, EUR amount and value date. No upload is required.
2. Preview Swedbank FiDAViSta 1.01 or the configured camt.053 XML. Select the file once. The browser reuses it at confirmation. Without JavaScript, re-select the identical file. Preview uses memory only. The encrypted token binds actor, SHA-256 digest and preview state. The multipart limit includes the confirmation token and file. Split large exports at the bank if needed.
3. A complete canonical invoice number at the start of FiDAViSta payment purpose, alone or followed by whitespace and description, or a unique structured camt reference can trigger a warning. Use [the authorised years](local-billing.md#annual-invoice-numbering) in local mode and the configured TEST series in TEST. Multiple distinct numbers, inconsistent evidence and actual agreement number collisions require staff review. The combined new payments for that invoice are compared to its balance, including zero. Free-form or ambiguous purposes require manual matching. A separate manual-capable source with the same value date, currency and amount also triggers review. This conservative comparison can flag unrelated payments, including receipts from other manual-capable statement sources. Check the books before ticking the confirmation box. If the money is already recorded, stop and resolve the overlap before importing. Confirming creates separate receipts. It never merges identities or allocates funds. Changes to the relied-on balances or match counts require a fresh preview.
4. Reconciliation lists receipts with remaining funds first. Select a receipt and type at least two characters of a parent or child name, or a full invoice number. The search uses a CSRF-protected POST and shows up to 25 eligible unpaid matches. Refine the query for more specific results. Enter an amount directly to select an invoice, or click the invoice description. Clearing the amount or entering zero deselects it. A comma or point separates cents. Check the running total and remainder, optionally select **Atcerēties maksātāju** and press **Apstiprināt sadalījumu** once. Eligible exact matches also offer one-click allocation directly on the receipt. Excess stays unallocated. Unverifiable bank identities remain in quarantine.
5. The register defaults to the previous completed Riga month relative to the as-of instant. Use **Šomēnes** or **Šogad** for the period through the displayed cutoff date, **Iepriekšējais mēnesis** or **Pagājušajā gadā** for a complete period, or **Iepriekšējie mēneši** to choose any of the last 12 completed calendar months. The shortcuts and CSV retain the exact as-of instant. Apply a changed cutoff with **Rādīt** before using a shortcut. If a transaction with an earlier recording timestamp commits after the report is shown and changes the export, the download returns HTTP 409. Refresh the register and review the updated totals before downloading again. The as-of filter limits recording timestamps and does not freeze database visibility across requests. Receipts use bank value dates, and other movements use Riga ledger dates subject to the TEST safeguard below. The D6 CSV includes redacted movements and opening and closing receipts, net allocations, unallocated funds and outstanding invoices. Quarantine remains separate.

**Owner decision, 21 December 2026, TEST only.** Retain future-valued receipt evidence immediately. In the Hub, allocation becomes available on the bank value date in Europe/Riga. Legacy early allocations and reversals appear in register balances from the later of their Riga recording date and the receipt value date. The CSV preserves the original recording timestamps and evidence IDs. Staff and parent invoice balances defer those payments until the value date. Existing allocations still reserve funds when validating allocation and correction writes. Confirm recognition policy and whether immutable historical report snapshots are required with the accountant under DEC-6.

## Receipt classification and family suggestions

Use **Saskaņošana** to filter all receipts by **Rēķinu maksājumi**, **Neklasificēti** or **Citi ieņēmumi**. The default **Nesadalītie** shows open balances excluding other income. Select **Visi maksājumi** for complete history. Low confidence never blocks manual invoice search or a confirmed allocation. Earlier unallocated receipts start unclassified. Active allocations put a receipt in the invoice group, including partial payments. Classification changes no ledger amount, register balance or export column. Other income is still included in the unallocated accounting total. Agree any new accounting subtotal separately.

### Verify a payment received before issuance in isolated TEST

Use an isolated TEST instance with staff rights for statement import and retention, allocation and invoice issuance. **Do not reimport a previously confirmed file.** The same bank transaction is recognised as existing. If the intended receipt already exists and its original is readable, skip the import. Otherwise use a fresh synthetic transaction with a unique bank reference.

1. In a second tab open **Rēķini → Testa rēķinu partija**. Choose **Pārklātais mēnesis**, select only the intended synthetic member and click **Priekšskatīt izvēli**. Verify there is exactly one issuable €100 row. Stop if already issued or ineligible. Leave confirmation for step 4. A preview creates no invoice.
2. In the first tab open **Izraksts**. Under **Avots / konts** select the matching TEST source and choose the fresh €125 XML. Its entire FiDAViSta payment purpose must equal the next TEST invoice number. Avoid concurrent issuance because preview does not reserve a number. Click **Priekšskatīt**. Check for one new receipt and no overlap or quarantine, then click **Apstiprināt importu** once.
3. Open **Saskaņošana → Nesadalītie** with **Visi datumi**. Find the payment by its purpose. Confirm €125 remains unallocated with no matching document. Keep this tab open.
4. In the second tab confirm just the one previewed row with **Apstiprināt un izsniegt 1 TEST rēķinus**. Check the issued number matches the purpose. No delivery is needed. Alternatively, for a single application use **Vietējie TEST rēķini → Pārklātais mēnesis → Priekšskatīt rēķinu → Apstiprināt un izrakstīt rēķinu** instead of the batch confirmation.
5. Reload the first tab normally, without importing again or pressing **Atjaunot izvērtējumu**. Find the receipt under **Jāpārbauda**. Expect the invoice number, €100 under **Var sadalīt** and €25 under **Iespējamais pārpalikums**. The invoice still has €100 outstanding and all €125 remains available. Stop before allocation or payer consent. An optional **Atjaunot izvērtējumu** should give the same result.
6. To test allocation separately, verify the row shows **Nesadalīti paliks 25,00 €** and **Apstiprināt sadalījumu · 100,00 €**. This button saves immediately. If you choose to confirm, reload and verify one €100 allocation, a zero invoice balance and €25 still unallocated. No payer link or advance decision is created. If another discrepancy requires review, use **Meklēt rēķinu** instead.
7. For a clean match repeat with another unissued installment and a new recent €100 payment. Look under **Rēķinu maksājumi**. Expect €100 applicable and no discrepancy.

**Saglabātie maksātāji** starts collapsed on each page load when active links are available. Expand the heading to see linked receipts. Closing the section leaves all links intact. **Atsaukt** revokes a link, so avoid it during a read-only check.

Ordinary reload checks committed evidence automatically. Stored import classifications and manual exclusions remain in place. A later exact reference needs a readable, verified original if no durable match exists. Original access is audited. Check rights, expiry, source configuration and filters if a suggestion is missing. Refresh after name edits. Restart all processes after environment or matching code changes. The [index and review rules](w2-reconciliation-intelligence.md#reassessment-and-review) describe the five-minute fallback and scan cost.

### Filters and matching

The worklist defaults to every date, newest bank value date first, in pages of 50. Date ranges include both endpoints. Quick filters cover the current month to date, the previous calendar month and the current year to date in Riga. **Visi datumi** clears the date range. **Importēts** on a receipt shows the time it was recorded during import. Manual receipts show **Reģistrēts**.

Payer and purpose search covers the selected tab and applied dates across all pages. The browser searches a single page locally when all results fit. For longer lists a debounced POST searches authorised, unexpired originals before pagination. A broad search can require decrypting multiple statements. Applying a narrower date range first can reduce this work. Search text stays out of URLs. Bulk selection only covers visible rows on the current page.

New imports compare the optional FiDAViSta counterparty holder name (`TrxSet/CPartySet/AccHolder/Name`, [FiDAViSta 1.01 statement specification](https://www.financelatvia.eu/wp-content/uploads/2018/08/FiDAViSta-standarta-1.01-apraksts.pdf#page=9)) or camt debtor name against guardian full names. A unique normalized match suggests the family’s eligible unpaid invoices. A full child name in the payment purpose can narrow the candidates. An exact invoice reference focuses the suggestion on that invoice. Amount alone never selects a child. Confirm the allocation manually, including splits.

| Synthetic example | Expected result |
| --- | --- |
| Known parent, generic transfer | Unclassified with family suggestions |
| Training fee naming one child | Invoice payment with that child’s candidates |
| Tournament fee or conflicting identities | Unclassified without membership suggestions |
| Donation, sponsorship or municipal funding | Other income |
| Missing bank transaction identity | Technical quarantine |

The rules use a limited Latvian vocabulary. Confidence labels explain the evidence and have no statistical calibration. Check ambiguous cases manually. Classification alone never remembers a payer. With explicit staff consent the [payer workflow](w2-reconciliation-intelligence.md) stores a separate keyed account association. Revoking it removes the recognition digest and preserves transaction identity. The classification history retains the actor, time, action, category, explanation, suggested member IDs and any exact invoice link. Treat these links as personal data. Raw payer names and descriptions are only read during parsing and remain subject to the existing original-file retention controls. Reimport preserves staff decisions.

Staff with D5 receipt-entry permission can select up to 50 fully unallocated receipts on the current page and choose **Atzīmēt kā citus ieņēmumus**. In **Citi ieņēmumi**, select receipts and choose **Atcelt klasifikāciju** before allocation. Undo restores an initial invoice suggestion or returns the receipt to **Neklasificēti**. Reload if a competing decision or allocation made the selection stale. Classification and allocation never edit a guardian relationship.

## Inspecting payment details

Statement previews, quarantine inspection, the worklist and allocation review show the payer, payment purpose and counterparty account where supplied. Staff need both bank import and retention permissions to read original data, plus the normal permission for the screen. The account field shows only the final four characters unless the staff member also has `view_native_statement_bank_details`. This mask applies to the Hub field. Authorised original downloads still contain the full XML.

New imports store row pointers into the encrypted original. The Hub checks the source, integrity and expiry, then audits each original used for display. It omits the details when access, integrity or audit checks fail. Purging an original also removes its pointers. A reimport never changes an existing receipt’s evidence. The migration does not infer links for earlier statements. The isolated LAN samples were linked after verifying their file digests, row identities, values and creation records. Manually entered receipts without linked bank evidence and expired originals have no bank details to show.

Use **Atlasīt šajā lapā** on **Nesadalītie** to remove them from future worklists with **Atzīmēt kā citus ieņēmumus**. Partially allocated receipts stay visible while they have a balance. Review the existing allocations before reclassifying the entire receipt.

## Quarantine review

The **Izraksts** badge counts unresolved items, including deferred ones. Open **Izskatīt** to check the reason, bank value date and available originals. Newly confirmed statements link to their quarantined rows. Older rows can lack a date or file link. The migration leaves those fields empty when the evidence is unknown.

Bank importers can enter a short reason, preview the decision and confirm it within 15 minutes. Keep personal information and bank details out of the reason. The history records the actor, time, reason and any linked receipt. The general audit log omits the reason.

- **Atlikt** keeps the item open for further investigation.
- **Ignorēt** closes it without changing receipts.
- **Saistīt ar esošu ieņēmumu** closes it against an independently verified existing receipt without creating another. Candidates must match the positive EUR amount and the value date when known, and come from the same bank source or an eligible manual source. Reversals and unsupported FiDAViSta credit types are excluded.
- **Reģistrēt ieņēmumu** is available for positive EUR payments with missing or invalid identity. Check for duplicates first. Use a separate manual source and a unique stable synthetic reference such as `fixture:verified-7`. The new receipt remains unallocated until staff allocate it in **Saskaņošana**.

Both receipt actions require D5 receipt-entry permission and explicit verification against the statement and books. An amount and date match alone cannot establish identity. Defer uncertain cases. All actions except deferral are final. The register shows quarantine separately until the closing decision takes effect, preserving earlier as-of reports.

## Retention and recovery

See the [D8 recovery procedure](w2-recovery.md). Compare the offline restored checkpoint before expiry maintenance. The expiry command remains available under a financial hold. Recheck that expired originals are absent before enabling access. A successful verification does not release the hold or authorize a retention change.

Confirmed originals live in a private Fernet-encrypted PostgreSQL table without public file paths or admin registration. This keeps storage, ledger and import audit in a single transaction. Downloads require the open TEST boundary and configured source, use attachment and no-store headers and require a successful redacted access audit. The file digest and ledger evidence survive deletion. With verified source bindings, identical bytes under the same source replay without creating another artifact or restarting retention, even after expiry. Unbound pre-0035 camt history still requires the retained originals described above, including for a replay. Different overlapping files have distinct originals and share receipt identity.

Access ends at the confirmation record's UTC creation instant plus six calendar months, clamped to the last valid day. At equality the download is denied. On 27 December 2026 the owner selected [nightly cleanup for all record types](decisions.md#d05-data-retention), including statement originals when import is disabled. This supersedes the hourly proposal. Live scheduling still requires separate approval. Once authorised, run `uv run python manage.py purge_statement_originals` nightly and alert on failure. Retry the same command after recovery. Physical reclamation depends on PostgreSQL maintenance.

Before activation, verify the [default MMS backup history](decisions.md#d03-backup-history) and approve operational retention across backups, WAL and replicas, key custody and deletion deadlines. Under the [backup expiry decision](decisions.md#d05-data-retention), encrypted backups follow their own approved schedule and may contain expired originals. Restrict restores to isolated systems, replay the purge before enabling access and verify expired originals are absent. Keep the Django secret protected separately from backups. This TEST implementation derives a domain-separated key from SECRET_KEY. Rotation requires re-encryption and a verified recovery plan before removing the old key. No cleanup schedule, backup policy or key migration was activated.

Actual overlapping FiDAViSta BankRef stability and CSV archive-code equivalence remain unverified. CSV import and cross-format matching are outside this workflow. Confirm live evidence, operational retention and accountant approval separately.

## Local verification

Use an isolated PostgreSQL 18 database with synthetic fixtures and a Chromium headless shell. The additional desktop and mobile browser script uses the optional Playwright Python package and the repository's existing browser discovery. Run the following from the repository root with the project environment active.

```bash
uv run pytest -q tests/acceptance/w2_{reconciliation,register,statement_import}
uv run pytest -q tests/billing/test_{native_reconciliation,native_financial_register,native_statement_import,fidavista_statement_import,dec6*,quarantine*,receipt*}.py
uv run pytest -q tests/acceptance/dec6_browser.py tests/acceptance/test_intelligence_browser.py tests/acceptance/test_reassessment_browser.py
uv run ruff check .
uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
```

The browser script exercises search, selection, split preview, overpayment confirmation and original download at 1440 × 900 and 390 × 844. It also covers quarantine registration on desktop and linking on mobile. The D5 browser regression covers confirmation and reversal. Keep request bodies and SQL parameters out of operational logging, including debug logging and external tracing.
