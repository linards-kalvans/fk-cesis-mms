# Season renewal and unsigned billing acceptance

Run this script on a disposable DEV copy with synthetic families. Allow about 20 minutes. Record the build revision, date, tester, browser and result for each section. A successful GitHub build does not verify the running DEV instance.

## Before testing

- [ ] Verify the running revision against the GitHub Actions run. Confirm migrations `billing.0044_unsigned_billing_approval` and `core.0027_unsigned_billing_audit` are applied and the current Hub stylesheet is served.
- [ ] Use the [local billing profile](../local-billing.md#season-renewal) with a valid synthetic series, isolated database and private storage. Enable local issuance only in this sandbox. Keep automatic delivery disabled, use a private mail sink and disconnect live providers. Stop if real member data or real delivery is present.
- [ ] Use active staff with `members.view_member`, `billing.add_billingrecord` and `billing.change_billingrecord`. Use a second account with those rights plus `billing.approve_unsigned`. Give the test issuer `billing.issue_native_invoice`. Keep one staff account without these rights for denial checks.
- [ ] Record opening counts of billing records, issued documents and delivery attempts. Save the original PDF of a prior paid invoice for comparison.

## Synthetic roster

Use an active 2027 plan at €500 in ten monthly installments from January, skipping July and December. Choose January 2027 as the first month. For another year, shift all dates together. The first invoice month must be no later than next month in Riga. Use valid synthetic billing identities and no individual discounts. Give each child a separate guardian except the two siblings.

| Member | Group | Starting state | Expected renewal |
| --- | --- | --- | --- |
| A | U10 | First signed sibling, current 2026 agreement, paid prior invoice | €500 |
| B | U10 | Second signed sibling, same guardian, signed later, no discount opt-out | €250 |
| C | U10 | Current prepared or sent 2027 agreement matching the plan and January start, no signature or external coverage | €500, issuance blocked |
| D | U10 | Already has a 2027 record | Skip and preserve it |
| E | U10 | Discontinued | Skip |
| F | U10 | Confirmed older schedule covering January 2027 | Skip for review |
| G | U12 | Current signed 2026 agreement | €500 only in the all-member preview |
| H | Ungrouped | Current signed 2026 agreement | €500 only in the all-member preview |

Except for F, end earlier schedules before January 2027. Give G and H no other active family members. Use only these eight members for the totals below.

## 1. Preview and permissions

- [ ] Open **Hub → Sezonas atjaunošana** at `/hub/dalibnieki/sezonas-atjaunosana/`. With the restricted account, check the link is hidden and the direct URL is denied.
- [ ] With renewal rights, select the plan and month, leave groups empty and press **Priekšskatīt atjaunošanu**. Expect five eligible members totaling **€2,250**. Check D, E and F have explanations. Cancel and verify no writes.
- [ ] Try July. Expect refusal and no writes. Return to January and select U10 only. Expect A, B and C totaling **€1,250**, with €250 discount for B and an unsigned warning for C. G and H must be absent.
- [ ] Change C's group in another session. Confirm the old preview. Expect refusal and zero new records. Restore C to U10 and preview again.

## 2. Confirm once

- [ ] Open the same U10 preview in two tabs. Press **Apstiprināt atjaunošanu** in one tab and then submit the other. Expect exactly three new confirmed records and no duplicate. Reload and preview U10 again. No additional member should qualify.
- [ ] Verify A's old payment, balance and PDF remain unchanged. D's existing record and F's old schedule remain intact. No new PDF, invoice number or delivery attempt should exist.
- [ ] Follow **Izrakstīt rēķinus** as the issuer. Select only C's new record and January. Preview must exclude C from issuance. Do not select all records on the invoice screen.

## 3. Approve C and issue a single invoice

- [ ] Verify the renewal-only account cannot approve C. With the approver account, find C under **Norēķini bez parakstīta līguma**. Try a blank reason. Expect no approval.
- [ ] Enter a synthetic reason such as “Attendance confirmed by test coordinator” and press **Atļaut rēķinu izrakstīšanu**. Reload. C should appear under **Rēķini atļauti, gaida parakstu**. Verify the agreement still awaits signature and no invoice was created.
- [ ] In [Audit events](../audit-log.md#finding-things), filter by **Billing approved pending signature**. Check the actor, billing record, agreement and approval reference.
- [ ] As issuer, select only C's new record and January, then **Priekšskatīt izvēli**. Expect exactly one **€50** charge. Confirm issuance once. Download the PDF and check the member, payer, month, number and amount. Repeat the preview and verify the same invoice is shown without a duplicate. Delivery attempts must stay unchanged.
- [ ] Complete the [normal signing workflow](staff-operations.md#prepare-and-sign-the-agreement) using a synthetic signed document. C should leave the outstanding-signatures list. Verify one season record and an unchanged January PDF. A later season must not inherit the approval.

## 4. Phone and result

- [ ] Repeat the renewal and approval path at 390 px on a fresh fixture. Verify names, amounts, warnings and buttons remain readable without page-wide horizontal scrolling. Check reloads and the PDF download.
- [ ] Record pass, fail or blocked for each section. For failures include the step, expected result and actual result. Exclude identifiers, tokens and document contents. Keep owner acceptance, deployment and live billing approval separate.

For automated regression checks in an isolated environment, follow [testing](../testing.md) and run the following command from the repository root.

```bash
W2_STRICT_ACCEPTANCE=1 uv run pytest -q tests/admin_hub/test_season_renewal.py tests/billing/test_unsigned.py tests/acceptance/test_season_renewal_browser.py
```

## Results on 29 December 2026

The owner reported that acceptance tests passed for DEV revision `8f705cb`. The independent QA report matched the shared HTTPS Hub and the disposable checkout to [GitHub Actions run 124](https://github.com/linards-kalvans/fk-cesis-mms/actions/runs/52575328100). All four sections passed on the disposable PostgreSQL 18 copy with both migrations applied, synthetic data and isolated email.

- The strict regression suite passed all 22 tests without skips. Two additional automated browser walkthroughs passed at 1440 × 900 and 390 × 844. Signing and audit screens used desktop width. There was no human visual review.
- The all-member preview showed five eligible members totaling €2,250. U10 showed three totaling €1,250. A changed roster invalidated confirmation. Two submissions created only three records, increasing the count from three to six. Prior payments, balances and PDF bytes stayed unchanged.
- Issuance was blocked until separate approval with a reason. The audit entry identified the actor and linked records. One €50 January invoice increased the document count from one to two. Replay and later signing preserved the PDF. Delivery attempts stayed at zero. A 2028 record did not inherit approval.

Shared DEV checks covered the revision, stylesheet, navigation and page width only. QA left the instance unchanged because the fixture was incomplete and migration state, delivery history and mail isolation could not be verified there. Confirm mail isolation before any shared DEV writes. These results grant no deployment or live billing approval.
