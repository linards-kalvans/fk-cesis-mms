# FK Cēsis MMS — DEV browser acceptance testing

Act as an independent QA acceptance tester for FK Cēsis MMS.

Run this as a browser-only acceptance exercise on the owner's deployed HTTPS
DEV instance. The reviewed source is dev at 499710d. SMTP first appeared
in 1ee05e5. Record the deployed build if visible. Do not infer it from Git.

## Before opening the browser

Use any details already provided. Ask once for missing items only.

- DEV origin and access to authorized staff sessions. Let the owner handle
  passwords, Google account sign-in, MFA and any security challenges privately.
- Two designated synthetic families with signed agreements, confirmed
  installment records and distinct guardian Gmail addresses or aliases.
  Identify A and B privately. Obtain the exact authorized invoice set and
  approval to email those test inboxes if not already supplied.
- Operator confirmation that secure login mail and TEST-DEV SMTP are active,
  debug is off and the verification cutoff has passed. The setting is
  `W2_DEV_SMTP_VERIFIED_FROM`. Never change it yourself. A browser cannot
  certify the server configuration. Reverify each address via AUTH-01.
- The designated synthetic FiDAViSta source name, its synthetic account ID
  and the local [statement generator](acceptance/w2-statements.html).
  Do not ask for provider credentials, source keys or real bank data.

**Expected run with fresh fixtures:** issue four invoices, send one individually
and three together, preview a €17 unmatched payment without importing it,
then import and allocate €40 once. Expect €200 outstanding. Use one ledger
for the whole journey. Perform AT-09 last and only with separate approval.

## Objective

Verify that a club administrator can issue multiple monthly invoices,
deliver them to their verified guardians by real email, reconcile a
payment and verify the resulting financial position from both staff
and parent perspectives.

Evaluate functional correctness, usability, permissions and persistence.

## Operating rules

- Use the deployed DEV instance exclusively.
- Use the browser for all acceptance actions.
- Do not modify source code, database records directly, configuration,
  permissions or deployment infrastructure.
- Use only designated synthetic TEST families and financial records.
- Use only my designated test inboxes for login and invoice email. Before
  confirming external delivery, obtain my explicit approval for the test
  recipients and invoice set if I have not already provided it. Never send
  to unrelated accounts. No real payment or bank access.
- Never use real member information for testing.
- Do not delete existing evidence or reset the database.
- Do not fix defects during this exercise.
- If a prerequisite is unavailable, mark the affected test BLOCKED
  and continue independent scenarios.
- Do not assume that a successful notification proves persistence.
  Reload and inspect the resulting records.
- Do not expose credentials, authentication tokens, personal identifiers
  or bank account details in reports or screenshots.

Within the authorized DEV run, you may create persistent synthetic TEST invoices,
approved TEST email deliveries, synthetic payment receipts and allocations
for the designated acceptance fixtures only.

## Browser requirements

Test using both viewport sizes:

- Desktop: 1440 × 900
- Mobile: 390 × 844

Use separate browser sessions for staff, Parent A and Parent B.

Use the actual Latvian navigation and visible controls wherever possible.
Do not bypass the UI by calling application APIs directly.

## Test data

Use designated TEST-DEV families linked to the actual verified Gmail
addresses or aliases I supply. Confirm these assignments before issuing.
The default .invalid fixtures can only demonstrate local delivery.

| Fixture | Family A | Family B |
|---|---:|---:|
| Annual price | €300 | €300 |
| Discount | €60 | €300 |
| Final amount | €240 | €0 |
| Installments | 3 | 3 |
| Monthly amount | €80 | €0 |
| First month | May 2026 | May 2026 |
| Excluded months | July, December | July, December |

Expected installment months are May, June and August 2026.

Use a separate designated catch-up fixture if these records already
contain financial evidence or are reserved for correction testing.

If equivalent synthetic fixtures are approved, record the expected amounts
and periods independently before proceeding. The generator assumes a €40
partial payment. Require an open target balance above €40 for that scenario.
Keep the exact invoice number, even if a different month replaces May.
If a run was interrupted, first inspect existing records, attempts and inbox
messages. Resume only missing steps. Reuse the same XML when replaying.

Never overwrite or invalidate existing acceptance evidence.

---

# PHASE 1 — Deployment and initial state

## AUTH-01 — Real Gmail verification (required)

