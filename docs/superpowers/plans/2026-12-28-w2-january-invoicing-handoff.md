# FK Cēsis MMS — W2 January 2027 invoicing handoff

28 December 2026 · Fresh-agent implementation prompt

Act as engineering lead for FK Cēsis MMS.

Your assignment is to implement and verify the agreed W2 pre-production application changes for January 2027 invoicing.

The owner has completed the F2 requirements questionnaire. Implementation of the bounded application changes below is authorised. Minimise changes before launch.

Do not repeat questions already answered in the decision register, readiness documentation or this prompt.

## 1. Starting point

Read the following files from the repository root.

- `AGENTS.md`
- `docs/README.md`
- `docs/w2-readiness.md`
- `docs/w2-native-billing-delivery-plan.md`
- `docs/w2-accounting-alignment.md`
- `docs/w2-dec-6-operations.md`
- `docs/w2-reconciliation-intelligence.md`
- `docs/w2-recovery.md`
- `docs/local-billing.md`
- `docs/local-agreement-pdfs.md`
- `docs/decisions.md`
- `docs/business-rules.md`
- `docs/architecture.md`
- `docs/roadmap.md`
- `docs/testing.md`

Start on `dev`.

The last inspected HEAD was `488412c`, with substantial uncommitted documentation and invoice template changes.

Inspect git status, recent commits, staged and unstaged diffs, and relevant untracked files before editing.

Preserve all existing work, including the following files and changes.

- `templates/billing/native_invoice.html`
- `templates/billing/_native_invoice_description.html`
- `tests/billing/test_local_issuance.py`
- `tests/billing/test_local_upfront.py`
- `tests/acceptance/test_local_billing_evidence.py`
- `docs/local-billing.md`
- Existing M0 and W2 documentation changes.

The invoice description partial was untracked at handoff. Include it in the integrated candidate and verification.

Preserve unrelated attachments, archives, fixtures, bundles and local configuration.

## 2. Engineering workflow

Follow the repository's native Codex workflow.

Use `mms-plan`, `mms-test`, `mms-implement`, `mms-review` and `mms-accept` as applicable.

Use native subagents with the configured project roles.

Delegate independent read-only investigation of three areas.

1. Invoice generation, personal ID handling, privacy and payment instructions.
2. Agreement template versioning, preview, publication, existing originals and pending document jobs.
3. FiDAViSta reference recognition, reassessment, reconciliation, duplicate protection and series scope.

Coordinate the investigations yourself. Avoid overlapping writes. Children must not delegate.

Establish the baseline before implementation. Define observable acceptance criteria and failure cases. Add meaningful regression coverage before changing behaviour.

Implement bounded changes, inspect the combined diff, perform at least two rounds of self-review and obtain an independent review from a fresh `mms-reviewer`.

Resolve findings and obtain an independent recheck where necessary. Then obtain independent acceptance from a fresh `mms-acceptance` agent against the same candidate.

Identify the candidate by HEAD and a digest covering all relevant pending changes, including untracked assets.

Work autonomously through implementation and verification. Ask only if a genuinely unresolved decision materially changes scope, safety or financial behaviour.

## 3. Invoice template and personal ID

Preserve the owner's existing invoice template adjustments.

The owner and accountant have confirmed that the child's full personal ID must appear on newly issued invoices.

The current native issuance service deliberately supplies an empty personal ID in local billing mode. Change the appropriate issuance and immutable snapshot logic.

### Requirements

- Include the child's full personal ID on monthly and annual invoice PDFs.
- Do not include the guardian's personal ID.
- Preserve the existing member description, monthly period and annual season wording.
- Retain the owner's intended optional bank payment description, including the child's full name, personal ID, service and applicable period or season.
- The optional description supports parents who use bank payment evidence for tax-refund purposes.
- Do not promise tax eligibility or guaranteed acceptance of any specific evidence.
- Keep personal IDs out of email subjects, email bodies, logs, exception messages, URLs, audit metadata and unrelated exports.
- Preserve the existing restricted PDF access controls, recipient eligibility and delivery safeguards.
- Preserve imported-member delivery to the exact staff-confirmed address under the existing rules.

For the owner's payment instruction, correct only the Latvian typo “numur” to “numuru”.

### Approved instruction

> Maksājuma mērķī norādi rēķina numuru: [invoice number]

Do not change “norādi” to “norādiet”. Do not replace it with “Ieteicamais maksājuma mērķis”. Do not remove the optional description or personal ID.

Keep the line item and ordinary invoice description consistent with the owner's current template.

### Missing personal ID

- Block issuance for the affected member.
- Display a clear Latvian validation reason.
- Recheck eligibility during confirmation.
- Do not consume an invoice number or create a PDF.
- Continue processing other eligible batch rows.
- Require fresh preview after correcting the record.
- Cover single, monthly, annual and batch issuance.
- Include imported members where applicable.
- Test a personal ID changed or removed after preview.

