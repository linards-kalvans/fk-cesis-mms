# Browser acceptance for January invoicing and annual rollover

Use this script on a disposable DEV copy of the [January candidate](../w2-readiness.md#january-application-candidate). A pass records synthetic acceptance only. Deployment, real invoices, mail and bank operations need separate approval.

## Before opening the browser

1. Record the served revision, local changes, Riga date and browser version. Confirm isolated PostgreSQL, private storage, synthetic identities, local PDF generation and a disconnected mail capture service. Stop if any provider or queue can reach real recipients or shared data.
2. Use the [local billing profile](../local-billing.md#annual-invoice-numbering) with synthetic data, authorised issuance, `NATIVE_INVOICE_SERIES=FKC-2027` and `NATIVE_INVOICE_ANNUAL_ROLLOVER=true`. Keep scheduled delivery off. Never lift a shared financial hold for this exercise.
3. Prepare a billing operator, restricted staff account and two unrelated guardians in separate browser sessions. Prepare independent eligible records for monthly (€50), upfront (ten months, €500), fully discounted, missing child ID and stale preview cases. Use distinct child and guardian IDs. Keep an existing signed agreement and issued PDF for comparison.
4. Use 5 January 2027 on a controlled fixture clock for the opening examples. Record the next number before starting. If the date cannot be controlled, use the automated checks below for date-specific cases. Never change the host clock or reset counters.
5. Start at `/hub/` at 1440 × 900. Repeat the main journey at 390 × 844 with fresh records. Check navigation, visible actions, form errors and downloads at both widths. Mark unavailable scenarios **Unverified**.

## Walkthrough

### A. Agreement terms

1. In parent registration open the agreement preview for each payment choice. Prepare new paper and electronic local agreements through the staff workflow. Open the actual PDFs.
2. Check clause 4.5 covers the chosen payment arrangement and discounts. Clause 4.6 must say “līdz kārtējā mēneša 10. datumam par tekošo mēnesi”. Check names, wrapping and signature areas. Confirm the new version is `v2-2027-01`.
3. Reopen the existing signed document and compare its bytes with the original. A pending preparation created on the earlier version must retain that version when completed in isolation.

### B. Issue and retrieve originals

1. Open **Rēķini**, select the monthly record and choose **Priekšskatīt rēķinu**. Check January coverage, €50 and the 10 January due date. The full child ID must be absent from the preview page.
2. Choose **Apstiprināt un izrakstīt rēķinu**. Open the downloaded PDF. On a fresh series expect `FKC-2027-0001`. Verify one readable page, the service “Futbola treniņu un spēļu nodrošināšana”, child name and coverage in the line and notes. Check the instruction with the actual number.

   > Maksājuma mērķī norādi rēķina numuru: FKC-2027-0001

3. Find the child's full ID exactly twice, in the personal-code field and optional payment description. The guardian ID must be absent. Reload and use **Lejupielādēt PDF**. Compare bytes with the first file. Resubmitting the old confirmation must produce no second invoice.
4. Issue the upfront record next. Expect €500, season coverage and the next number in the same series. Verify the same privacy and layout checks. Confirm the fully discounted case shows zero outstanding.
5. In **Rēķinu piegāde** verify the number, original and recipient. Issuing alone must leave mail capture empty. Only with verified isolated capture and delivery permission, send one eligible invoice and inspect the captured attachment, subject, body and reloaded history. Neither ID belongs in the subject or body.
6. Download the same original as its linked guardian. Try the direct download URL as the unrelated guardian and restricted staff. Both must be denied without PDF bytes. Verify restricted staff cannot submit issuance directly.

### C. Missing and changed data

1. Preview a batch with a missing-ID row and a valid row. Verify the missing row is blocked. Confirm the eligible selection and reload. Only the valid record may have an invoice or consume a number.
2. Preview another eligible record. In a second authorised session correct its child ID. Submit the old preview. Expect refusal with no new document, delivery or counter increment. Refresh the preview and issue once. Only the corrected ID should appear in the PDF.

### D. Cross the Riga year boundary

Use a separate fixture with an outstanding November 2027 charge, another November preview and a stored 2027 invoice. Use the automated companion when the browser environment lacks a controlled clock.

1. In December 2027 verify ordinary December billing is excluded. Issue one November charge and save the original. Leave the other preview open across midnight on 1 January 2028.
2. Submit the old preview. Expect refusal without consuming a number. Preview again and issue. The first 2028 number is `FKC-2028-0001` with November 2027 coverage. Keep the configured opening series unchanged.
3. Reload staff and guardian history. Both full numbers must resolve to their own originals. Check the older PDF against its saved bytes. Verify the older unsent invoice stays available for manual review and outside scheduled first delivery.
4. On a separate eligible prior-year invoice use **Korekcija**. Confirm once and reload. Verify linked history, preserved original and no reuse of the voided number.

### E. Payment review and register

1. In **Izraksts** preview a synthetic FiDAViSta statement with distinct transactions. Use one exact full number and one full number followed by a space and matching child or season details. Include a truncated number, a second conflicting invoice number and conflicting payer evidence on separate rows.
2. Confirm the synthetic import once. In **Saskaņošana** inspect suggestions. Only unambiguous rows should suggest the intended invoice. Check both years with the same numeric suffix. No suggestion may allocate money automatically.
3. Use **Izskatīt**, **Priekšskatīt lēmumu** and **Apstiprināt lēmumu** for one valid allocation. Leave payer memory unchecked. Reload and verify one allocation, the expected balance and no remembered payer. Reimport the same statement and confirm no duplicate receipt. A changed payer account for the same transaction must be flagged for review.
4. Filter the register across both years. Compare opening balance plus charges less payments and credits with the closing balance. Choose **Lejupielādēt CSV**, open the file and reconcile the amounts. Follow evidence IDs back to the full invoice numbers in the application.

## Automated companion

From the repository root use the [isolated test setup](../testing.md) with PostgreSQL, Playwright and Chromium. Set `W2_CHROME_HEADLESS_SHELL` to an executable path if required. The explicit DEC-6 file falls outside default discovery.

```sh
W2_STRICT_ACCEPTANCE=1 uv run pytest -q -rs \
  tests/acceptance/test_invoice_year_browser.py \
  tests/acceptance/test_local_corrections_browser.py \
  tests/acceptance/dec6_browser.py \
  tests/billing/test_annual_rollover.py \
  tests/billing/test_rollover_issuance.py
```

Record skips separately. The browser test reloads a December original in January. The service tests cover stale confirmation and issuance after midnight.

## Owner sign-off on 29 December 2026

The owner accepted the January application tasks for [DEV build 7edb8fb](https://github.com/linards-kalvans/fk-cesis-mms/commit/7edb8fb2d49cfd592a6694501da21a56328c3c78) after receiving the independent QA report. This closes the implementation work for agreement terms, invoice PDFs and identity checks, annual numbering and payment reference matching. The [first live cycle gates](../w2-readiness.md#first-live-cycle-gates) remain open.

### Manual results on HTTPS DEV

| Check | Desktop 1440 × 900 | Phone 390 × 844 | Observation |
| --- | --- | --- | --- |
| A · New agreements | Pass | Pass | Paper with installments and electronic with upfront payment. Both three-page PDFs matched clauses 4.5 and 4.6. Staff and guardian downloads matched the originals after simulated signing. |
| A · Historical originals and pending jobs | Unverified | Unverified | The cleared instance had no historical fixtures. |
| B · Issuance, delivery and access | Unverified | Unverified | Both plans persisted. No native issue action, invoice, invoice email or restricted staff session was available. |
| C · Invalid and stale previews | Unverified | Unverified | Native preview was unavailable. |
| D · Rollover and corrections | Unverified | Unverified | No prior-year invoice or controlled DEV clock. |
| E · Payments and register | Unverified | Unverified | December exports showed zero balances and no movements. No statement or allocation was submitted. |

On 29 December the Riga year preceded the configured opening year. DEV showed suspended Invoice Ninja actions on local billing pages, which could mislead staff. No external billing action occurred. On or after 1 January 2027, check the effective series, next unused number, permissions and recipients before resuming on the two existing synthetic schedules. An empty invoice list cannot establish the opening counter.

### Independent automated evidence

QA reported **218 distinct passes** on isolated PostgreSQL 18.7 with synthetic fixtures. All 33 strict companion cases passed without skips, including Chrome 145 browser checks. Of 185 supplemental cases, 184 passed initially. All 22 PDF cases passed on rerun with installed DejaVu fonts mounted read-only at the expected path. The original host font path mismatch remains reproducible. Reruns count once.

Coverage included historical agreement versions, missing and changed IDs, access restrictions, midnight confirmation refusal, concurrent numbering, corrections, prior-year delivery holds and conflicting payment references. Separate fixtures did not demonstrate consecutive monthly and upfront issuance on one fresh counter or reconcile a single two-year CSV against the walkthrough statement.

## Evidence template for subsequent runs

Record the build, date, tester, browser and fixture set. Replace each dash with Pass, Fail or Unverified. Keep evidence private. Use synthetic record aliases and omit IDs, bank details, credentials and document contents.

| Check | Desktop | Phone | Evidence or blocker |
| --- | --- | --- | --- |
| A · Agreements | — | — | — |
| B · Issuance, delivery and access | — | — | — |
| C · Invalid and stale previews | — | — | — |
| D · Rollover and corrections | — | — | — |
| E · Payments and register | — | — | — |

Record automated results separately from manual observations. Record owner and accountant decisions only after explicit feedback.
