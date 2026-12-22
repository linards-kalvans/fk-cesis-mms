# FK Cēsis MMS · Local billing browser acceptance

Act as the browser QA agent. Use only the approved isolated DEV instance and synthetic families. This run issues payable-looking invoices. Never run on production, send mail, make a payment, use a real statement, call internal APIs or alter configuration or permissions. Do not follow the older TEST-DEV delivery walkthrough.

## Before writing

1. Obtain the operator-confirmed DEV origin, revision, isolated data set, local billing mode, and authorization for the synthetic writes below. Record the full commit shown beside **Versija** in the staff Hub footer. If absent, record the revision as unverified. A Git push alone does not establish deployment. Stop before writes if isolation, local mode or authorization is uncertain, real families appear, or TEST delivery or Invoice Ninja actions are offered.
2. Use separate sessions for authorized staff, two verified guardians and restricted staff. Let the owner handle credentials and MFA. Do not put bank details, names, email addresses, private URLs, tokens, raw files or unredacted screenshots in the report. Keep downloads private. Use desktop 1440 × 900 and mobile 390 × 844.
3. Use a fresh empty ledger and two designated confirmed monthly records. Family A has three €80 installments for May, June and August 2026. July is excluded. Family B has a €0 May obligation. Check the records and periods before issuance. Do not reuse the December TEST-DEV records. If different months are approved, record them and adjust only the dates below.
4. Unpack this kit locally. The first line of START-HERE.md identifies the target invoice and value date. Keep the same files for the entire run. The transactions are fictional. The destination matches the configured club account, so keep the kit private. Check the date is not in the future in Riga.
5. In /hub/registrs/ select an explicit range from the earlier of the kit date and the first issue date through today in Riga. The default may show the previous month. Record opening balances and movement count. For a resumed run reconcile existing evidence first and continue only missing steps. Do not wipe records or generate new bank identities for a retry.

## Run in order

**LB01 · Issuance on desktop.** In /hub/rekini/partija/prieksskatijums/ preview A for May through August. Expect three rows totaling €240 eligible, no July charge and no ledger change. Leave that preview open. Issue A's May invoice individually from the family's billing page in a second tab. Save the original PDF. Confirm the earlier preview once. Expect May already issued, only June and August newly issued. If stale confirmation is refused, verify no additional writes and issue only the pending rows from a fresh preview. Issue B's €0 May invoice. Reload and verify four distinct numbers and four invoice movements. Repeating preview must offer no duplicates.

**LB02 · Original and portal.** Verify A's May number matches the kit exactly before any bank import. If different, pause the bank steps and request a replacement kit for the actual number. No reissuance. Verify issuer, recipient, covered month, dates, amount, payment reference and club payment instructions in the PDF. No TEST warning, provisional tax text or child personal code. No send step or delivery attempt. Parent A sees three invoices immediately and €240 outstanding. B sees only its own €0 invoice. Check the direct parent PDF URL while signed out and as B. Expect login or denial without PDF bytes. Verify the reciprocal denial. Use the same authorized URLs privately.

**LB03 · Bank preview and confirmation.** Use /hub/registrs/izraksts/ and Swedbank (local:bank), FiDAViSta 1.01. Follow this exact matrix. After each preview verify that no cash has moved. Never confirm the preview-only files.

| File | Expected preview | Action |
|---|---|---|
| 01-wrong-account.xml | Account rejected | Stop this upload |
| 02-unmatched.xml | One €17 credit without an exact reference match | Preview only |
| 03-match.xml | One new €40 credit suggesting A's first invoice | Confirm once |
| Same 03-match.xml bytes | Existing receipt or duplicate notice | Replay confirmation if offered, no second receipt |
| 04-overlap.xml | Existing €40 and new unrelated €17 | Preview only |
| 05-conflict.xml | Same transaction identity with €41, quarantined conflict | Preview only |

Download the retained original for 03. Open compare-files.html locally in the browser, choose 03 and its separate download, and expect **Identical bytes**. If the browser cannot access downloaded artifacts mark byte equality UNVERIFIED. Do not use an online comparison service. These overlapping fixtures test the importer, not the identity stability of independent bank exports.

**LB04 · Duplicate check and mobile allocation.** At 390 × 844 open /hub/rekini/samaksa/. Verify exactly one €40 receipt, still unallocated. Attempt a manual €40 receipt with the kit value date and reference QA-MANUAL-01, leaving the distinct-payment checkbox clear. Expect HTTP 409 with a readable Latvian warning beside the form and unchanged totals. Check the source, reference, amount and date are preserved, the checkbox is clear and Hub navigation remains available. Never override this warning in this run. If it succeeds, stop and report the discrepancy. Open the bank receipt and explicitly allocate €40 to A's first invoice once. Leave payer-memory consent off. Reload. Verify €40 remains due on May and €80 on each other invoice. Check touch targets, Latvian messages and horizontal overflow. Recheck register and both guardian sessions on mobile.

