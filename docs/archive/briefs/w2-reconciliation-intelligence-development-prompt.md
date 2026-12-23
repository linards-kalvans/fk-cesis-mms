# Implement W2 payment re-evaluation, additional payer recognition and discrepancy review

Implement all three features in FK Cēsis MMS in this session. Deliver working code, migrations as needed, tests, a security and privacy review, and operator and LAN acceptance notes. Start from the current local workspace. Read AGENTS.md and applicable directory instructions, inspect Git status and diffs, and preserve the existing changes. The accepted DEC-6 implementation may include untracked files. Check that the baseline exists before editing. Work locally behind existing TEST gates with synthetic identities, invoices and bank XML. Keep the owner’s LAN data intact.

## Read first

- [W2 delivery plan and owner decisions](../../w2-native-billing-delivery-plan.md#dec-6-income-classification), particularly [additional payers and payment discrepancies](../../w2-native-billing-delivery-plan.md#additional-payers-and-payment-discrepancies).
- [DEC-6 operations and LAN acceptance](../../w2-dec-6-operations.md), [prior development brief](w2-dec-6-development-prompt.md) and [milestones](../milestones-2026-12-23.md).
- Inspect the billing services in `apps/billing/`, especially `receipt_matching.py`, `receipt_classification.py`, `native_statement_import.py`, `statement_details.py`, `statement_retention.py`, `native_reconciliation.py`, `native_corrections.py`, `quarantine_review.py` and `native_financial_register.py`. Trace the Hub through `apps/admin_hub/reconciliation_views.py`, `receipt_list.py`, `statement_import_views.py` and the corresponding templates.

The owner accepted the current local TEST worklist on 2026-12-18. The baseline includes billing migrations through 0031 and core through 0023. Preserve the Latvian Hub, manual invoice search even at low confidence, partial and split allocation, linked reversals, reversible bulk classification, audited statement access, 50-row pagination, cross-page payer and purpose search, date filters and sorting. Keep the default **Nesadalītie** view open to all dates. Preserve both Swedbank FiDAViSta 1.01 and camt.053 and all existing duplicate, stale-preview and overpayment checks.

## 1. Re-evaluate unresolved receipts

The motivating example is LAN receipt #2. It predates classification. Its purpose is exactly `TEST-W2-0001`, the receipt is €125 and the invoice had €100 outstanding. The UI showed **Nav klasificēts** even though a fresh preview identified the invoice. Reproduce this with independent synthetic data. Never hard-code LAN identifiers or assume its balances are unchanged.

- Share one explainable matching policy between new imports and existing receipts. Reconsider outstanding money when a matching invoice appears, a rule or payer link changes, or a correction, allocation or reversal changes the evidence. Provide an explicit staff refresh path for older receipts. Document the automatic trigger or freshness strategy and how it scales. Avoid recomputing the entire history on each page load.
- For the example, show a high-confidence exact match, €100 available to apply and €25 potential excess. Keep manual confirmation mandatory. A previously paid invoice can explain a discrepancy but cannot receive a new allocation.
- Recheck current eligibility, outstanding balances and remaining money. Preserve staff classifications, prior decisions, active allocations, reversals and previously issued evidence. Reassess only the remainder of split or partial payments. Keep re-evaluation idempotent and explain why a suggestion changed. Reading a page must never post money or silently override staff decisions.
- Use only verified row pointers and authorised, unexpired evidence. When a file has expired, a pointer is missing or the payer cannot be identified, use only permitted durable evidence and keep manual search available. Never infer a bank row from amount and date alone.

## 2. Recognise additional payers

A different parent, grandparent or third party may pay for one or more children. Offer **Atcerēties maksātāju** after a verified staff allocation. Show which children the choice covers, including splits. Let authorised staff inspect, correct and revoke these links. Require explicit agreement before remembering a payer. Never change guardianship, registration, identity records, portal access or document permissions.

- Distinguish the payer from the transaction. BankRef identifies a transaction. Validate an appropriate stable counterparty account field for each supported format. Use a scoped keyed identifier with an explicit secret and rotation policy. A name, amount, reference or last four digits alone cannot establish identity. Handle absent, invalid, shared or changed accounts conservatively. Do not retain new plaintext bank details.
- Implement and test a deterministic, explainable policy. Repeated distinct confirmed payments may strengthen suggestions. Replays and multiple allocations from the same receipt must not inflate confidence. Reversals, corrections and revocations must invalidate unsupported suggestions. Test several payers per member and several members per payer.
- Prefer explicit invoice evidence over historical patterns. Surface conflicts for staff review. Never infer membership dues solely from a familiar payer. A donation by a parent is still other income. Tournament payments without an appropriate invoice remain available for manual review without automatically suggesting dues.
- Define access, audit, retention, deletion and key management for remembered identifiers separately from original-file retention. Use synthetic TEST configuration only. Keep live enablement open pending validation of real bank evidence and policy approval. If a stable identifier cannot be established, disable learning for that case and continue the other features.

## 3. Add a Jāpārbauda review queue

Surface credible invoice-related discrepancies in **Saskaņošana**, separately from technical quarantine in **Izraksts**. Include a count, reason, payer and purpose where permitted, payment date, receipt amount, allocated amount, remaining funds, relevant invoice balances and plausible alternatives. Include fully allocated receipts when evidence suggests the wrong child. Preserve search and pagination across the whole review queue.

Use these configurable starting thresholds in TEST. Document the balance and date used for each calculation and test boundaries.

- Significant excess requires both at least €10 and at least 25% above the expected amount. Handle a zero balance separately. Retain the existing import warning for smaller overpayments.
- Review an explicit payment toward an already paid invoice or a conflicting payer/member association immediately.
- Review likely invoice funds still unallocated after 14 days, and two consecutive unexplained remainders for a recognised payer.
- Highlight a possible sibling mismatch when a related child has unpaid invoices and another has unexplained excess. Distinguish genuine split payments, intentional advances and multiple payments against one invoice. Avoid false positives from subtracting the receipt’s own allocation twice.

Give staff a path to the existing correction and allocation workflows. Allow acknowledgement of an advance or dismissal with an audited reason. Deduplicate findings, close resolved cases and reopen only when material evidence changes. No automatic movement of funds, parent notifications or red technical alerts. Ordinary donations, grants, sponsorships and unidentified general income require no explanation and must not generate invoice-related warnings.

## Safety and verification

Keep business rules in billing services. Enforce server-side TEST gates, source scope, staff permissions, CSRF, private no-store responses, redacted audits and the existing shared lock order. Revalidate under lock before writes. Preserve the six-month original expiry, account masking and separate export permission. Keep sensitive data out of URLs, logs, audit metadata, exports and test artifacts. Classification, suggestions and review decisions alone must leave D6 register and CSV figures unchanged.

Write meaningful tests early. Include late invoice creation, the €125 example, exact-reference conflicts, a second guardian, sibling splits, duplicate imports, equal amounts, corrections and reversals, an already paid invoice, threshold boundaries, advances, dismissed cases, missing and expired evidence, denied access, audit failure rollback and concurrent decisions. Verify that a recognised parent’s donation and an unrelated club transfer generate no alerts.

Use isolated PostgreSQL and synthetic fixtures. Run the new tests and relevant existing billing, D5–D7 and browser suites, including `tests/acceptance/dec6_browser.py` explicitly. Run Ruff, relevant mypy, Django system checks and migration drift checks. Verify the actual Latvian UI in Chromium at desktop and mobile widths, including more than 50 receipts. Independently review consequential changes and resolve findings. Report exact test results, limitations, configuration and migration steps, and a short owner walkthrough with expected outcomes. Update AGENTS.md and the W2 docs. Leave owner acceptance pending.

Custom invoice issuance, external AI, real bank files, live billing, production changes, deployment and D8–D10 are outside this increment. Do not commit or push without instruction.
