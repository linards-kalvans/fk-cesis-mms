# Parent financial overview in TEST

The parent opens **Mani rēķini** in `/portal/`. The summary covers the family's visible EUR TEST invoices. Each card identifies the child and issued document, keeps the original amount, and shows recorded payments, credits and remaining balance. The PDF stays unchanged after payment or correction.

## Scope and safeguards

- Use an isolated synthetic environment. The existing delivery and reconciliation switches must be on along with `NATIVE_INVOICE_TEST_PARENT_BALANCES_ENABLED=true`. The latter defaults to false. It grants no staff rights and enables no sending or financial writes.
- Only a currently owned, accepted TEST delivery with a valid original PDF is eligible. Failed, pending, unknown, undelivered and other families' invoices do not contribute. The overview excludes non-EUR invoices and all legacy rows. Other currencies keep the unverified message.
- The Hub and portal share the same ledger query. Each balance subtracts credits and unreversed allocations once the receipt reaches its bank value date in Europe/Riga. Unallocated receipts and suggested matches never count. No recorded payment is described as such. The portal makes no overdue determination.
- A pause, recovery flag or database hold hides balances while preserving approved original access. If a visible EUR balance is invalid, omit the family total. No bank details, allocation references, fee explanations or staff notes are needed to display the amounts.
- A zero-value invoice requires no payment. D4 forbids voids after a delivery attempt and blocks delivery of voided documents. Defensive void rendering is regression coverage only.

## Synthetic walkthrough

1. Use a verified test parent with two children and one accepted EUR 50 invoice each. Keep another family's test account separate. Confirm the parent sees two original amounts and a EUR 100 balance.
2. Credit EUR 10 against the first invoice with the required verified evidence before allocating payments. Allocate EUR 15 to the first and EUR 50 to the second. Reload. Expect EUR 65 paid, EUR 10 reduction and EUR 25 remaining. Check both children's cards and original PDFs.
3. Reverse the EUR 15 allocation through the staff workflow. Reload. Expect EUR 50 paid and EUR 40 remaining. No reversal reason or payment reference should be visible.
4. Sign in as the other family. Confirm neither invoice nor the summary is visible and direct PDF access is refused. Recheck on phone and desktop.

Run the following on an isolated PostgreSQL 18 database with Chromium and synthetic providers. The sibling arithmetic test uses direct evidence fixtures. The browser case exercises a separate EUR 50 document with EUR 12 allocated and EUR 38 remaining, original download and cross-family denial.

```sh
uv run pytest -q tests/billing/test_parent_finances.py tests/acceptance/test_invoice_actions.py tests/admin_hub/test_native_invoice_list.py tests/acceptance/w2_portal_polish
```

The existing staff LAN instance has no accepted deliveries and delivery is disabled. Preserve its settings and financial records. Owner walkthrough and live activation are separate decisions.

## 20 December 2026 verification

The focused PostgreSQL 18 rerun passed 26 tests after adding the hold check. Three separate regression runs passed 47 delivery, 29 delivery and ledger acceptance, and 38 proxy and settings tests. Ruff, mypy, Django checks, independent review and recheck passed. The full repository suite was not rerun for this increment.

A separate temporary parent-only LAN TEST instance uses an isolated PostgreSQL cluster, synthetic accounts, local memory email and distinct session and CSRF cookies. The staff LAN database and settings were left untouched. The walkthrough uses two issued PDFs with accepted synthetic deliveries and fixture credit and allocation rows. It starts at step 2 after allocation. Staff operations are unavailable here. Chromium at 390 and 1440 pixels used the existing test sign-in preview, reloaded the portal, verified the three totals, matched both original PDF hashes and confirmed the other account could neither see nor directly download either invoice. Billing fingerprints were unchanged.

## Owner approval

On 20 December 2026 the owner approved the parent LAN TEST overview, including the layout, per-child invoice details, payment and credit information, family balance and original PDF downloads. The demonstrated family had two EUR 50 invoices, a EUR 10 credit, EUR 65 paid and EUR 25 remaining. One invoice was fully paid and the other partially paid.

The approval covers this synthetic walkthrough only. Formal F1 acceptance, deployment and live activation remain separate decisions.