**LB05 · Persistence and accounting.** Sign out and back in. Compare the newly downloaded May PDF to the saved pre-payment PDF using the local comparator. Inspect the visible Latvian register and the actual downloaded CSV from the explicit date range. Expect UTF-8, six movements and four opening plus four closing measure rows. Verify signs, EUR, links between movements and closing totals. No names, personal codes, account identifiers, memos or full bank references. Machine-readable CSV type codes may be English. Verify portal balances agree after fresh login.

| Checkpoint | Issued | Received | Allocated | Unallocated | Outstanding | Movements |
|---|---:|---:|---:|---:|---:|---:|
| Empty ledger | 0 | 0 | 0 | 0 | 0 | 0 |
| Four invoices and previews | 240 | 0 | 0 | 0 | 240 | 4 |
| Import, replay, overlap and refused manual entry | 240 | 40 | 0 | 40 | 240 | 5 |
| Allocation and fresh sessions | 240 | 40 | 40 | 0 | 200 | 6 |

**LB06 · Permissions.** With designated restricted sessions verify a register viewer without export rights can read the register but cannot download CSV. Staff without any bank permissions must not access the import screen or saved original. A statement viewer without import and retention rights may see a read-only screen but cannot upload, confirm or download originals. Staff without issuance or allocation grants must not issue or allocate. Check hidden controls and direct authorized-test links independently. Do not create new grants or use production accounts. Verify unchanged ledger. Missing roles mean NOT RUN.

**LB07 · Separate discount check.** Use a separate approved synthetic draft family with two current same-season signed agreements, no opt-out, no override and a full €300 base per child. Verify automatic first and second child amounts of €300 and €150 in signing order. Do not issue these drafts. Record any manual overrides in the main scenario separately. A batch over 20 obligations is optional and needs its own fixtures. SMTP and completed delivery replay belong to a separate authorized delivery run.

## Report

Return the origin and build evidence, run dates and widths, PASS / FAIL / BLOCKED / UNVERIFIED / NOT RUN for LB01–LB07, both byte checks, CSV counts, permission outcomes, observed checkpoint totals, retained synthetic records and reproduction steps for failures. Stop financial writes on any unexpected movement, privacy breach or ambiguous confirmation. Inspect persisted state before any retry. Do not clean up financial evidence or claim live approval.

## Recheck of the 22 December DEV run

Use the retained evidence with the original date range and deployed series. Do not repeat issuance, imports or allocations. For LB04, the existing bank receipt still triggers the overlap check after allocation. Use an isolated copy for the refusal test to avoid changing the accepted ledger if the guard regresses. Check both widths. For the other scenarios use read-only review on the original instance. Compare against the actual uploaded XML with the corrected reference. Keep the pre-payment PDF from that run if available. A new post-payment download cannot substitute for a missing baseline.

If the embedded browser blocks local files, use an approved desktop browser offline to open the comparator and inspect the downloads. Leave unavailable evidence UNVERIFIED. Local automated checks cannot establish what an unknown DEV revision returned.

## Operator only

For LB06 use separate active, non-superuser synthetic accounts without inherited billing grants. The isolated test creates these accounts only in the disposable test database. Do not change existing access to run this checklist.

| Account | Billing permission codenames | Expected boundary |
|---|---|---|
| Plain staff | None | No bank screen, retained original or issuance |
| Register viewer | `view_native_financial_register` | Read totals, no CSV |
| Exporter | `export_native_financial_register` | CSV only, no register page |
| Statement viewer | `view_native_statement_import` | Read-only view, no upload or original |
| Importer | `import_native_statement` and `retain_native_statement` | Both required for upload and original |
| Receipt viewer | `view_nativepaymentreceipt` | No issuance or allocation |

CI embeds the build revision automatically. For a manual build from a clean checkout, supply the full commit with `--build-arg BUILD_REVISION="$(git rev-parse HEAD)"`. Omit this argument for a modified checkout. Missing or invalid image metadata leaves the footer blank.


From the repository root, build a fresh kit before the first import with
`uv run python -m scripts.local_billing_kit tmp/browser-kit.zip --invoice FKC-0001`.
Use the actual number and a new filename if needed. Never regenerate for replay. The ZIP is private and stays out of Git.