Preserve previously issued invoice originals, stored bytes, numbering, historical access and replay behaviour.

No regeneration of previous invoices.

## 4. Existing invoice test failures

A previous focused PostgreSQL 18 run reported **11 passed, 4 failed**.

The four failures concerned payment instruction wording in the following files.

- `tests/billing/test_local_issuance.py`
- `tests/billing/test_local_upfront.py`
- `tests/acceptance/test_local_billing_evidence.py`

A disposable experiment passed all 15 tests using an earlier wording and excluding the personal ID from the optional description. That experiment is superseded.

Reproduce the actual current baseline.

Update tests to reflect the latest approved requirements. Do not weaken assertions merely to make tests pass.

Inspect rendered PDF contents, not only HTML.

Verify Latvian characters, names, personal ID placement, monthly and annual descriptions, invoice numbers, totals, deadlines, payment instructions, overflow, wrapping and page layout.

Use synthetic data exclusively.

## 5. Agreement template

Create a new version of the local agreement template containing the following exact owner-approved wording.

> 4.5. Futbola klubs atbilstoši Vecāka reģistrācijas laikā izvēlētajai maksāšanas kārtībai izraksta Vecākam rēķinu par visu sezonu vienā maksājumā vai atsevišķus rēķinus par katru mēnesi, par kuru veicama līdzfinansējuma maksa. Rēķina summa tiek aprēķināta, ņemot vērā Līguma 4.1. punktā noteikto līdzfinansējuma maksu un Vecākam piešķirtās atlaides. Apmaksa tiek veikta bezskaidras naudas norēķinu veidā, pārskaitot rēķinā norādīto summu uz Futbola kluba norādīto bankas kontu.
>
> 4.6. Vecāks veic samaksu līdz kārtējā mēneša 10. datumam par tekošo mēnesi, iemaksājot maksu norādītajā Futbola kluba norēķinu kontā.

