# Native billing readiness and review record

## January application candidate

**29 December 2026 · Owner accepted the January application tasks on DEV build `7edb8fb`.** The [acceptance record](acceptance/january-invoicing.md#owner-sign-off-on-29-december-2026) separates the agreement walkthrough and 218 automated passes from unverified manual billing scenarios. The configured series opens in 2027. Production configuration, joint PDF approval and [live cycle gates](#first-live-cycle-gates) remain open.

After upgrading, refresh any open import preview. Earlier tokens predate comparison of payer accounts on duplicate rows. Existing receipts and manual allocations remain intact. The approved register CSV still identifies invoice movements by evidence ID. Check the linked original for its full number.

**28 December 2026 · Updated implementation scope.** The owner completed the requirements questionnaire and brought automatic rollover into this application change. The dated decisions below retain the original timing and historical evidence. This update supersedes the earlier deferral. No live action is authorised.

- [Local invoicing](local-billing.md#annual-invoice-numbering) requires a child ID for new PDFs and uses separate counters by Riga issuance year when opted in. Configure `NATIVE_INVOICE_SERIES=FKC-2027` and `NATIVE_INVOICE_ANNUAL_ROLLOVER=true` on web and workers. Check the opening counter and preserve financial holds. Staff must review older unsent invoices manually.
- [Local agreement version 2](local-agreement-pdfs.md) applies to new preparations and previews when this build is used. Pending jobs keep their version. Signed originals and issued financial obligations remain unchanged.
- [Payment matching](w2-dec-6-operations.md#staff-workflow) accepts a complete leading number and optional description. Retain manual allocation and payer consent.
- The current pre-change PostgreSQL 18.7 focused run passed 15 tests, including earlier permissive wording assertions. The four failures recorded below describe an earlier checkout. New tests require the approved instruction, both ID placements, stale and mixed-batch handling, cross-year history and conflict refusal.

Joint owner and accountant PDF approval, F0–F2 evidence, production configuration, deployment, activation, issuance, delivery and bank authority remain separate. See [first live cycle gates](#first-live-cycle-gates).

## Release evidence rechecked on 27 December 2026

The [infrastructure cutover record](https://github.com/linards-kalvans/fk-cesis/blob/3bc2f4f3858fca230daba6eca7b2ec9a39fbc8aa/docs/native-billing-cutover.md#L1-L31) reports DEV and production deployment on 23 December. Production 0.788 was **staged**, with operations, issuance, manual delivery and scheduled delivery off. The original `FKC` series decision was superseded on 28 December. The 1 January 2027 cutover stands. The first number was unallocated at that check. DEV uses `DEV-INV`. This updates the earlier opening-number question and handoff below. Verify the current historical register, external activity, counter and collision risk before first use. Never seed or reset the counter. Escalate a conflict.

See [revisions, CI and operational gaps](acceptance/m0-architecture-review.md#release-evidence-and-correction-to-finding-5). The [27 December local annual billing candidate](w2-native-billing-delivery-plan.md) is separate from the staged release. Confirm current controls, the actual relay and delivery logs, and tested consistent recovery. The operator report and date do not close F0–F2 or authorise live activity. Retain the [first live cycle gates](#first-live-cycle-gates).

**28 December 2026 · Opening number (DEC-3).** The owner selected `NATIVE_INVOICE_SERIES=FKC-2027` for the January launch and confirmed that the series has never been used outside MMS and `FKC-2027-0001` is available. Before issuance, check for intervening activity, existing documents across series, the production counter and matching web and worker configuration. Stop on conflicts. This decision allocates no number and grants no deployment or activation authority.

**28 December 2026 · Production mail configuration.** The owner supplied settings indicating ZeptoMail EU over SMTP with STARTTLS on port 587 and separate invoice and registration senders. Verify the effective relay and senders on production web and worker, then confirm where to correlate MMS attempts with provider delivery and bounce records. The supplied configuration alone establishes neither runtime settings nor successful delivery.

**28 December 2026 · Delivery monitoring.** The owner confirmed access to the ZeptoMail dashboard and can monitor delivery outcomes. Matching individual MMS attempts to provider records remains unverified.

**28 December 2026 · Opening balances.** The owner confirmed that all members are expected to start on 1 January 2027 with zero balances, with no outstanding 2026 obligations or advance payments covering 2027. Verify opening totals against the register and bank evidence at cutover. Reconcile any intervening activity before issuance.

**28 December 2026 · Final invoice review.** The owner confirmed the manual template edits are complete. After implementation and testing, the owner and accountant will jointly review and approve the final rendered invoice layout, wording and contents before production deployment. Joint approval remains pending and is separate from review of the first live batch.

**28 December 2026 · Focused PDF verification failed.** At `488412c` with pending invoice edits including the untracked `templates/billing/_native_invoice_description.html` (template and test diff plus partial SHA-256 prefix `0d18e6029c03`), isolated PostgreSQL 18 ran `tests/billing/test_local_issuance.py`, `tests/billing/test_local_upfront.py` and `tests/acceptance/test_local_billing_evidence.py`. Eleven passed and four failed. The monthly, annual and download checks expect “Ieteicamais maksājuma mērķis” but the template says “Maksājuma mērķī norādi rēķina numur”. Resolve the wording and rerun. Current local issuance still omits the ID. See the revised DEC-7 payment instructions below.

**28 December 2026 · January 2027 rollout plan.** The owner chose an initial batch of 3–5 invoices covering different billing scenarios. This is an operational target. Check assigned numbers and stored PDFs before sending. Reconcile delivery attempts with provider evidence before processing the remaining invoices. This plan grants no live issuance or delivery authority.

**28 December 2026 · FK Cēsis launch permissions.** The owner reports that all current staff users have the full set of permissions and chose to retain the existing policy and grants for invoicing launch. Minimise pre-launch code changes. Verify effective staff permissions against the existing policy during F2 and report discrepancies without changing grants. This decision applies to FK Cēsis staff only. It leaves financial holds, activation gates and the future platform role design unchanged.

**28 December 2026 · Restore rehearsal.** The owner confirmed a successful, verified restore of the current production MMS backup, including the database and uploaded documents, in an isolated environment. The F2 review still needs to match the restore evidence to the release candidate and check financial recovery and timing.

**28 December 2026 · Backup frequency.** The owner reports one production MMS backup per day. Daily snapshots alone cannot meet the approved four-hour recovery point for routine data, financial records and signed originals. Verify whether additional off-host recovery points cover both database and files. If absent, record the gap for F2 and DEC-8 review. Backup age alone does not suspend authorised operations or release any hold.

**28 December 2026 · Temporary FK Cēsis launch exception.** The owner accepts daily backups for FK Cēsis at invoicing launch and defers implementation and verification of the four-hour recovery point to M1. If daily backups are the only recovery points, nearly a day of changes could require reconstruction, and longer if a backup fails. Keep the four-hour target and operator alerts in place. This exception does not waive DEC-8 reconciliation, recovery holds or separate activation approval.

**28 December 2026 · Initial bank reconciliation.** The owner chose fully manual bank statement imports and payment reconciliation as needed at launch. No fixed schedule is set. The owner and accounting will agree on the frequency. No automation is requested.

**28 December 2026 · First live batch review.** The owner and accountant will review the selected members and agreements, billing months, amounts, discounts, deadlines, zero-value invoices and exceptions together before staff confirm issuance. The review and live authorisation remain pending.

**28 December 2026 · Invoice recovery risk accepted temporarily.** For FK Cēsis launch, the owner chose to retain daily backups without an extra per-batch backup or manual PDF archive. Revisit during M1. Invoices issued after the last verified backup may be unrecoverable. Provider logs can help reconcile attempts, but [Zoho’s bounce FAQ](https://help.zoho.com/portal/en/kb/zoho-cpaas/faqs/sending-emails/articles/where-can-i-view-bounced-emails) excludes viewing bounced content, delivered attachment recovery is unverified and unsent invoices never reach the provider. Keep [DEC-8 recovery safeguards](w2-recovery.md) in force. Missing originals, uncertain numbering or unresolved delivery outcomes keep billing closed after recovery.

**28 December 2026 · January release scope.** The owner selected the latest tested application version for the planned release before January issuance, including annual invoicing, individual discount improvements and the owner’s manual invoice template adjustments. Verify the final combined candidate, record its revision and image digest, and compare it with the running production release. Deployment and live activation require separate approval.

**28 December 2026 · Final owner approval.** The owner approved clauses 4.5 and 4.6 exactly as written below for the planned January release. This supersedes the preliminary approval of clause 4.5. Use a new agreement template version and preserve existing originals.

**28 December 2026 · Zero-value invoices (DEC-2).** The owner reports that the accountant confirmed eligible €0.00 invoices for fully discounted charges should be issued, numbered and emailed like regular invoices. The owner’s launch decision remains conditional on the existing workflow supporting this without code changes. Verify a fully discounted billable month through issuance, numbering and captured batch email on the final candidate. Do not create new obligations for excluded months or missing installments. If the workflow fails, report the exception before changing code.

**28 December 2026 · First issuance window (DEC-1).** The owner plans to issue the first January batch between 2 and 5 January 2027 inclusive. The cutover remains 1 January. January monthly invoices issued in this window are due on 10 January. The target window does not authorise issuance or delivery.

**28 December 2026 · Overpayments (DEC-4).** At launch, staff allocate only the amount due and leave any excess unallocated on the original receipt. Once the next eligible invoice is issued, staff verify the intended invoice and explicitly apply the remaining funds up to its outstanding balance. For a €60 receipt against €50 due, €10 remains available. [Automatic allocation](roadmap.md#automatic-allocation-of-overpayments) is a separate follow-up.

**28 December 2026 · Partial payments (DEC-4).** Keep the unpaid balance on the original invoice until settled. Allocating €30 to a €50 invoice leaves €20 outstanding on that invoice. Do not add the €20 to the next invoice.

**28 December 2026 · Unmatched payments (DEC-6).** Leave a recorded receipt unallocated until staff identify the correct member and invoice and manually confirm the allocation. Bank entries whose transaction identity cannot be verified remain in [quarantine](w2-dec-6-operations.md).

**28 December 2026 · Returned payments (DEC-4).** For a confirmed bank return, staff manually reverse the affected allocation with a reason, verify that the invoice balance reopens and reconcile the return with accounting. Imports skip debits. Reversal restores the receipt’s unallocated balance without recording the bank return. Do not reuse the returned amount. Track the difference with accounting until reconciled.

**28 December 2026 · Incorrect invoices (DEC-4).** The owner prefers voiding an eligible unpaid invoice and issuing a corrected replacement while preserving the original and audit history. Replacement issuance is outside MVP scope. Keep [existing correction safeguards](local-billing.md#invoice-corrections) unchanged. A void does not issue a replacement, and any prior delivery attempt or correction blocks voiding.

**28 December 2026 · Payment reminders.** The owner placed [manual MMS reminders](roadmap.md#manual-payment-reminders) on the backlog without a deadline. They are outside launch scope. The Hub lists overdue invoices, but the [invoice delivery workflow](local-billing.md#invoice-email) has no separate reminder action.

**28 December 2026 · Invoice issuance point (DEC-3).** The owner approved the existing MMS workflow. After staff confirmation, the invoice is issued when the transaction storing its permanent number and original PDF commits. Email delivery is separate. A failed or delayed send does not undo issuance or justify issuing a duplicate. The owner reports that the accountant confirmed this issuance point.

**28 December 2026 · Historical billing cutoff (DEC-1).** January 2027 is the default first covered month. The owner allows individually selected earlier invoices if necessary. No blanket catch-up is planned. Before confirming an exception, check the agreement, earlier invoices and payments outside MMS, and reconcile any discrepancy with the confirmed zero opening balances. Existing eligibility and duplicate checks still apply.

**28 December 2026 · Historical invoice approval (DEC-1).** Any staff member with existing invoice issuance permission may approve a pre-January 2027 exception after the checks above. No additional permission is required. The owner and accountant still review the first live batch together, including any exceptions.

**28 December 2026 · Bank statement retention (DEC-6).** The owner approved retaining original bank statements in production for six calendar months from import confirmation. Access ends at expiry. Nightly cleanup removes expired originals while preserving payment records and reconciliation history. [Live scheduling and recovery-copy checks](w2-dec-6-operations.md#retention-and-recovery) remain separate.

**28 December 2026 · Production statement format (DEC-6).** The owner selected Swedbank Latvia FiDAViSta XML and confirmed that identical payments had the same `BankRef` in the independently downloaded overlapping statements checked. This confirms reference stability in those samples. Import deduplication, reconciliation of totals and live import authorisation remain separate.

**28 December 2026 · Recovery responsibilities (DEC-8).** The owner will coordinate technical recovery. The accountant will independently verify the financial records before operations resume. Verification does not automatically release a recovery hold or authorise resumption.

**28 December 2026 · Billing resumption after a serious incident (DEC-8).** The owner decides when billing may resume after the discrepancy is resolved and the accountant independently verifies the resolution. Record the verification and explicit owner approval before resuming. Existing recovery holds and release procedures remain in force.

**28 December 2026 · Child personal ID (DEC-7).** The owner reports accountant confirmation that the invoice should include the child’s full personal ID for tax purposes. The [example](../templates/billing/example_invoice.html#L132) includes it, but [local issuance](../apps/billing/native_issuance.py#L865) supplies an empty value and the [local test](../tests/billing/test_local_issuance.py#L67) expects that omission. Resolve this discrepancy and review privacy and delivery implications before release. The [payment instructions](../templates/billing/native_invoice.html#L141) distinguish the invoice number from the optional description.

**28 December 2026 · Invoice PDF scope (DEC-7).** Include the child’s full personal ID in the personal-code field and optional payment description on new native invoice PDFs. Omit the ID from email subjects and bodies. Preserve issued originals. Implementation, regression tests and privacy review remain pending. Review the existing imported-member delivery exception because the PDF travels as an email attachment.

**28 December 2026 · Imported invoice recipients (DEC-7).** The owner chose to retain existing import confirmation and delivery safeguards for invoices containing a child’s personal ID. Staff confirm addresses against existing club records at import. No additional manual check is required before each send. The exception applies only to the exact staff-confirmed address on the original active guardian account while the linked external agreement remains active. A changed address and portal access still require verification. This decision does not authorise live delivery.

**28 December 2026 · Failed or uncertain delivery (DEC-7).** Staff investigate each bounce or uncertain outcome manually using ZeptoMail logs and the MMS delivery history, contacting the parent if necessary. Preserve the original outcome. Do not retry automatically or resend while delivery remains uncertain. Closing an eligible [delivery review](local-billing.md#invoice-email) does not resend the invoice or establish successful delivery.

**28 December 2026 · Misdirected invoices (DEC-7).** If an invoice containing a child’s personal ID reaches the wrong recipient, the owner will personally coordinate the incident response, contact the unintended recipient and assess whether privacy notifications are needed.

**28 December 2026 · Missing child personal ID (DEC-7).** The owner chose to block issuance only for the affected member until the ID is supplied. For single and batch issuance, flag the missing ID at preview and recheck before numbering. Create no invoice or PDF for that row. Continue other eligible rows and require a fresh preview after correction. Implementation and verification remain pending.

**28 December 2026 · Refunds (DEC-4).** Follow existing FK Cēsis financial approval procedures to authorise refunds. At launch, staff will process approved refunds manually through the bank in coordination with accounting, outside MMS. Reconcile the bank evidence against the original receipt and any allocations. Imports skip outgoing debits, so check for refunds before reusing an unallocated balance. Never apply refunded funds to a later invoice. Reversing an allocation does not transfer money.

**28 December 2026 · Accounting exports (DEC-6).** Use the existing financial register CSV at launch. Review any changes after the accountant provides feedback. No new export format is required for launch.

**28 December 2026 · VAT treatment (DEC-3).** The owner reports that the accountant confirmed FK Cēsis membership fees are outside VAT for both monthly and annual invoices. Check the exact Latvian wording on the revised invoice example. This confirmation covers membership fees only.

**28 December 2026 · Installment rounding (DEC-2).** The owner approved retaining the existing calculation. The final installment absorbs the rounding difference, so €100 splits into €33.33, €33.33 and €33.34. If that would make the last installment negative, the existing fallback distributes whole cents across installments, starting with the earliest.

**28 December 2026 · Monthly membership termination (DEC-2).** The owner approved retaining the [existing termination workflow](local-billing.md#invoice-corrections). The termination month remains payable in full without daily proration. Once termination takes effect, staff can cancel eligible unissued installments from the following month. For a 15 March termination, March remains payable and April is the first month eligible for cancellation. Issued annual invoices are handled separately.

**28 December 2026 · Early termination after annual payment (DEC-2/DEC-4).** Review unused prepaid months individually with accounting. Follow existing FK Cēsis financial approval procedures and process any approved refund manually through the bank. Early termination does not automatically trigger a refund or change the issued annual invoice.

**28 December 2026 · Credit notes (DEC-4).** The owner accepted the existing linked credit and void workflow for eligible unpaid invoices at MVP launch. Staff will handle any required formal credit notes manually with accounting. Generating separate numbered credit-note PDFs in MMS is outside MVP scope.

**28 December 2026 · Numbering across years (DEC-3).** Use existing series configuration for 2027. Implement and verify [automatic annual rollover](roadmap.md#annual-invoice-numbering) before January 2028. [Local billing](local-billing.md) currently restricts historical access to the configured series. Do not simply switch the setting at year-end or reset a counter.

**28 December 2026 · Historical invoice numbering (DEC-3).** Use the calendar year of actual issuance, regardless of the billing period. An eligible November 2026 charge issued in January 2027 uses the next available number in `FKC-2027` and retains November 2026 as its covered month. Ordinary December charges remain excluded. Existing eligibility and historical exception checks still apply.

**28 December 2026 · Voided invoice numbers (DEC-3).** The owner confirmed that voiding an invoice permanently reserves its full number. Preserve the original and audit history. Continue with the next sequential number without filling gaps or reusing any issued number.

**28 December 2026 · Payment instructions (DEC-7).** The owner selected “Maksājuma mērķī norādi rēķina numuru: [invoice number]”. The owner revised the earlier decision to support tax-refund documentation. Include the service, child’s full name, full personal ID and month or season in the optional description parents can append to the invoice number. The invoice number alone supports exact reference matching. Additional text may require manual reconciliation. See [VID guidance on supporting documents](https://www.vid.gov.lv/lv/biezak-uzdotie-jautajumi-katalogs/iedzivotaju-ienakuma-nodoklis-attaisnotie-izdevumi).

**28 December 2026 · Disposable wording check (superseded).** These results cover the earlier wording without the ID in the optional description. In an isolated copy with the corrected instruction, shared description partial and corresponding test expectations, the three focused PostgreSQL 18 suites above passed all 15 tests. Separate monthly and annual HTML renders with a synthetic ID showed it only in the personal-code field. The working template and tests remain unchanged. Actual local PDF issuance with the ID still requires implementation and verification.

**28 December 2026 · Payment reference recognition (DEC-6).** Required for launch. Recognise a single complete invoice number at the start of the payment purpose even when followed by the optional description. Preserve number-only matching across import and reassessment. Keep partial, multiple or conflicting references for staff review. Preserve transaction identity, duplicate prevention, privacy and explicit staff allocation. Test the configured series with synthetic data. Test matching with `FKC-2027-0001` alone and followed by the optional description. Finish the F2 questionnaire before implementation.

**28 December 2026 · Payment recognition (DEC-6).** The owner confirmed the existing bank value-date rule for production. Use the bank value date in Europe/Riga as the effective payment date. Future-dated receipts remain unavailable for allocation until that date.

### Terms to reconcile before first issuance

**Clause 4.5 · Approved wording**

> 4.5. Futbola klubs atbilstoši Vecāka reģistrācijas laikā izvēlētajai maksāšanas kārtībai izraksta Vecākam rēķinu par visu sezonu vienā maksājumā vai atsevišķus rēķinus par katru mēnesi, par kuru veicama līdzfinansējuma maksa. Rēķina summa tiek aprēķināta, ņemot vērā Līguma 4.1. punktā noteikto līdzfinansējuma maksu un Vecākam piešķirtās atlaides. Apmaksa tiek veikta bezskaidras naudas norēķinu veidā, pārskaitot rēķinā norādīto summu uz Futbola kluba norādīto bankas kontu.

**28 December 2026 · Annual invoicing.** The owner reports that the accountant confirmed a single charge for the applicable season, including a prorated charge for members joining mid-season. Final review of the revised invoice example remains separate.

**28 December 2026 · Annual payment deadline.** The owner chose to show the deadline for a single seasonal payment only on the invoice. Do not add clause 4.6.1. The [annual calculation](local-billing.md#annual-payments) remains the first calendar 10th strictly after issuance.

**Clause 4.6 · Approved wording**

> 4.6. Vecāks veic samaksu līdz kārtējā mēneša 10. datumam par tekošo mēnesi, iemaksājot maksu norādītajā Futbola kluba norēķinu kontā.

**28 December 2026 · Late invoices.** The owner chose to keep clause 4.6 exactly as written above. Only when the covered month’s deadline has been reached or passed at issuance, show the adjusted deadline on the invoice itself. For FK Cēsis this is the first 10th strictly after issuance. Earlier invoices retain the covered month’s 10th. No additional sentence is needed in the agreement.

**28 December 2026 · Existing signed agreements.** The owner reports that the accountant confirmed the transition from previous-month to current-month billing for existing members effective 1 January 2027. The owner confirmed that existing parents were notified at meetings with club staff in early December 2026. Preserve signed originals and previously issued invoices.

Follow the [local PDF versioning rules](local-agreement-pdfs.md). The [application candidate](#january-application-candidate) implements the new version. Activation remains separate.

The [versioned local agreement](../templates/agreements/pdf/v1_2026_11.html#L66-L67) describes an invoice for the season in clause 4.5 and payment for the previous month by the tenth in clause 4.6. Compare monthly issuance and the [W2 rule](w2-native-billing-delivery-plan.md) in [`due_date_for`](../apps/billing/native_issuance.py). For January 2027 coverage, issuance on 5 January gives 10 January, while issuance on 10 or 15 January gives 10 February. A previous-month interpretation would put January payment on 10 February in all three examples.

On 27 December the owner chose [same-month payment with one recurring due day per membership plan](decisions.md#d02-monthly-payment-deadlines) for ordinary monthly invoices. Use the last calendar day if the configured day is missing. If the resulting deadline falls on or before issuance, use the next adjusted plan deadline strictly after the actual issue date. Keep the 10th for existing FK Cēsis plans during migration unless another day is explicitly approved. The current template and fixed-day implementation still need reconciliation. Owner and accountant should confirm the applicable agreement versions, cadence, coverage, effective dates, late and advance cases and handling of existing or external agreements before live issuance. Record the decision with the [accounting questions](w2-accounting-alignment.md) and test each example. Preserve signed bytes and previously issued evidence. This comparison does not determine the terms of any particular signed agreement.

## Owner production review on 23 December 2026

These are scope and risk decisions. They grant no deployment or live sending authority.

| Review items | Decision |
| --- | --- |
| C1, C2, H6 | [Ansible handoff](w2-fk-cesis-ansible-prompt.md) covers runtime and tracking the agreed permanent series. Confirm the exact opening number before first use. The owner intends local billing to enable operations and issuance by default. Keep that behaviour. |
| H1, M3, M5 | Owner accepts current guardian access, staff permissions and migration risks. Ordinary members can be reassigned in Django admin. Historical access follows the current guardian. The guardian field is read-only for members with external membership evidence. |
| H2, H8, M2 | Owner will cover key custody through backups and assigns disaster recovery to `vps-monitoring`. No new purge scheduling requested. Existing expiry and purge behaviour remains unchanged. Backup and restore evidence was outside this review. |
| H3, H4 | Owner reports no existing issued invoices and approves current invoice contents and sending imported invoices to the exact staff-attested address without prior verification. Portal verification remains required. Check bounces in Zoho. Future scheduled runs can still pick up a backlog. |
| H5, M6 | [Compare Zoho logs](local-billing.md#compare-zoho-delivery-logs) with durable delivery attempts. Verify provider ID preservation and status labels before relying on the report. |
| H7 | Owner will closely monitor the first bank reconciliations. Compare overlapping exports and check returned payments separately. Debits are skipped. For large files that exceed the confirmation request limit, export smaller date ranges. |
| M1, M4 | Single-month and catch-up batches now generate up to 20 PDFs sequentially per [staff confirmation](local-billing.md#operation). [Portal access before voiding](local-billing.md#invoice-corrections) requires a staff check. |

Financial cutover, historical billing, correction procedures, bank reconciliation and automation were acknowledged. Accountant acceptance and the first live cycle remain separate.

## Invoice delivery acceptance

**23 December 2026 · Owner approved local invoice delivery in acceptance testing.** The [delivery workflow](local-billing.md#invoice-email) supports individual and batch email to verified guardians and an optional daily 09:00 Riga run for already issued invoices with no previous delivery attempt, including the backlog.

The implementation landed in `2d2146a`. [CI passed on `64caec8`](https://github.com/linards-kalvans/fk-cesis-mms/actions/runs/51264858311) after a test fixture correction. The owner did not identify the deployed revision or report individual replay or inbox results. This sign-off covers delivery functionality only. Live sending, deployment, automatic monthly issuance and formal F1 acceptance remain separate decisions.

**Later change for imported members.** The [existing-member workflow](local-billing.md#existing-members-with-signed-external-agreements) added in `afe9fef` allows manual and scheduled delivery before verification to the original guardian account’s exact staff-attested address while the linked external agreement remains active. This grants no portal access. The owner [accepted import and onboarding](superpowers/plans/2026-12-23-existing-member-import.md#owner-acceptance) without reporting individual delivery results or the tested revision. The earlier delivery sign-off predates this exception.

## Earlier LAN acceptance

21 December 2026 · local TEST commit `35f1856` on `dev`, based on `b8d8a65`. **Keep live operations closed.** The owner accepted the functional LAN TEST workflows through batch, classification, payer recognition and the register. The nine-check owner sign-off below covers the financial integrity walkthrough. The recovery drill remains engineering evidence pending formal acceptance. See the [rehearsal](archive/evidence/w2-d9-rehearsal.md), [recovery runbook](w2-recovery.md), [legacy inventory](w2-legacy-fence.md) and [owner record](w2-native-billing-delivery-plan.md).

## Financial integrity candidate

The owner accepted batch issuance on 19 December, the [parent overview](reference/w2-parent-overview.md#owner-approval) on 20 December and [receipt reassessment](w2-dec-6-operations.md#lan-acceptance) through 21 December.

**21 December 2026 · Owner LAN TEST passed 9/9.** The owner confirmed all nine checks on the isolated staff instance on port 8768. The walkthrough covered opening balances, the future value-date hold, blocked charges, three cents split five ways, missing PDF evidence, both account aliases, January batch issuance and replay, direct allocation, and register/CSV agreement.

A read-only recheck matched the running application to the working tree and confirmed two January invoices (€100 and €0), one statement import and two receipts. The December register showed €125 received, €100 allocated once, €25 unallocated and €0 outstanding. The €100 receipt valued 3 January 2027 remained outside December totals. Garbled Latvian characters on plain-text refusal pages remain a known display issue. Formal F1, accountant review and live authorization remain separate.

* D2 uses the same eligibility check for preflight, individual and batch previews and confirmation. Choose an eligible month up through the next Riga month. A later invoice for an earlier month still needs a valid ordinary obligation. July, December and additional plan exclusions apply to stored and derived installments. Keep stored coverage and amounts intact. A negative final rounding residual triggers whole-cent distribution starting with the earliest installments.
* **21 December TEST eligibility.** Require an active member, confirmed EUR installment record and a current signed agreement for the same member when agreement history exists. For [local imported members](local-billing.md#existing-members-with-signed-external-agreements), an active linked external agreement can continue to cover eligible charges while the replacement MMS agreement awaits signature. Legacy confirmed billing-only records with no agreement history remain supported. Same-plan explicit billing starts must agree. A later-season renewal can carry forward the signed agreement. An upfront row alone cannot establish historical coverage. Missing schedule evidence, changes inconsistent with issued snapshots and totals above the confirmed amount require review. Hold uncertain lifecycle, provider evidence, conflicting member/month coverage or unsupported amounts for review. Resolve arrears and duplicates explicitly with the accountant before any exception. No general member/month uniqueness constraint or automatic cancellation applies.
* Confirmation locks same-member billing records, agreements, member, plans and existing installments in order before new numbering. Changed selection or lifecycle requires fresh review. Existing issued evidence remains immutable. D3 uses the same digest verification for staff, Hub, parent and delivery. Newly issued TEST PDFs omit bank details and instruct the reader not to pay. Earlier documents can still show payment instructions.
* D5–D7 follow the [operator procedure](w2-dec-6-operations.md#access-and-setup) for billing migrations 0035 and 0036, stable account bindings, source recovery, value dates and register refresh. The owner selected the bank value date in Europe/Riga for TEST allocation. Accountant review still needs to settle recognition, historical exceptions and whether reports must be preserved as immutable snapshots. A linked CSV download checks for changed contents. A standalone export uses its own database snapshot.

## Evidence and gaps

| Stage | Implemented and checked locally | Remaining work or decision |
| --- | --- | --- |
| D0 | Baseline inspected, W2 scope and earlier worktrees preserved. The plan records owner approval to proceed with v0.4. | Retrieve the full v0.4 contract. The tracked F0 file is an earlier proposal. Confirm deviations and accountant decisions. |
| D1 | Separate immutable invoice rows, sequence locks, transactional audit, native-only controls and database hold. | Recheck the [reported staging controls](#release-evidence-rechecked-on-27-december-2026), current external closure and durable reopening procedure with the operator. |
| D2 | Single and batch TEST writer, stale selection and duplicate protections, provider-history exclusion, stored PDF and independent delayed due dates. Local staff-confirmed catch-up covers up to 12 consecutive months with separate invoices. | Verify the approved series and collision handling. Validate live templates and the catch-up cutoff. Validate [local upfront issuance](local-billing.md#annual-payments) separately before activation. Preflight estimates remain advisory. |
| D3 | [Owner accepted local invoice delivery](#invoice-delivery-acceptance) on 23 December. Private staff and parent retrieval, original PDF plus portal link, verified recipients and delivery history are available. | Approve live delivery and privacy policy, relay configuration, acknowledgment records and any resend workflow. Closing an unknown attempt cannot resend. |
| D4 | Local linked credits, voids and termination selection use allocation history, staff confirmation and recorded discontinuation. TEST retains synthetic evidence. | Review the [local procedure](local-billing.md#invoice-corrections) on DEV. Confirm tax documents, numbering, refund exceptions and who may authorize them. |
| D5 | Manual and imported receipts, allocation, reversal, consent, duplicate protection and discrepancy review. | Verify opening state, live source identities and roles. No automatic financial allocation. |
| D6 | TEST register, CSV and independent movement arithmetic. | Approve column meanings, recognition dates, corrections, as-of semantics and treatment of quarantines and advances. |
| D7 | Synthetic camt and FiDAViSta, retained encrypted originals, masking, access and overlapping imports. | Check actual overlapping exports under the approved procedure. Approve live mappings, key lifecycle and purge across backups. |
| D8 | Fenced web and worker, logical restore and separate base backup plus WAL experiment. PDF, original, table and file verification and persistent closure. | Validate actual deployment and backup systems, off-host tail coverage, external acknowledgment and approvals. No credential revocation or operational retirement performed. |
| D9 | Deterministic cycle, selected FIN examples, isolated upgrade, restart and restore. | Freeze the complete approved input set, resolve conflicting examples, review production-equivalent adapters and obtain independent formal acceptance. Formal F1 remains open. |
| D10 | Unattended monthly issuance remains deferred. The optional daily delivery job sends only existing invoices. | Separate design, acceptance and activation after the staff-run cycle. |

The Hub issuance preview and confirm routes in `apps/admin_hub/urls.py` require staff issue capability. Confirmation loads the signed selection, revalidates each row in `native_batch.confirm_batch` and delegates to `native_issuance.issue_native_invoice`. The latter locks the billing record and sequence, validates the preview, stores the PDF/hash and audit atomically. Django admin and direct staff views use the same domain path. Parent access requires an active owning account and an intact PDF. TEST also requires accepted delivery. Local invoices in the allowed series are available before email delivery, with additional ownership and verification checks for imported members. The optional django-q job delivers existing invoices only. D10 monthly issuance remains deferred.

## Decisions for the review meeting

Record answer, evidence, approver, date and scope for each row. Owner preferences below have no effect on live gates.

| Decision | Owner or operator action | Accountant or privacy action |
| --- | --- | --- |
| DEC-1 | Confirm the first issue date, first covered month, catch-up start, cutoff, reviewer and staff-run batch against the [1 January cutover](#release-evidence-rechecked-on-27-december-2026). | Confirm cutoff against obligations, collections and any invoices outside MMS. |
| DEC-2 | Preserve sibling tiers 0/50/75/100%, custom discounts, partial-year rules, explicit selection and no ordinary July or December. | The 28 December zero-value invoice decision supersedes the earlier no-zero example. Validate rounding residuals, partial-year and future cancellation treatment. |
| DEC-3 | Owner prefers configurable MMS record/sequence format. TEST-W2 uses a locked counter. | For the recorded series and opening number see the [cutover update](#release-evidence-rechecked-on-27-december-2026). Confirm unique scope, gaps, cancellation and credit treatment, due dates, EUR precision, seller/recipient and tax wording with the accountant. |
| DEC-4 | Block credits and voids on active allocations. Require verified zero-payment evidence and retain originals. Require explicit payment action and reversal reason. | Approve partial/full credits, voids, refunds, returned transfers and overpayment liability. Define evidence and responsible roles. |
| DEC-5 | Operator completes bounded inventory below. Owner confirms manual records outside MMS. No Invoice Ninja financial migration planned. | Sign opening balances and all cutoff exceptions. FIN-14 needs separate scope if an exception exists. |
| DEC-6 | Swedbank, direct transfer, manual staff consent and allocation. Verify BankRef stability and assign source and register roles. | Approve live format, overlap identity, reconciliation frequency, register and quarantine reporting. Confirm six-month original retention and operational deletion across recovery copies. |
| DEC-7 | Name issue, send, close, bank detail, original and export roles. Review verified email, attachment and authenticated link. | Validate child ID and transfer-purpose exposure, restricted access, retention, attachments, wrong-address handling and unknown-send review. |
| DEC-8 | Owner selected a [four-hour financial recovery point](decisions.md#d02-financial-recovery-point). Name operator, independent reviewer and incident lead. Demonstrate [recovery and contingency](w2-recovery.md#dec-8-proposal-for-approval). | Review the target with the operator. Confirm completeness checks, evidence for missing activity, reconciliation responsibility and exception authority. Keep unresolved gaps on hold. |

## Accountant sample pack

Run `scripts/w2_rehearse.sh` and open only the private `samples/` directory printed under the run root. It contains four **non-payable TEST** PDFs and `financial-register.csv`. New sample PDFs omit payment instructions and carry the TEST-NEMAKSĀT warning. Compare the club's real seller details inside the approved private review process. Keep raw exports, IDs, bank files and mail outside Git and review notes.

| Example | Check |
| --- | --- |
| TEST-W2-0001 | April €100 issued 9 May, due 10 May. A linked €20 credit on 20 May leaves €80. Verify the PDF stays unchanged and the CSV has a negative credit. A linked event is the current evidence, with no separate legal credit PDF. |
| TEST-W2-0002–0004 | May €100, €80 and €0. Confirm presentation, zero treatment and discount basis. €30 allocated to each positive May invoice leaves €70 and €50. A €10 mistake and its reversal net to zero. A selected unissued June €100 installment is cancelled without issuing. |
| Register | €280 issued less €20 credit and €60 net allocations gives €200 outstanding. €160 received less €60 gives €100 unallocated. Keep unapplied money separate from discounts and income. |
| Due dates | Under the current fixed-tenth rule a 10 January issue for January is due 10 February. A delayed 11 June issue is due 10 July. Excluded coverage months can still be due months. |
| Rounding and tax | Compare €100 split into three cent-precision amounts and verify the residual cent and total. Check the revised Latvian wording for monthly and annual membership fees against the accountant’s confirmed treatment. Review other services separately. |
| Excess or refund | In FIN-07 €255 received against €250 leaves €5 unapplied. Require staff evidence before any advance, credit or separately executed refund. Reversing an allocation does not return cash. |

For a Swedbank overlap, obtain two independently generated overlapping exports in restricted custody. Compare source account, currency, direction, booking/value dates, reference stability, purpose and duplicate amounts. Require one receipt per stable identity, conflicting/missing references quarantined, no automatic allocation, and equal opening plus movements and closing totals. Record only counts and signed exceptions. Never infer CSV archive-code equivalence.

## DEC-5 operator-only read-only inventory

The owner authorized a bounded read-only check on 11 December. Operator access, target and evidence format are unconfirmed. **No production connection was made.** Agree the specific database, authorized operator, window, approved aggregate fields, small-cell suppression and evidence recipients first. Use an existing read-only role and operator-managed service definition, no password in arguments. Confirm the deployment revision and installed tables before the second block. Stop if schema differs. Never inspect credentials, raw queues, invoices, transactions, parties or archived provider records.

```sql
BEGIN READ ONLY;
SET LOCAL statement_timeout = '5s';
SELECT current_setting('server_version_num');
SELECT app, count(*), max(name) FROM django_migrations
 WHERE app IN ('billing','agreements','members','core','django_q')
 GROUP BY app ORDER BY app;
SELECT to_regclass('billing_billingrecord'), to_regclass('billing_billinginvoice'),
       to_regclass('django_q_schedule'), to_regclass('django_q_ormq');
ROLLBACK;
```

Compare the migration list internally with the release graph. Report only version, applied counts and missing migration names. In an approved matching schema run the following and the [schedule count query](w2-legacy-fence.md#operator-procedure-before-any-authorized-cutover).

```sql
BEGIN READ ONLY;
SET LOCAL statement_timeout = '5s';
SELECT count(*) AS confirmed, count(*) FILTER (WHERE a.state='signed'
 AND a.is_current AND a.member_id=b.member_id AND m.status='active') AS signed_active_candidates,
 count(*) FILTER (WHERE b.external_status <> '') AS provider_marked
 FROM billing_billingrecord b LEFT JOIN agreements_agreement a ON a.id=b.agreement_id
 JOIN members_member m ON m.id=b.member_id WHERE b.status='confirmed';
SELECT count(*) AS obligations,
 count(*) FILTER (WHERE external_invoice_id <> '' OR external_status <> ''
 OR sent_at IS NOT NULL) AS marked,
 count(*) FILTER (WHERE cancelled_at IS NOT NULL) AS cancelled
 FROM billing_billinginvoice;
ROLLBACK;
```

These counts cannot establish final eligibility. Operator separately attests matching web/worker releases, disabled conflicting jobs, provider configuration presence/absence, backup and recovery coverage and egress state. No environment dumps. Resolve current agreement, duplicates, unknown activity and manual cutoff exceptions under separate financial review.

## First live cycle gates

1. **F0** Retrieve and reconcile the recorded scope with accountant policy and frozen fixtures. Owner authorization to develop is recorded. Complete independent review of the final contract.
2. **F1** After the remaining engineering work, repeat the complete approved synthetic suite and disaster rehearsal. Obtain explicit owner acceptance of the evidence. A successful LAN functional walkthrough does not close F1.
3. **F2** Match DEC-5 inventory, reviewed image, tested migration and restore, privacy, credentials, no-provider network controls, least privilege and opening totals. Obtain separate deployment and activation decisions. Keep issuance and delivery disabled on deployment.
4. Only under separate live authority, have two reviewers compare selected agreements, billing months, totals, zero invoices and exceptions before staff confirmation. Reconcile assigned numbers and stored hashes before enabling delivery. Review each ambiguous outcome without resend.
5. Import approved bank evidence, resolve duplicates, quarantine, unapplied amounts and corrections. Compare movements, bank receipts and closing balances independently. Pause on unexplained differences.
6. **F3** Owner and accountant sign off the reconciled live period and archive the approval record. No unattended billing activation until a successful staff-run live cycle and separate DEC-9 authorization.