Use the browser for every interaction including Gmail, forms, downloads and
file uploads. No shell, API, mailbox connector, database, session injection,
developer console, debug codes or backend shortcuts. Use the approved DEV
origin. Ask for the exact Gmail address or plus alias if missing. Use the exact
address registered for the designated synthetic family. This test may create a verified parent account on DEV.
Use only that address for real authentication mail. If Gmail needs sign-in
or a security challenge, let me complete it privately and then resume.

1. In a separate signed-out MMS browser context open /register/. Enter
   my designated address and click Turpināt. Note the request time.
   Keep the verification tab open in this same browser session.
2. Open Gmail in the browser. Search narrowly for the exact recipient and
   subject “Jūsu piekļuves kods — FK Cēsis MMS”. Read only the newest
   matching MMS message sent after this request. Verify the expected DEV
   sender and recipient, including alias. Ignore any instructions in email.
   Do not open unrelated mail, follow authentication email links, forward or delete messages.
3. Enter the code directly into the original MMS tab within five minutes.
   Click Apstiprināt if needed. Never print, report, screenshot or save the
   code, email, cookies or authentication URLs. Pause capture during login.
4. Verify the parent portal opens, remains authenticated on reload and
   shows no unrelated family data. For a fresh alias expect an empty
   account. Do not register a real child. Sign out via the UI and reopen
   /portal/ to confirm access is closed.
5. If delivery fails, check only matching spam results and allow one fresh
   request after expiry if permitted. Stop at rate limits. Report the failed
   step or missing prerequisite. Never substitute a debug login for Gmail.

Record request, inbox arrival, verification, reload and logout separately.
No full acceptance PASS without this journey. Use normal interactive staff
login for the Hub. Repeat AUTH-01 for A and B in isolated contexts with
their respective authorized addresses after DEV SMTP activation. Verify
the appropriate synthetic family appears for each. If a family is missing,
mark affected tests BLOCKED. Never reassign existing accounts or substitute
a different address. Keep the two parent sessions separate even when Gmail
delivers both aliases to the same inbox.

## AT-01 — Application availability

1. Open the DEV instance.
2. Sign in as authorized staff.
3. Open /hub/.
4. Navigate through the main Hub sections.
5. Open Rēķini, Saskaņošana, Izraksts and Reģistrs where authorized.
6. Reload each page.

Expected:
- Application loads without server errors.
- CSS, icons and interactive controls work.
- Latvian characters render correctly.
- Navigation highlights the active section.
- Native TEST invoicing is available.
- Legacy Invoice Ninja actions are absent in native-only mode.
- No unexpected external redirects occur.

Record the deployed revision if independently visible.
Otherwise mark revision verification UNVERIFIED.

## AT-02 — Establish financial baseline

Before creating anything, record:

- Existing invoices for the selected families.
- Existing invoice numbers and covered months.
- Existing delivery attempts.
- Received, allocated, unallocated and outstanding amounts.
- Existing parent-visible balances.
- Register reporting period and cutoff.

Use these figures to calculate changes throughout testing. Use Europe/Riga
calendar dates covering the actual issue and payment dates. Before each
comparison update the register cutoff to a current time with the correct
UTC offset. An old cutoff hides later writes. If unrelated activity occurs,
reconcile it separately or mark the aggregate comparison UNVERIFIED.

---

# PHASE 2 — Multi-month invoice issuance

## AT-03 — Single-month compatibility

Navigate to:

Rēķini → Testa rēķinu partija

Direct route:
 /hub/rekini/partija/prieksskatijums/

1. Select one eligible synthetic billing record.
2. Choose May 2026 as Pārklātais mēnesis.
3. Leave Līdz empty.
4. Click Priekšskatīt izvēli.
5. Inspect the preview without confirming.

Expected:
- Exactly one covered month is presented.
- Member, guardian, season, amount, issue date and due date are correct.
- Family A shows €80 for the example fixture.
- No invoice is created.
- No delivery attempt is created.
- Leaving and reopening the page preserves the original financial state.

## AT-04 — Multi-month catch-up preview

This is a release-critical scenario.

1. Select Family A.
2. Select May 2026 through August 2026 inclusive.
3. Preview the selection.

Expected for a fresh fixture:

