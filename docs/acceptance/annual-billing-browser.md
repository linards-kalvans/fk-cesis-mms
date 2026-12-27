# Annual billing and discount acceptance

The automated runner is [scripts/accept_annual_billing.sh](../../scripts/accept_annual_billing.sh). From a trusted checkout with Docker, uv, the project dependencies and [Chromium](../testing.md#browser-coverage) installed, run the following commands.

```bash
uv sync
./scripts/accept_annual_billing.sh
```

It creates and removes its own PostgreSQL 18 container. A nonzero exit means failure or incomplete coverage. The following separate walkthrough checks a deployed DEV build.

## Prepare the walkthrough

Use an authorised isolated DEV instance with synthetic data, local billing, staff issuance enabled and all outbound delivery disabled. Stop before writing if the target or controls are uncertain. Never send email, initiate payment or use real identities. Record the Hub footer revision and compare it with `bbbacbaa73472675fe95efd5da281875e04f6518` or the intended later build. Verify billing migrations 0042 and 0043 and core 0026 are applied.

Use three separate synthetic families on a €500 plan with ten billable months from January through November, skipping July and December. Choose a January already eligible for issuance, through next month at most. Use no sibling tiers or manual adjustments. Record the initial invoice count and outstanding total for these families. Use fresh records for each full run.

| Family | Registration choice | Expected outcome |
| --- | --- | --- |
| A | Vienā maksājumā | One €500 invoice |
| B | Vienā maksājumā | One €400 invoice after a 20% discount |
| C | Pa daļām | One €50 January installment |

## Staff and guardian steps

1. **Registration and signing.** Submit each registration, approve it and complete the synthetic agreement workflow. Check each resulting draft shows the chosen payment mode and €500 season amount. Confirm the billing records. Expect no invoice until staff confirm issuance.
2. **Desktop, 1440 pixels.** Open `/hub/rekini/partija/prieksskatijums/`. Select January and A, B and C. Check the three eligible rows total €1,050. Both annual rows must list all ten months. Leave the preview open without confirming.
3. **Phone, 390 pixels.** In another session with discount permissions open **Hub → Atlaides**. Select B only. Set both months to January and enter 25% with a synthetic reason. Preview €500 → €375, then confirm. Under **Atlaižu vēsture → Mainīt vai atsaukt**, change to 20%. Expect €400 calculated from the original €500. Preview and confirm revocation. Verify €500 is restored and both earlier approvals remain visible after reload.
4. **Stale approval.** Apply 20% again to B. On desktop confirm the original batch once. B must be refused as changed. A and C may already be issued because each row commits separately. Refresh the preview, inspect the existing numbers and confirm only the remaining eligible rows. Never issue B at €500.
5. **Evidence.** Expect exactly three new invoice numbers and €950 added to outstanding balances. Download the PDFs. Verify the table amounts, the annual months including August and excluding July and December, and the absence of personal codes. Annual due dates must be the first calendar 10th strictly after issue. Reload and repeat the January preview. No new invoices should be eligible. Check any later eligible month for A and B. Neither should have another charge. B’s issued discount must no longer be editable.
6. **Access.** As B’s verified guardian, verify the €400 balance and download the same PDF. Compare its bytes with the staff download. Open B’s direct PDF link as A’s guardian and signed out. Neither request may return PDF bytes. Verify restricted staff cannot open the discount action. Check the invoice count and balances again. Expect no delivery attempts.

Record pass, fail or blocked for each step, the tested revision, widths, aggregate counts and totals. Keep credentials, private links, PDFs and personal data out of reports. Stop on discrepancies and preserve evidence. For an interrupted run, inspect existing history before resuming.
