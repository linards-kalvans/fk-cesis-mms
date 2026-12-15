# W2 D5 manual TEST reconciliation acceptance

Frozen against the owner-approved [BRIEF.md](BRIEF.md) and the [D4 shared lock and correction contract](docs/w2-native-corrections-design.md). The preimplementation baseline is `4250c8b` (D4 product baseline `28ffcf1`). The fixed test instant is 9 May 2026 at 12:00 Europe/Riga and the synthetic receipt value date is 8 May 2026. A candidate passes only when every criterion below passes with zero failures, errors or skips. Receipt entry, allocation and reversal are local TEST operations. D6/D7, openings, real bank data, outgoing payments, refunds, genuine bank reversals, paid-invoice correction exceptions, parent payment status changes, deployment and activation are deferred. DEC-4 and DEC-6 remain open for live policy.

## Interfaces frozen for acceptance

- **Gate and scope.** `NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED` defaults to false. An active gate, valid configured TEST series and an explicit `NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES` mapping from synthetic source/account key to staff label are required. The fixture uses two `fixture:` keys. A receipt reference also carries the explicit `fixture:` marker. The source/account key and reference together are the stable identity for a later importer. Amounts are positive plain decimal EUR values with zero, one or two fractional digits. Canonically equal values replay exactly.
- **Hub route.** `admin_hub:native-reconciliation` reverses without arguments to a dedicated Hub page linked from the authenticated Hub queue. GET lists staff-visible receipts and `?receipt=<pk>` shows the receipt's amounts and history. Active staff can read. The separate permissions `billing.record_native_payment_receipt`, `billing.allocate_native_payment_receipt`, and `billing.reverse_native_payment_allocation` authorize their respective writes, independent of issuance and corrections. Each write or preview uses POST to the same route with CSRF. Successful writes render or redirect to the original/selected receipt, and the final receipt view is reloadable by GET. Invalid, stale or unauthorized writes return a controlled 4xx. Receipt identity conflicts return 409, including a changed currency under a known identity.
- **POST forms.** Forms have `data-d5-form` equal to their hidden `intent`. `record` accepts `source`, `reference`, `currency`, `value_date` (ISO date) and `amount`. `preview_allocate` accepts `receipt` and paired repeated `document` and `amount` values for the selected invoices. `preview_reverse` accepts `receipt`, `allocation` and `reason`. The two preview responses supply `confirm_allocate` or `confirm_reverse` with the selected values, `preview_token`, `operation_id` and CSRF as hidden fields. Bind the operation identity, actor, scope, payload and financial state in the signed preview. Canonicalize split pairs by document so presentation order does not change the selection. Recheck under lock. An exact confirmation replay may return the prior result or a controlled 409 and produces no additional effects. Changed payload under the same operation identity is refused. Receipt entry has its own durable source/reference identity.
- **Browser selectors.** Receipt detail has `data-d5-receipt="<receipt-pk>"` containing the reference and a visible `data-d5-remainder`. Invoice rows use `data-d5-invoice="<document-pk>"` with visible `data-d5-outstanding` and, on preview, `data-d5-allocated`. The allocation form offers document checkboxes and paired amount controls. It submits only selected document/amount pairs. The reversal form offers an allocation selector and reason input. History rows have `data-d5-history="allocation"` or `"reversal"`, `data-d5-allocation="<original-allocation-pk>"` and, for allocation rows, `data-d5-document="<document-pk>"`. The reversal history renders the staff actor and reason. Money can use a dot or comma decimal separator. These selectors carry no copy or styling requirement.
- **Durable evidence.** The billing models expose `NativePaymentReceipt(source, reference, amount, currency, value_date, actor)`, `NativePaymentAllocation(receipt, document, amount, actor)` and `NativePaymentAllocationReversal(allocation, actor, reason)`. These fields and relationships are the test interface. A reversal appends one linked row and retains the original allocation. A split has one audit and may contain several allocation rows. Document number, copied invoice data, original PDF and hash stay immutable.
- **Service and audit.** `apps.billing.native_reconciliation.receipt_remaining(receipt)` returns a Decimal. The existing `apps.billing.native_corrections.net_valid_allocations(document)` and `outstanding(document)` read durable evidence. Each financial operation invokes `apps.billing.native_reconciliation.append_reconciliation_audit(...)` after ledger insertion and inside the same transaction. The database audit actions are `native_payment_receipt_recorded`, `native_payment_allocated`, and `native_payment_allocation_reversed`. The first two target `native_payment_receipt` and the receipt PK. Reversal targets `native_payment_allocation_reversal` and the reversal PK. Each audit identifies the staff actor and omits the raw reference, free-text reason, personal data and PDF content. The argument signature for the audit helper, internal writer APIs and HTML layout are implementation choices.
- **Locks.** Apply the D4 hierarchy in one transaction. Lock affected BillingRecords ascending, issued NativeInvoiceDocuments ascending, and any required Agreement and Member rows in the documented positions. Then lock receipt rows ascending and dependent rows ascending. Recheck receipt and invoice identity, currency, eligibility, effective correction state and both financial limits under those locks. Outstanding is immutable issued amount plus effective signed opening adjustments minus valid net allocations and effective credits, with void terminal. D5 introduces no opening adjustments.

## Running acceptance