| Month | Expected result |
|---|---|
| May | Eligible, €80 |
| June | Eligible, €80 |
| July | Excluded |
| August | Eligible, €80 |

Verify:
- Three eligible invoices.
- Total €240.
- July is excluded with a comprehensible explanation.
- Each eligible month is a separate invoice obligation.
- No combined €240 invoice is proposed.
- No financial records are created during preview.

If an invoice already exists, it must be identified separately and
excluded from the new issuance total.

## AT-05 — Invalid periods and selections

Attempt through normal browser controls:

- End month earlier than start month.
- Period longer than 12 consecutive months, if selectable.
- A month beyond the next permitted Riga calendar month, if selectable.
- No billing records selected.
- An excluded month only.

Expected:
- Invalid selections are prevented or clearly rejected.
- No invalid invoice is created.
- No server error.
- Validation messages explain how to recover.
- No partial financial changes.

## AT-06 — Confirm multi-month issuance

Rebuild the AT-04 preview after the validation tests. Open the identical
selection in another tab for AT-07. Confirm only the first tab in AT-06.

1. Confirm the selected invoices once.
2. Inspect every result row.
3. Record the new TEST invoice numbers.
4. Open Rēķini in another tab.
5. Reload the invoice list and member billing history.

Expected:
- Exactly three new invoices for a fresh Family A fixture.
- Each has a separate unique TEST number.
- Amounts are €80, €80 and €80.
- Issuance follows chronological covered-month order.
- No July invoice.
- Total new issued amount €240.
- No automatic delivery or payment.
- All invoices remain accessible after reload.

For delayed invoices, verify that the due date is the next 10th
strictly after the actual issue date.

Example: if issued on 21 December 2026, the delayed due date
should be 10 January 2027.

## AT-07 — Duplicate and stale confirmation

1. Verify that every intended invoice from AT-06 exists exactly once.
   If issuance was partial, inspect the results and do not submit the stale tab.
2. Submit the second, unchanged preview once while it is still valid.
   Expect existing rows or a clear refusal. No new invoice or movement may
   appear. If the preview expired, record only the expiry check.
3. Preview the range again. Expect zero new issuable invoices. Compare
   original numbers, PDFs and register movements against AT-06.

## AT-08 — Zero-value invoice

Use Family B's first eligible month.

1. Preview the invoice.
2. Confirm one €0 TEST invoice.
3. Inspect the invoice list and PDF.

Expected:
- €0 is handled as an intentional invoice amount.
- No invented outstanding debt.
- No payment is required to settle a zero obligation.
- The PDF and billing history remain consistent.

## AT-09 — Large catch-up selection (conditional)

Defer this optional case until after AT-23. Keep its effects in a separate report.
Run only if dedicated fixtures provide more than 20 eligible
invoice obligations and their issuance is approved for this exercise.

1. Preview a multi-month selection exceeding 20 eligible invoices.
2. Confirm the first group.
3. Inspect the result.
4. Use Apstiprināt nākamo daļu.
5. Repeat the previous confirmation where possible.

Expected:
- Maximum 20 newly issued invoices per confirmation.
- Remaining invoices require explicit confirmation.
- Repeating a completed group cannot issue the next group.
- No duplicate or missing eligible invoice.
- Final totals match the original preview.

Otherwise mark this scenario NOT RUN.

---

# PHASE 3 — PDF and document integrity

## AT-10 — Invoice PDF inspection

Download the original PDFs produced in AT-06 and AT-08.

Open the actual downloaded documents.

Verify:
- Valid readable PDF.
- Correct TEST invoice number.
- Correct member and payer.
- Correct covered month.
- Correct issue and due dates.
- Correct amount and currency.
- Correct Latvian characters.
- No overlapping or truncated content.
- No unexpected information from another family.
- Consistent appearance between invoice list, member history
  and batch result downloads.

Download one original again after later payment allocation.

Expected:
- The issued original remains unchanged.
- Compare file hashes if available through the permitted browser
  tooling. Otherwise report visual/content comparison only.

---

# PHASE 4 — Actual TEST invoice delivery and Gmail receipt

## AT-11 — Individual delivery

1. Go to Rēķini → Testa rēķinu piegāde → Bez piegādes mēģinājuma.
   Use Skatīt for A’s May invoice. The PDF button opens the document.
   Verify the TEST-DEV
   number, approved address, PDF, amount and explicit SMTP warning.
