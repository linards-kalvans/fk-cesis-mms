# W2 — Questions for the accountant

**Status:** Open; owner decisions are proposals where accounting approval is required. No legal or tax conclusion is implied. No accountant answer is recorded as of 2026-12-14.
**Context:** The owner approved the synthetic sample invoice (contract revision 3) on 2026-12-13 and signed off the local test-only Hub and parent portal workflow on 2026-12-14. The UAT fixes are on `dev` through `730f05c`. Accountant, legal and tax review remain open. Target first send is late December 2026 or early January 2027, subject to all release gates.

## Recorded owner confirmations, 2026-12-13

- **Invoice Ninja was never used in production (reaffirmed 2026-12-14).** Exclude provider data migration and history reconciliation from W2. At the cutoff, confirm any invoices, obligations, prepayments or collections recorded outside MMS so the first native run can avoid duplicates.
- **Synthetic sample approved.** The owner approved the revision-3 synthetic sample invoice on 2026-12-13. It is a presentation and structure sample; it is not a legal template, a VAT wording decision, a numbering decision or permission to issue or send to parents.
- **Local test-only implementation.** Native issuance and a single synthetic delivery exist locally with a non-legal `TEST` series, an in-memory `locmem` mail sink, verified `.invalid` addresses and default-off gates. No production issuance, no real sending and no live parent communication have occurred.

## Local UAT sign-off, 2026-12-14

The owner approved hiding the Invoice Ninja panel on the native Hub payment page and displaying issued invoice details in the parent portal before PDF download. The portal continues to show payment status as unverified. The sign-off covers synthetic TEST invoicing through the Hub. Accountant decisions below and any live issue, real mail or staged launch remain open.

## Invoice content and legal treatment

1. Are the club's legal and bank details in the supplied examples correct for the invoices? Which seller, guardian, child and agreement fields are legally required?
2. The owner requires the child's full personal ID for tax-refund evidence, but not the parent's. Is that sufficient? May the recommended bank-transfer purpose contain the invoice number, child's name and full personal ID and service description? Approve exact wording and privacy handling.
3. The owner says monthly membership fees are not subject to VAT. What exact Latvian wording and tax treatment should the invoice display? Does that treatment also apply to upfront payment and any other relevant charges?
4. Is the proposed issue point the moment staff confirm and MMS commits a numbered immutable snapshot, before asynchronous PDF rendering and sending? If not, specify when a receivable is legally issued and how reserved numbers are handled.
5. Are PDF invoices sent as attachments plus authenticated portal links acceptable? Does the proposed electronic-document wording require revision? Are correction documents required as attachments too?
6. Approve a synthetic example invoice, including current versus next-month issuance, covered period, actual issue date, due date, payment instructions, discount, EUR values and rounding. The examples provided are references, not accepted legal templates. The revision-3 sample approved by the owner on 2026-12-13 is the current synthetic candidate for this review.

## Numbers, zero amounts and corrections

7. Is the existing `MMS-<billing record ID>-<installment sequence>` format acceptable as the legal invoice number even though it is not consecutive? Approve series, collisions with existing documents, starting/continuation rules, gaps and recovery; also approve credit/void document numbering and content.
8. The owner requires a €0 invoice and email for a billable installment reduced to zero, while excluded July/December months have no invoice. Is this acceptable, and how should a zero invoice appear in accounting and exports?
9. Confirm the proposed restriction: credits cannot exceed an invoice's unpaid balance; paid-invoice adjustments and refunds require an accountant-approved exception. Approve void criteria, allocation reversal, overpayment treatment, genuine bank reversals, outgoing transactions and any unsupported-case process.

## First cycle and interim reconciliation

10. Approve issue timing for current/next month, including issuing January invoices in late December. On 27 December 2026 the owner selected [one recurring due day per membership plan](decisions.md#d02-monthly-payment-deadlines) in the covered month. Use the last calendar day in months without the configured day. For issues on or after that deadline, the owner chose the next adjusted plan deadline strictly after the actual issue date. The owner selected the 10th for existing FK Cēsis plans unless explicitly approved otherwise. Confirm agreement wording, any exceptions and deadlines in excluded coverage months. Upfront uses a separately configurable due day, initially the same rule.
11. The owner requests that real invoices may be sent before MMS payment reconciliation is ready, with the accountant manually tracking bank payments every few days after the due date. This is a material change to F0. Can the accountant operate and approve this interim process, including owner, evidence, coverage, discrepancy handling and transition? What is the approved fallback if the 10 January MMS target is missed?
12. How will all interim bank receipts, partial payments, overpayments and earlier obligations be identified and reconciled exactly once when MMS is ready? Specify stable bank transaction identity and overlap checks; no invented receipts or double allocation. Before reconciliation MMS shows payment status not yet verified and sends no payment reminders.
13. The owner expects no manual January 2027 invoices. At the agreed cutoff, can the accountant confirm that expectation and flag any payments or prepayments covering the first-run periods? If the first run includes earlier months, check those selected periods for previously issued invoices too. Record any overlap before issuance. The bounded read-only MMS inventory authorized on 2026-12-11 remains pending.

## Statements, reporting and retention

14. Which Swedbank statement format is approved, and can a redacted representative sample with stable IDs and reference fields be supplied? How should missing IDs, conflicting rows, outgoing payments and bank reversals be handled?
15. What CSV/register fields and layout are required? Specify date filters, opening/closing and as-of balances, period movements, credits, voids, allocations, reversals, unallocated funds and separate quarantined rows.
16. What retention and access controls apply to bank files, transaction details, invoices and accounting exports containing children's personal IDs? Bank-data access and invoice issue/send are restricted to specifically authorized staff.
17. Approve recovery objectives and operator responsibilities with the infrastructure operator. After restore, all invoice/payment records, original PDFs, numbering and ambiguous sends must be reconciled before financial activity resumes; missing evidence keeps operations closed.

## Decision record

For each question record **approved / revised / rejected / deferred**, answer, accountant and owner where required, date, and supporting policy. Do not copy real personal IDs or full bank transaction data into this document. Production access, deployment, activation and live sending remain separate authorizations; local test-only progress does not satisfy any of them.