Run the commands below from the repository root with Python 3.14 via `uv`. Set `DATABASE_URL` to an isolated local PostgreSQL 18 instance with a test role allowed to create the pytest database. Use no deployed database or real provider configuration. Use the existing test stub modes and export both browser settings.

```bash
export W2_STRICT_ACCEPTANCE=1
export W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell
```

The D5 PostgreSQL and Chromium tests are mandatory. The browser test invokes Chromium with `subprocess.run` and `--dump-dom`, uses a test-only Django login bootstrap, and submits all five real Hub POST forms with Chromium's native form submission. The race harness uses separate PostgreSQL sessions and waits until both requests contend on database locks before releasing a held parent row.

## Numbered acceptance criteria

1. **Environment.** Disposable PostgreSQL reports major version 18.

   Run `uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_entry.py::test_postgresql_18_required`. Expected `1 passed`.

2. **Authenticated Hub journey.** Chromium discovers the reconciliation page from the Hub, records EUR 120 once, and previews two EUR 50 allocations with two EUR 50 outstanding balances and EUR 20 unallocated. Chromium confirms the split, previews and confirms a reversal, reloads the staff result and sees EUR 70 unallocated with EUR 100 and EUR 50 outstanding. Dumped DOM reports `D5_BROWSER_RECEIPT_SPLIT_REVERSAL_OK`. Database evidence shows one receipt, two allocations, one linked reversal with the actor and reason, and immutable originals.

   Run `uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_browser.py`. Expected `1 passed`.

3. **Receipt identity and validation.** Equal amounts entered as `120`, `120.0`, and `120.00` resolve to the original receipt and audit. Changed amount, currency or value date conflict without writes. The same reference on a different configured source is a separate receipt. Invalid amounts, currencies, sources, dates and references have no durable effect.

   Run `uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_entry.py -k 'receipt_identity or invalid_receipt'`. Expected `12 passed`.

4. **Staff access and write boundaries.** The default gate is off. Anonymous and nonstaff users, including the verified parent, cannot read the page. A staff reader has no write access. Individual record, allocate and reverse permissions each grant only their own action. Missing CSRF fails on receipt entry and on both preview and confirmation for allocation and reversal. Closed gate, absent source and missing or non-TEST series deny both stages with no effects. Revoking the previewing actor's permission blocks signed confirmation.

   Run `uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_entry.py -k 'default_off or distinct_permissions or missing_csrf or boundary_rechecked'` and `uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k revoking`. Expected `9 passed` and `2 passed`, respectively.

5. **Financial limits, scope and atomicity.** Partial and split allocations work, multiple receipts can pay one invoice, and unmatched funds remain available. Neither a bad split line nor a newly ineligible document may cause any partial ledger or audit effect. Refusals cover precision, nonpositive values, invoice/receipt limits, bad invoice identity, wrong series or currency, legacy/provider markers and terminal void. The D4-issued amount and immutable evidence remain intact.

   Run `uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k 'multiple_receipts or split_preview or scope_rechecked'`. Expected `13 passed`.

6. **Signed confirmation and reversal.** Repeating a confirmation creates one effect. Edited amounts, reversal reason, invoice choice, target receipt, operation identity and altered token fail. A different authorized actor cannot confirm. A changed balance invalidates even a preview whose requested split still fits. Reversal requires a reason and the original receipt, releases the original receipt funds, and preserves the allocation row.

   Run `uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k 'signed_replay or stale_actor'`. Expected `2 passed`.

7. **Private audit and rollback.** Exactly one actor-linked redacted audit accompanies each committed financial operation. Staff audit and logs omit the reference, reason, names, email, personal ID and PDF bytes. D5 makes no external or mail calls. An injected exception after evidence and audit insertion restores both ledgers and audit for receipt, split and reversal. The same operation can then commit once.

   Run `uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k 'audit_failure or redacted_audit'`. Expected `4 passed`.

8. **D4, provider and parent semantics.** D4's hook reads real allocations and blocks even affordable corrections while they are active. Reversal does not supply independent verified-zero evidence. A valid credit and later allocation share the calculation, and reversing the allocation leaves the credit effective. The original invoice remains byte-identical with its original number, snapshot and hash. Provider record and installment fields and the parent's unverified-payment semantics are preserved.

   Run `uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k 'd4_hook or effective_credit'`. Expected `2 passed`.

9. **Shared PostgreSQL concurrency.** Two EUR 70 allocations against a EUR 100 receipt create one effect. An incompatible EUR 70 credit versus EUR 60 allocation and a void versus first allocation each produce exactly one winner, with winner-specific invoice and receipt balances. Overlapping EUR 60/EUR 60 splits in opposite order contend first on the lowest record, leave higher parents unlocked until it is acquired, and finish with one complete split. Two independent reversal operations append exactly one reversal and release funds once. No test mocks the D5 ledger or D4 allocation hook.

   Run `uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_races.py`. Expected `5 passed`.

10. **Regression and repository gates.** Collect the frozen suite, then run all acceptance suites, including D4, issuance, D3 delivery/recovery, batch and parent portal. Run repository Ruff and migration drift checks.

    Run `uv run --python 3.14 pytest --collect-only -q tests/acceptance/w2_reconciliation`, `uv run --python 3.14 pytest -q tests/acceptance`, `uv run ruff check .`, and `uv run --python 3.14 python manage.py makemigrations --check --dry-run`. Expected `50 tests collected`, all acceptance tests passing with zero skips, `All checks passed!`, and `No changes detected`.