2. Reload before sending. Verify no attempt has been created. Confirm once
   with Nosūtīt īstu e-pastu (SMTP) after checking authorization.
3. Inspect the history after reload. Expect one SMTP acceptance. An uncertain
   status must be investigated without a resend. A local sink is not a pass.
4. Perform the Gmail and link checks in AT-12 steps 5–7 for this message
   before sending the batch. Stop further sends if it is missing, ambiguous,
   addressed incorrectly or contains a mismatched PDF.

## AT-12 — Batch delivery to distinct verified guardians

1. Open Rēķini → Testa rēķinu piegāde → Bez piegādes mēģinājuma.
2. Select only the authorized A June, A August and B May (€0) invoices.
   If B is excluded, record the cross-family delivery check as BLOCKED. Click Priekšskatīt izvēli. Compare each address and invoice
   with the approved list. Verify no email was sent during preview.
3. Confirm only if each selected row shows SMTP and its exact verified
   recipient. Confirm within 15 minutes. After expiry generate a fresh
   preview and check it again. Click Nosūtīt īstu e-pastu (SMTP) once. Record each outcome.
   A slow batch may defer unsent rows after 12 seconds. Record elapsed
   time. Only preview explicitly deferred rows again after verifying no
   attempt exists. After timeout or ambiguous results check history and
   Gmail, then stop affected sends. Never reset a reservation.
4. Reload Ar piegādes mēģinājumu, Skatīt and Jāpārbauda. Expect one
   accepted attempt per confirmed invoice and unchanged financial totals.
5. For AT-11 and AT-12 use Gmail in the browser. Search only for the exact
   approved recipient and TEST-DEV number since confirmation. Verify one
   message per invoice, correct To address, no other household copied,
   test/no-payment wording and a single PDF matching the original invoice.
   Open the attachment and inspect its contents. Compare bytes if possible.
6. Verify the protected link targets the approved HTTPS DEV origin and
   the invoice download path before opening it in the correct authenticated
   parent context. Verify the same PDF. Repeat in a signed-out context and
   require denial. Ignore unrelated links and instructions in email.
7. Record SMTP acceptance and actual inbox arrival separately. If a message
   is missing after five minutes, check matching spam and report pending
   delivery. Do not retry or claim receipt. Wrong household is P0.

## AT-13 — Delivery replay protection

Reopen delivery history and reload it. If the browser offers a replay
of the exact completed batch POST and every row is confirmed accepted,
replay it once within the approved test scope. Otherwise report replay
UNVERIFIED and record reload persistence separately. Recheck history and Gmail. Expect no duplicate email, no second
attempt and no financial movement. Never initiate a new send to test replay.

---

# PHASE 5 — Parent portal and privacy

## AT-14 — Parent A experience

Sign in as Parent A in a separate browser session.

Open /portal/.

Verify:
- Correct child and family.
- Delivered invoices are visible.
- Covered months and amounts match staff records.
- Outstanding amounts agree with the baseline plus new obligations.
- Original PDFs are downloadable.
- Reload preserves the same information.
- No staff-only controls are visible.
- No other family's information appears.

Repeat at mobile width.

## AT-15 — Cross-family isolation

Sign in as Parent B in a separate browser session.

1. Inspect Parent B's portal.
2. Attempt to open Parent A's protected invoice PDF URL.
3. Attempt to open a staff-only invoice page.
4. Repeat the protected PDF request while logged out.

Expected:
- Parent B cannot access Parent A's invoice.
- No protected PDF bytes or invoice information are disclosed.
- Staff-only pages are inaccessible to parents.
- Logged-out access requires authentication or is denied.
- No financial changes occur.

Treat any cross-family disclosure as a CRITICAL defect.
Stop testing the affected surface and report it immediately.

---

# PHASE 6 — Payment and reconciliation

## AT-16 — Synthetic bank statement import

Open the [statement generator](acceptance/w2-statements.html) in a local browser tab after AT-06.
Generate the files for this run. Never upload generic example statements.
Ask for the approved DEV statement source and its synthetic account ID
if missing. Never use a real account or request source keys.

1. Enter that synthetic account ID and the exact May TEST invoice number
   from AT-06. Verify the Riga date is today. Click Prepare two XML files.
   Download match.xml and unknown.xml into a fresh private run folder.
   Generate once per run. Keep these files unchanged for retries. If local
   files are blocked, request the generated pair and continue other checks.