The canonical wording is also recorded in [W2 readiness](../../w2-readiness.md#terms-to-reconcile-before-first-issuance).

Do not introduce clause 4.6.1.

Annual and late-payment deadlines remain communicated through the invoice itself.

### Requirements

- Preserve `v1-2026-11` as an immutable historical version.
- Introduce a new version using established conventions.
- Preserve existing signed and generated originals.
- Preserve existing agreement numbering and backends.
- Preserve legacy DocuSeal compatibility.
- Verify paper and electronic signing variants.
- Update the registration agreement preview.
- Preserve renderer security, digest-pinned assets, provenance and snapshot cleanup.
- Test pending and failed jobs across the transition.
- Prevent stale publication and silent changes to previously approved historical evidence.
- Do not silently rebind existing jobs to incompatible content or invent missing data.
- Verify rendered documents and page breaks.

The owner and accountant confirmed the transition to current-month billing from 1 January 2027. Parents were notified during meetings in early December 2026.

Do not modify historical agreements or existing issued financial obligations.

## 6. Invoice numbering

| Owner decision | Value |
| --- | --- |
| Production series | `FKC-2027` |
| Expected first invoice | `FKC-2027-0001` |
| Cutover | 1 January 2027 |
| First intended issuance | 2–5 January 2027 |

The owner confirmed this series is unused externally.

Use the existing `NATIVE_INVOICE_SERIES` configuration. Verify compatibility with the chosen series using synthetic settings and tests.

Do not change production infrastructure or configuration. Do not hardcode the production series into application business logic.

Numbering follows the actual issuance year, including eligible historical charges issued in January 2027.

Never reuse voided numbers. Never reset or seed an existing sequence. Preserve concurrent numbering and rollback guarantees.

Verify the full number consistently across these surfaces.

- Single and batch issuance.
- PDF rendering.
- Hub and Django admin.
- Parent portal and downloads.
- Invoice delivery.
- Statement matching.
- Financial register and corrections.

Automatic year rollover is explicitly deferred until before January 2028. Do not implement it now.

Existing agreement numbering remains unchanged. It already follows an independent annual sequence.

## 7. Payment reference matching

**This is a required launch feature.**

Inspect the following files and related importer, reassessment and review services.

- `apps/billing/native_statement_import.py`
- `apps/billing/receipt_intelligence.py`
- `apps/billing/receipt_classification.py`
- `apps/billing/native_reconciliation.py`

Currently, exact reference recognition requires the complete payment purpose to equal an invoice number.

Enhance recognition so a single complete valid invoice number at the beginning of a payment description is recognised when followed by optional descriptive text.

| Payment purpose | Expected result |
| --- | --- |
| `FKC-2027-0001` | Recognise the invoice. |
| `FKC-2027-0001 Biedra maksa — [synthetic name]` | Recognise the same invoice. |
| `FKC-2027-0001 [synthetic name and personal ID] (2027-01)` | Recognise the same invoice. |

Preserve existing supported series and structured reference behaviour. Avoid hardcoding one club or one year.

Define safe, bounded reference parsing. Require complete token boundaries and canonical identity.

Test and reject unsafe or ambiguous automatic suggestions.

- Multiple distinct invoice numbers.
- Invalid, partial or extended numeric references.
- Foreign series.
- Conflicting structured and unstructured references.
- Agreement references mistaken for invoice references.
- Nonexistent, voided or otherwise ineligible invoices.
- Conflicting payer or ownership evidence.
- Unsupported reference formats.

Investigate the potential overlap between agreement numbers such as `FKC-2027-001` and invoice numbers such as `FKC-2027-0001`, including larger sequence numbers.

Do not introduce false-positive matches.

Apply consistent recognition across import preview, confirmation, existing receipt reassessment and any related matching surfaces.

Preserve the following safeguards.

- Explicit manual allocation.
- Existing discrepancy and excess-payment checks.
- Staff consent for remembered payer associations.
- Transaction identity and BankRef deduplication.
- Existing quarantine behaviour.
- Bank account and source bindings.
- Privacy and retention rules.
- Original receipt and allocation evidence.
- Stale confirmation and concurrency protection.

Payment reference recognition must never itself allocate money or modify balances.

Do not copy raw payment descriptions or personal IDs into new persistent fields, logs or audit payloads.

## 8. Regression and acceptance requirements

Use isolated PostgreSQL 18, Python 3.14+, locked uv dependencies, disabled dotenv, temporary private storage, fake providers and captured email.

Check the environment safely before running tests.

Run the relevant existing and new tests, including the following.

```bash
uv run pytest -q tests/billing/test_local_issuance.py
uv run pytest -q tests/billing/test_local_upfront.py
uv run pytest -q tests/acceptance/test_local_billing_evidence.py
uv run pytest -q tests/billing/test_native_issuance.py
uv run pytest -q tests/billing/test_local_discounts.py
uv run pytest -q tests/billing/test_native_delivery.py
uv run pytest -q tests/billing/test_fidavista_statement_import.py
uv run pytest -q tests/billing/test_native_statement_import.py
uv run pytest -q tests/billing/test_receipt_intelligence.py
uv run pytest -q tests/agreements
uv run pytest -q tests/registrations/test_agreement_template_preview.py
```

Find and run other affected tests, including browser, reassessment, reconciliation and permission coverage.

```bash
uv run pytest -q -m "not slow"
uv run pytest -q
uv run pytest -q tests/acceptance/dec6_browser.py
uv run ruff check .
uv run mypy .
uv run python manage.py makemigrations --check --dry-run
git diff --check
```

Use strict Chromium acceptance according to `docs/testing.md`. Verify actual desktop and phone workflows, submission, reload and downloaded PDF contents.

Use independent PostgreSQL connections for relevant financial concurrency tests.

Verify zero-value invoice issuance and captured delivery using existing capabilities. The owner approves zero-value invoices only if no additional feature development is required for that behaviour.

Verify mixed batches with valid members and missing IDs, stale previews, retries, duplicate submission, unchanged historical PDFs and unchanged numbering after failure.

Produce synthetic monthly invoice, annual invoice and agreement PDF samples for owner and accountant review.

Do not use real member details in samples.

## 9. Out of scope

Do not implement the following.

- Automatic annual invoice numbering rollover.
- Automatic payment allocation.
- Automatic overpayment carry-forward.
- Payment reminders.
- Replacement invoice workflows.
- Separate credit-note PDF generation.
- Changes to staff roles or permissions.
- New parent verification requirements.
- M1 organisation configuration or multi-club architecture.
- Infrastructure or monitoring changes.

Preserve existing W2 safeguards, financial holds, recovery boundaries and activation switches.

No production data access. No real bank imports. No live provider calls or email. No LAN updates or external server exposure. No deployment, commit, merge or push.

## 10. Documentation and final report

Update the owning documentation and readiness record for changes actually implemented.

Preserve the approved decisions recorded on 28 December. Distinguish historical evidence from current verification.

Return the following.

- Executive readiness summary.
- Changed paths and rationale.
- Baseline failures and final test results.
- Independent review findings and rechecks.
- Browser and PDF acceptance evidence.
- Synthetic document samples.
- Remaining risks and skipped checks.
- Exact configuration requirements for infrastructure.
- Remaining F0/F1/F2 evidence and operational approvals.

Do not declare F2 complete solely because application tests pass.

The final rendered invoices require joint approval by the owner and accountant. Deployment, activation, issuance, delivery and bank operations require separate authority.

Proceed autonomously with the agreed implementation.
