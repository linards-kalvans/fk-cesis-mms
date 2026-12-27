# Native billing readiness and review record

## Release evidence rechecked on 27 December 2026

The [infrastructure cutover record](https://github.com/linards-kalvans/fk-cesis/blob/3bc2f4f3858fca230daba6eca7b2ec9a39fbc8aa/docs/native-billing-cutover.md#L1-L31) reports DEV and production deployment on 23 December. Production 0.788 was **staged**, with operations, issuance, manual delivery and scheduled delivery off. The owner selected `FKC` starting at `FKC-0001` and a 1 January 2027 cutover. The first number was unallocated at that check. DEV uses `DEV-INV`. This updates the earlier opening-number question and handoff below. Verify the current historical register, external activity, counter and collision risk before first use. Never seed or reset the counter. Escalate a conflict.

See [revisions, CI and operational gaps](acceptance/m0-architecture-review.md#release-evidence-and-correction-to-finding-5). The [27 December local annual billing candidate](w2-native-billing-delivery-plan.md) is separate from the staged release. Confirm current controls, the actual relay and delivery logs, and tested consistent recovery. The operator report and date do not close F0–F2 or authorise live activity. Retain the [first live cycle gates](#first-live-cycle-gates).

### Terms to reconcile before first issuance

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
| D2 | Single and batch TEST writer, stale selection and duplicate protections, provider-history exclusion, stored PDF and independent delayed due dates. Local staff-confirmed catch-up covers up to 12 consecutive months with separate invoices. | Confirm the legal issue point, approved series and collision handling. Validate live templates and the catch-up cutoff. Validate [local upfront issuance](local-billing.md#annual-payments) separately before activation. Preflight estimates remain advisory. |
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
| DEC-2 | Preserve sibling tiers 0/50/75/100%, custom discounts, partial-year rules, explicit selection and no ordinary July or December. | Validate zero invoices and sending, rounding residuals, partial-year and future cancellation treatment. Resolve the old no-zero example. |
| DEC-3 | Owner prefers configurable MMS record/sequence format. TEST-W2 uses a locked counter. | For the recorded series and opening number see the [cutover update](#release-evidence-rechecked-on-27-december-2026). Confirm unique scope, gaps, cancellation and credit treatment, issue point, due dates, EUR precision, seller/recipient and tax wording with the accountant. |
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
| Rounding and tax | Compare €100 split into three cent-precision amounts and verify the residual cent and total. Confirm exact Latvian wording for membership fees described by the owner as outside VAT and treatment of other services. |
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