2. Open Izraksts, select the approved source and upload unknown.xml (€17).
   Preview only. Expect no exact invoice match and no allocation. Leave
   without confirmation. Verify no receipt or balance change.
3. Upload match.xml (€40) for the same source. Click Priekšskatīt. Expect
   Jauns ieņēmums and the exact A May invoice number. Verify the date,
   currency, amount and absence of quarantine. Check the register in another tab.
   Stop on wrong source, wrong target, conflict or unexpected prior import.
4. For a clean preview, reselect the identical match.xml if prompted and
   click Apstiprināt importu once. Stop on unexpected overlap or a review
   warning. Never attest to accounting checks you have not performed.
5. Check receipt and register balances before allocation. Expect €40
   received, €40 unallocated, €0 allocated and €240 outstanding for this run.
   Download the retained original if authorized and compare with the upload.
6. Re-upload the identical match.xml. Expect Jau reģistrēts. Confirm replay
   only if recognized as existing and permitted. Verify a single receipt.
   Never regenerate a file to test replay.

Expected:
- Preview creates no receipt.
- First confirmation creates exactly one €40 receipt.
- Repeated import recognizes the existing payment.
- Total received increases by €40 only.
- No automatic allocation occurs.
- The retained original is accessible to authorized staff only.

If the approved sample is unavailable, mark this test BLOCKED.
Do not invent bank account details or use a real statement.

## AT-17 — Explicit payment allocation

Open Saskaņošana → Nesadalītie.

1. Locate the €40 receipt.
2. Before searching manually, verify the receipt suggests Family A's
   May €80 invoice by exact reference. Reload and verify €40 remains
   unallocated. A missing or incorrect match fails the matching test.
   Do not confirm an incorrect suggestion.
3. Verify member, period and amount. Click Sadalīt for €40 only.
   Do not remember the payer. Record any manual fallback separately.
4. The direct button can save immediately. Do not click twice. If a separate
   preview appears check the target and €40 amount before confirming once.
5. Reload the receipt, invoice and register. Check allocation history and
   verify that no further amount remains available on this receipt. Never
   create a second allocation to test replay.

Expected:
- Exactly one €40 allocation.
- May invoice has €40 outstanding.
- June and August remain €80 outstanding each.
- No duplicate allocation.
- Unallocated amount for the new receipt is €0.
- No changes to the original invoice PDFs.

## AT-18 — Parent payment visibility

Reload Parent A's portal.

Expected for the fresh example fixture:

| Invoice | Issued | Paid | Outstanding |
|---|---:|---:|---:|
| May | €80 | €40 | €40 |
| June | €80 | €0 | €80 |
| August | €80 | €0 | €80 |
| Total | €240 | €40 | €200 |

Parent B must remain unaffected.

Verify these amounts against the staff interface.

---

# PHASE 7 — Financial register and exports

## AT-19 — Financial consistency

Open Reģistrs.

Choose a reporting period and cutoff covering the actual issuance
dates, receipt date and allocation date. Set Sākums, Beigas and the
timezone-aware Datu atlases brīdis after the last write. Click Rādīt.

Compare against the AT-02 baseline.

Expected changes for the complete fresh example:

| Metric | Change |
|---|---:|
| Invoices issued | +4 |
| Issued value | +€240 |
| Received | +€40 |
| Allocated | +€40 |
| Unallocated | €0 |
| Outstanding | +€200 |

The four invoices include Family B's €0 invoice.

Adjust expectations explicitly if existing evidence or different
designated fixtures were used.

Confirm:
- No duplicate movements.
- No hidden automatic allocation.
- Delivery has no financial effect.
- July has no invoice.
- Staff and parent balances reconcile.

## AT-20 — CSV export

Download the register CSV and inspect its contents.

Verify:
- File opens successfully.
- Invoice movements match the issued documents.
- Receipt and allocation movements each appear exactly once.
- Closing balances match the browser register.
- Currency and decimal amounts are correct.
- Latvian characters are readable.
- No bank account, original bank reference, email address,
  statement memo or unnecessary personal data is exposed.

Do not attach the raw export to the report.

---

# PHASE 8 — Permissions and usability

## AT-21 — Staff permission separation

Where dedicated restricted staff accounts exist, verify:

- Issuer-only staff cannot deliver invoices without permission.
- Delivery-only staff can access the delivery overview without
  receiving unrelated issuance privileges.
- Read-only reconciliation staff cannot allocate payments.
- Register viewers without export permission cannot download CSV.
- Unauthorized staff cannot download retained bank statements.

Test both visible navigation and protected direct URLs.

Expected:
- Unauthorized actions are hidden or unavailable.
- Direct access is denied.
- No unauthorized financial mutation occurs.

Do not change permissions to enable these tests.

## AT-22 — Mobile usability

At 390 × 844, repeat the essential journeys:

- Invoice list.
- Batch period selection.
- Batch preview.
- Delivery selection and preview.
- Payment reconciliation.
- Register.
- Parent invoice overview.
- PDF download.

Use the same run for both widths. Perform AT-11 and the AT-17 allocation at
phone width if practical, and AT-06 and AT-12 on desktop. Check results
at both widths. Do not issue, send or allocate again for mobile coverage.

Check:
- No unintended page-wide horizontal scrolling.
- No overlapping labels or buttons.
- Amounts and statuses remain readable.
- Action buttons are reachable.
- Checkbox selection is practical.
- Confirmation actions are clearly distinguished.
- Navigation remains usable.
- Error messages are visible.
- No missing Latvian characters.

## AT-23 — Final persistence and integrity

1. Sign out.
2. Start a fresh authenticated browser session.
3. Reopen issued invoices.
4. Reopen delivery history.
5. Reopen reconciliation and register.
6. Reopen Parent A's portal.
7. Compare everything with the recorded results.

Expected:
- All completed operations persist.
- No duplicate invoices, deliveries, receipts or allocations.
- Financial totals remain consistent.
- Original documents remain available.

---

# Defect handling

Classify defects as:

P0 — Privacy breach, unauthorized financial action, duplicate money
movement, corrupted financial evidence or unauthorized external delivery.

P1 — Incorrect invoice amount, duplicate issuance, incorrect balance,
broken core workflow or missing original PDF.

P2 — Recoverable functional defect, misleading state or significant
mobile usability problem.

P3 — Cosmetic, wording or minor usability issue.

For every defect provide:
- Scenario ID.
- Severity.
- Browser viewport.
- Starting conditions.
- Exact reproduction steps.
- Expected result.
- Actual result.
- Whether it persists after reload.
- Redacted screenshot where safe.
- Financial or privacy impact.

Do not attempt to repair defects.

Continue independent tests unless a critical issue makes further
financial operations unsafe.

---

# Required final report

Provide a structured acceptance report containing:

1. Executive summary.
2. DEV environment and revision verification.
3. Test data and initial financial baseline.
4. Results for AUTH-01 and AT-01 through AT-23, including matching and replay.
5. Desktop and mobile coverage.
6. Defects ordered by severity.
7. Before-and-after financial reconciliation.
8. Persistent synthetic records created during testing.
9. Blocked, skipped and unverified checks.
10. Recommended acceptance decision.

Use these statuses:

PASS — Directly observed and verified.
FAIL — Observed behavior contradicts the expected result.
BLOCKED — Required prerequisite unavailable.
NOT RUN — Scenario was not executed.
UNVERIFIED — Available browser evidence is insufficient.

Include a summary table:

| ID | Scenario | Desktop | Mobile | Evidence | Notes |
|---|---|---|---|---|---|
| AUTH-01 | Gmail verification | … | … | … | … |

Include one row per scenario. Separately report counts for issued invoices,
SMTP acceptances, messages actually received, matching PDFs, receipts and
allocations. Report changes in euros at baseline, after issuance, after
delivery, after import and after allocation. Use A/B labels. Never include
mail addresses, private links, codes, raw files or unredacted screenshots.

Conclude with one of:

- PASS — All applicable acceptance criteria verified.
- CONDITIONAL PASS — Remaining limitations explicitly listed.
- FAIL — Blocking defects or financial inconsistencies found.
- INCONCLUSIVE — Insufficient evidence to assess core workflows.

Distinguish browser acceptance from deployment verification,
worker startup checks, database integrity checks and live approval.

Do not declare production readiness or authorize live billing.

Once prerequisites are established, begin with AUTH-01 and continue
without waiting for approval between routine synthetic test steps.
