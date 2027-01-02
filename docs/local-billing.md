# Local native billing

Review the [first live cycle gates](w2-readiness.md#first-live-cycle-gates) before deployment. Deployment, activation and live email need separate approval. **Selecting local billing defaults both operations and issuance to enabled.** For an approved deployment with those operations held, apply all of these settings together to web and workers before restarting them.

```dotenv
LOCAL_BILLING_ENABLED=true
NATIVE_INVOICE_SERIES=FKC-2027
NATIVE_INVOICE_ANNUAL_ROLLOVER=true
W2_OPERATIONS_READY=false
W2_ISSUANCE_ENABLED=false
W2_DELIVERY_ENABLED=false
LOCAL_INVOICE_AUTO_ENABLED=false
```

**Member imports and billing planning stay open by design.** During this initial hold, authorised staff can confirm imports and create confirmed billing records before issuance or delivery begins. A financial pause (`W2_FINANCIAL_PAUSED=true`) or recovery hold also blocks planning. See the [owner decision](decisions.md#decisions-in-effect).

Local billing defaults to off. It selects staff-issued monthly and upfront invoices, the guardian portal, reconciliation, the register and private CSV export. Staff retain their existing permissions. By itself it grants no permissions and sends no email. The switch does not issue invoices automatically. Legacy Invoice Ninja credentials, live provider mode, Invoice Ninja autosend, TEST configuration files, TEST mail directories and DEV SMTP opt-in conflict with local billing. Use a separate database for DEV. The older TEST profile remains available with local billing off.

## Before the first real invoice

- Verify the existing club details and Swedbank account against current club records. The same account is used for payment instructions and FiDAViSta 1.01 imports. No external bank connection is made.
- Obtain joint owner and accountant approval of the monthly and annual PDFs. Verify the opening series and counter against internal and external activity before enabling issuance. Local PDFs omit the provisional TEST VAT text.
- Keep a private, stable DJANGO_SECRET_KEY. Back it up separately from the database. It protects encrypted originals and derives separate transaction and payer identifiers. Before any key rotation, pause financial writes and plan a verified data migration. A replacement key alone breaks decryption and import continuity. Restore the original key with its database in an isolated environment, verify a retained original byte for byte and replay a known file without a second receipt before resuming. Follow the [recovery procedure](w2-recovery.md).
- Verify restricted staff roles, overlapping exports and [original retention operations](w2-dec-6-operations.md) before live use. The existing six-month expiry still applies. Review [invoice corrections](#invoice-corrections) and agree on any separate accounting documents, refund procedures and guardian communication before live use.

## Annual invoice numbering

The example above is the proposed FK Cēsis configuration. Use the same values on web and workers. With rollover off (the default), local billing uses a single fixed series, defaulting to `FKC`. Keep TEST settings separate. Rollover requires local mode and an explicit opening series ending in a four-digit year, with the usual 32-character series limit. Keep that value fixed. Changing it or turning off rollover after use can hide history and block reconciliation.

New monthly and upfront invoices use the Riga issue year. Before the opening year, issuance is unavailable. The first unused 2027 number is expected to be `FKC-2027-0001`. A November 2027 charge issued in January 2028 keeps November coverage and uses the next `FKC-2028` number. Ordinary December charges remain excluded. If confirmation spans midnight, refresh the preview. Each series has a separate locked counter. Never reset, seed or reuse a voided number. Stop and investigate any counter behind its documents.

Authorised history includes the opening year through the current year for the exact prefix. Prior PDFs, payments, corrections, discounts and delivery history stay available. Review unsent older invoices manually. Scheduled first delivery only considers the current series and rechecks it in the worker.

## Operation

### Season renewal

Apply billing migration 0044 and core migration 0027 for the approval table and audit filter. This grants no staff permissions and creates no historical approvals. In local mode, active staff with `members.view_member`, `billing.add_billingrecord` and `billing.change_billingrecord` can open **Sezonas atjaunošana** at `/hub/dalibnieki/sezonas-atjaunosana/`. Use an active EUR plan and a billable month in its start year. Leave the group selection empty to include ungrouped members as well. A financial pause or recovery hold blocks confirmation.

Review the selection before confirming. The Hub prorates through the calendar year, recalculates family tiers and preserves payment choices. For example, three remaining installments on a ten-installment €500 plan cost €150 before discounts. Individual discounts require separate review. Existing season records, discontinued members, conflicting agreements and overlapping or uncertain prior schedules are skipped. Use the existing recovery process for a missing record from a signed agreement in its own season. A change to the previewed roster or price requires a fresh preview. Confirmation saves eligible records together and leaves earlier schedules, signed agreements and invoices intact.

**Unsigned agreements.** Active local staff with `members.view_member`, `billing.change_billingrecord` and the separate `billing.approve_unsigned` permission can approve one confirmed record with a compatible current prepared or sent agreement. Check member, plan, first month and amount. Enter a reason of up to 240 characters without sensitive data. The approval records who, when, why and which terms applied. It does not sign a document or carry into a different season. Changed terms require review. A void or replacement invalidates the old basis. Existing external agreement and legacy billing-only rules still apply. Use ordinary signing when the signed document arrives.

Renewal and approval issue no invoices and send no email. The batch page retains its normal scope and permissions. Review all included members again before issuing. Previously enabled delivery schedules can send eligible issued invoices.

### Annual payments

For **Vienā maksājumā**, confirm the member's billing record as usual. On the member's billing page or in the Hub batch preview, select the **first billable month**. For a catch-up period include that month. Check the payment mode and total before confirming. The first month identifies the single invoice. Other months in the range cannot generate installments for this record. The same advance limit as for monthly billing applies through next month.

A €500 full season generates one €500 charge before any discounts. A partial season uses the confirmed prorated total. Sibling tiers and approved individual reductions apply before issuance. Payment falls due on the first calendar 10th strictly after issue. The PDF lists the covered months. Check conflicts across the whole schedule, including any earlier provider activity, before retrying a refused charge. For an issued annual invoice use the document credit or void workflow. Monthly termination adjustments do not prorate an issued annual invoice.

Apply billing migrations 0042 and 0043 and core 0026 together before serving requests. Stop older web and worker processes during the upgrade. Existing issued documents remain monthly. Existing discounts remain active. After replacing or reapplying a discount, the older unique constraint can no longer represent its history. Use a forward repair or the approved backup recovery procedure if needed.

### Issuance and reconciliation

For a single month or a catch-up period, review the full preview and total. Each confirmation generates up to 20 new PDFs sequentially. Existing invoices and excluded rows do not use those slots. The result shows the current part only. Review it before choosing **Apstiprināt nākamo daļu**. Each invoice commits independently.

If interrupted, repeat the same confirmation to see already-issued documents and finish that part, or preview the original selection again. A new preview counts only the remaining eligible invoices. Check changed and failed rows before continuing. Issuance sends no email.

Issue a confirmed monthly charge individually or in a batch. Verify the PDF and number before proceeding with further charges. The authorized guardian can see an issued invoice immediately, without a delivery attempt. Existing TEST evidence never satisfies a local confirmation. A record with foreign invoice evidence or a TEST cancellation requires review. Do not delete evidence to unblock issuance.

New local PDFs show the service, child’s full name and month or season in the line item and notes. They include the child’s full personal ID in the personal-code field and optional bank description. The guardian’s personal ID is excluded. If the ID is missing, correct the member and preview again. Other eligible rows can proceed. Existing originals stay unchanged. Keep PDFs private, including email attachments.

Use **Maksājuma mērķī norādi rēķina numuru: [invoice number]**. Parents may append the printed description after a space for their payment records. This does not guarantee tax eligibility or acceptance of any evidence. See [bank matching](w2-dec-6-operations.md#staff-workflow).

Preview and confirm a Swedbank FiDAViSta file. Review any suspected duplicates before confirmation. Use short non-sensitive references for manual entries. A matching bank amount and date require staff to confirm that the manual payment is distinct. Suggestions never allocate money on their own. Verify the receipt, allocation and remaining balance in the register and portal. A link between local and foreign evidence holds operations and balance reporting for investigation, including historical links with reversals.

After activation approval, set `W2_OPERATIONS_READY=true` for operations and `W2_ISSUANCE_ENABLED=true` only when issuance is approved. Restart web and workers together. For an emergency stop use W2_FINANCIAL_PAUSED=true and restart all processes. Recovery holds still apply. Switching profiles is not a rollback and does not undo issued invoices, receipts or allocations.

## Individual discounts

In local mode, active staff with `billing.change_billingrecord` can open **Hub → Atlaides** at `/hub/rekini/atlaides/`. A valid local invoice series is required. Discounts are planning actions. A financial pause or recovery hold blocks confirmation even if the preview was open before the hold.

1. Search by name, group or plan. Select one or more confirmed billing records, including imported monthly plans. Filtering keeps previous selections. Check each member and season in the preview.
2. Choose the first and last month, inclusive, starting this month or later for installments. For an upfront charge include its first billable month, even if it has passed. Select overdue upfront charges separately from monthly ones. Enter a percentage from 0.01% to 100% under **Atlaide (%)**. The preview shows the rate and both euro amounts. Enter a short approval reference under **Pamatojums**. Keep personal codes, medical information and other sensitive details out of the reason. Staff with the same permission can see it in history.
3. Choose **Priekšskatīt atlaides**. Check the original and new amount for every listed month. Only eligible, positive, unissued charges are included. Skipped months and cancellations receive no discount. Each selected plan needs at least one eligible month. An existing individual discount within the period blocks the selection.
4. Choose **Apstiprināt atlaides** only after checking the whole selection. All displayed changes and their audit events save together. If a preview expires or the amounts or eligibility change, review a fresh preview. Check **Atlaižu vēsture** before retrying an interrupted submission.
5. Refresh any open issuance previews. The next single or batch issuance uses the reduced amount. Confirmation itself issues and sends nothing. Issued invoices retain their original PDFs and balances. Use [invoice corrections](#invoice-corrections) for an issued invoice.

An upfront discount applies once to the whole confirmed charge. The calculation starts from the scheduled amount after any sibling discount or earlier draft override. For example, a €50 installment already reduced to €25 by a sibling discount becomes €20 with a further 20% discount. Percentage reductions round to cents, half up. Earlier fixed reductions retain their recorded amounts. Any unconfirmed fixed discount needs a new percentage preview. A fully discounted billable month remains eligible for a zero-value invoice.

The agreed season total and original schedule stay visible as recorded. History shows the individual reductions separately. In **Atlaižu vēsture**, use **Mainīt vai atsaukt** on an eligible unissued charge. Enter a reason and either preview a replacement percentage or preview revocation. Check the payable amount and confirm. A replacement recalculates from the original charge. Revocation restores that charge, including any sibling tier. Each action affects one history row and preserves earlier approvals. Refresh open invoice previews. Discounts do not carry into another season automatically.

The local series and schedule must remain consistent with discount history. While a plan has active discounts, Django admin protects its currency, season, first installment month, installment count and skipped months. Create a new plan for changed terms. Keep the approving account for attribution and deactivate it when access ends.

## Invoice corrections

**Before voiding, check for portal access.** An issued invoice is available immediately. A guardian can download it before any email attempt, even between correction preview and confirmation. A download creates a parent invoice access audit event but does not prevent voiding or invalidate the preview. The original payable PDF remains downloadable after a void. Check the audit history and any transfer already in progress. If the guardian may have the original, contact them directly about the correction and reconcile any payment that arrives. MMS sends no correction notice.

Apply migration `billing.0038_local_invoice_corrections` with `uv run python manage.py migrate` before updating web and worker processes. Local billing uses the configured local series and the separate `billing.correct_local_invoice` staff permission. The migration grants no access. The TEST correction permission cannot authorize local corrections. The financial pause and recovery hold still apply.

Open **Maksājumi** in the family's Hub record and check the season. Renewals for the same member may appear in a separate section. For a manually entered member without a registration application, open **Ģimenes centrs** and find the member's billing record. The family route also requires the existing guardian change permission.

Check the original, allocations, bank receipts, unallocated transfers and any payments outside MMS. If payment status is uncertain, resolve it first. To correct an issued invoice, confirm that no payment was received. Enter a reason without personal or bank details, review the preview and confirm once. A changed balance, allocation history, exact receipt reference or delivery status can require a new preview.

- **Korekcija → Kredīts** reduces an unpaid balance by a positive amount up to the outstanding total. For example, credit €20 on €80 to leave €60 due.
- **Korekcija → Anulēšana** cancels the full positive balance. Any previous correction or delivery attempt prevents voiding.
- **Pārtraukšanas korekcija** follows recorded membership discontinuation. Once the effective date is reached, select only months after the termination month. Check the preview for full credits on previously uncorrected unpaid invoices and cancellation of selected unissued installments. The agreement and member must agree on the discontinuation. Unselected months stay unchanged. A blocked item stops the entire selection.

Active allocations, including future-dated reservations, block credit and void. Pending delivery blocks both actions. A credit or void prevents a new email of the original. Check the resulting balance in the register and parent portal. The original PDF and number stay unchanged. These actions record linked adjustments. They do not generate a separate numbered credit-note PDF, issue a replacement invoice, send a notice or refund money.

## Existing members with signed external agreements

Apply members 0013, registrations 0015 and billing 0039 with the normal migration graph before use. Only trusted, active staff with `members.import_external_members` can use **Dalībnieku imports** under `/hub/dalibnieki/imports/` when local billing is enabled. This permission authorizes creating member and billing records and attesting to agreement and recipient details. Grant it separately from issuance and email rights. No staff grants are installed automatically.

1. Download the template. Use UTF-8 CSV with a comma or semicolon, up to 500 members and 512 KiB. Preserve leading zeroes in the child’s personal code by treating the column as text. Supply `member_name`, `member_personal_id`, `guardian_name`, `guardian_email` and optionally `guardian_phone` and `training_group`. Use the same guardian details for siblings. Each file uses one active plan and first billable month in its start year. An optional group supplies the default when the row has none.
2. Check the recipient against club records, the masked personal code, group, family position and first payment. Existing eligible siblings come first. Order new siblings in the file to determine their discount positions. Correct conflicts before confirming. The importer can fill blank name or phone fields and refuses conflicting nonblank details.
3. Reselect the identical file within 15 minutes. Confirm the signed external agreements, addresses and sibling order. The preview retains no CSV file. A changed file or stale preview requires a fresh review. The import records the staff member and confirmation time, with no invented signature date and no historic balance. A failed batch rolls back as a unit.
4. Use the existing monthly issuance and delivery actions. Import alone issues no PDF and sends no email. The imported schedule and sibling tier stay fixed. [Individual discounts](#individual-discounts) can reduce future charges separately. Check dates before import. Issued invoices may enter the normal scheduled delivery queue if already enabled.
5. The guardian can verify their email and download invoices without applying. **Papildināt dalībnieka informāciju** starts or resumes registration. Staff must confirm a matching imported child before approval. A different guardian or ambiguous identity needs staff review. A corrected email on the same account requires verification of the new address. There is no automatic ownership transfer.
6. Have the guardian sign the new MMS agreement. External billing continues while signature is pending. Signing retains existing installments, invoices and payment history. The member list in Django admin shows the external agreement status. For a later season, use the normal staff renewal and confirm the draft separately.

See the [implementation and verification plan](superpowers/plans/2026-12-23-existing-member-import.md).

## Invoice email

Local invoice email is off by default. Activation requires separate approval. Apply billing migration 0037 and review staff access first. The TEST sender and recovery permissions do not authorize local email or recovery. No grants are assigned by the migration.

1. For manual delivery, set `W2_DELIVERY_ENABLED=true` with local billing on. Use `DJANGO_DEBUG=false`, an HTTPS `SITE_URL` origin, `EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend`, the authorized SMTP relay and exactly one of TLS or SSL. Set `INVOICE_FROM_EMAIL` or verify the fallback `DEFAULT_FROM_EMAIL`. Leave TEST configuration, mail directory and `W2_DEV_SMTP_VERIFIED_FROM` unset. Restart web and worker processes with matching settings.
2. Authorized active staff with `billing.email_local_invoice` can preview and confirm a single invoice or a batch in **Rēķinu piegāde**. The original PDF and authenticated portal link normally go to the active guardian's verified current address. For an imported obligation still covered by the external agreement, staff confirmation also permits delivery to that exact address on the original guardian account before verification. That email links to the verification page. Confirmation gives no portal access and does not change TEST behavior. Verification has no DEV date cutoff. Check recipient, series, PDF and any previous delivery outside MMS before enabling the schedule.
3. For automatic delivery, set `LOCAL_INVOICE_AUTO_ENABLED=true` and `LOCAL_INVOICE_AUTO_USER_ID` to the numeric ID of an authorized staff account with that local email grant. Keep production workers asynchronous. With `TIME_ZONE=Europe/Riga`, run `uv run python manage.py schedule_local_invoice_delivery` once and keep `qcluster` running. The command schedules the next 09:00 Riga run without sending. The scheduler may catch up after downtime.
4. **The first run includes the entire unsent backlog** in the active issuance series, including zero-value and paid invoices. There is no issue-date cutoff. No invoices are issued by this job. Credited invoices, voided invoices and all prior attempts are excluded. The schedule uses the same recipient rules as manual delivery. It can send an imported invoice before verification if its linked external agreement remains active and the original guardian account still has the exact staff-attested address. Other unverified recipients, ownership mismatches and missing or damaged PDFs leave the invoice unsent for later checks. Review them in **Bez piegādes mēģinājuma**. SMTP acceptance does not prove inbox arrival.
5. A previous-year job that has no reservation is held for staff delivery. If midnight passes after reservation but before SMTP, the worker records a refusal with `year_changed_before_send`. No mail was submitted by that attempt. Verify the delivery history, follow the existing manual resolution process and close the attempt. MMS preserves the reservation and does not retry it. Coordinate any authorised out-of-band delivery separately.
6. Check **Jāpārbauda** for ambiguous or failed attempts. Staff with `billing.recover_local_invoice_delivery` can review and close eligible attempts without resending. No automatic retry follows an existing reservation. To pause automation, disable `LOCAL_INVOICE_AUTO_ENABLED` and restart workers. To stop manual delivery too, disable `W2_DELIVERY_ENABLED` and restart all processes. A registered schedule remains in the database. Review queued work before re-enabling or restoring a backup.

## Compare Zoho delivery logs

Apply billing migration `0040_delivery_message_id` before restarting web and qcluster. New local manual, batch and scheduled SMTP sends reserve a random Message-ID in the database before submission. The operator report reads these attempts even when sending is paused. It does not contact Zoho, store the CSV, alter attempts, release pending corrections or resend email.

1. In [Zoho Mail Admin Reports](https://www.zoho.com/mail/help/adminconsole/log-reports.html), choose Logs → Mail logs → Delivery logs. Filter for outgoing invoice mail from the intended environment and date range. Include **MessageID** and **Status** in Manage Columns. Export a private UTF-8 comma-separated CSV. Keep it outside Git, public storage and logs.
2. Select the corresponding inclusive Europe/Riga reservation dates. Export enough time to cover relay delays and check adjacent dates near midnight. The command compares every supplied CSV record against the selected local attempts. Run in the authorised local billing environment with the correct series. For example, with the private file path in `ZOHO_CSV`, run

   ```bash
   uv run python manage.py reconcile_zoho_delivery --from-date 2026-12-01 --to-date 2026-12-31 < "$ZOHO_CSV"
   ```

3. Use the JSON attempt and document IDs to investigate. CSV record numbers include the header as record 1. Only a single matching `Delivered` status and an accepted MMS attempt produce `matched`. This does not establish that the guardian read the email. Check `review` for bounces, unknown statuses and conflicting outcomes. Check `duplicate` for repeated log records. `missing` means no match in this export. `untracked` covers older attempts without an ID. None of these proves a resend is safe.
4. Inspect `provider_only_records` for MMS IDs outside the selected attempts, including possible gaps after restore. `provider_only` counts distinct such IDs. `ignored_records` counts rows without a recognised MMS identifier. Confirm that Zoho preserves the original Message-ID and the expected status labels with an authorised controlled send before relying on the report. Investigate rewritten IDs, missing exports and later bounces in Zoho. Never match by subject or address alone.

This report covers reservations. Check the unsent worklist separately for scheduler failures before reservation. Existing closure and 30-day pending rules still apply. Keep the report private and dispose of the export under the operating policy.

## Browser acceptance

Use the [local billing browser handoff](acceptance/local-billing-browser.md) on an isolated DEV database with the matching private synthetic XML kit.
