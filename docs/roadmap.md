# Club MMS roadmap

Updated 28 December 2026. [Delivered work](changelog.md) · [Decisions](decisions.md) · [Programme scope](superpowers/plans/2026-12-23-documentation-and-platform-scope.md)

## Now — W2 readiness and M1 preparation

**M0 architecture approved.** The [owner approval](decisions.md#m0-architecture-approval) covers D01, D03 and D07. Keep permanent generic DEV and optional club DEV separate from PROD. The FK Cēsis production VPS is exclusive to FK Cēsis. Apply the [placement policy](decisions.md#d03-environments-and-host-ownership) before considering commercial capacity.

Use the [handoff](superpowers/plans/2026-12-27-second-club-handoff.md) to agree interfaces, freeze synthetic fixtures and identify missing measurements. W7 security and privacy apply throughout. M1 implementation awaits F2 and explicit permission.

## Parallel work — FK Cēsis billing rollout

**W2 staff-run native billing is implemented.** Use the [local guide](local-billing.md) for behaviour and the [readiness record](w2-readiness.md#evidence-and-gaps) for open checks. Preserve the existing workflows as regression requirements. Keep accounting decisions, verification of the deployed environment, recovery rehearsal, explicit release approval and first live reconciliation on their own track. See [F0–F3](w2-readiness.md#first-live-cycle-gates). Daily delivery of existing invoices is distinct from D10 unattended monthly issuance, which remains deferred.

## Next — proposed milestones

| Stage | Work | Evidence to advance |
| --- | --- | --- |
| M1 · W1 + W4 | After F2 and explicit implementation permission, configure and provision a second club without changing source. | One image, two synthetic clubs. Different policies and branding. Prove isolation, idempotent provisioning and upgrade and restore of one club without affecting the other. Preserve old signed and issued documents. |
| M2 · W3 + W5 + W6 | Fill pilot-critical self-service gaps and prepare monitoring, incident response, onboarding, export and exit. | An unfamiliar club can operate independently. Demonstrate failure recovery, alerts and portable export. Obtain appropriate commercial, licence, privacy and accounting reviews. |
| M3 · W8 | Subject to approval, pilot with two external clubs while keeping FK Cēsis working. | Each completes a billing cycle. Measure errors, active support and onboarding time, resource costs and requests for customisation. |
| M4 · W8 | Decide whether to offer a standard managed service. | Owner reviews evidence, pricing, support and recovery commitments. Stop expansion if isolation, safety or maintenance targets fail. |

## Candidates awaiting prioritisation

### Invoice service description by membership plan

- [ ] **W2 follow-up requested 28 December 2026.** Let staff configure the service description printed on native invoices for each membership plan. Preserve the wording on previously issued invoices.

### Automatic allocation of overpayments

- [ ] **W2 follow-up requested 28 December 2026.** Automatically apply the unused portion of a receipt to the next eligible invoice. Keep [launch allocation manual](w2-readiness.md#release-evidence-rechecked-on-27-december-2026). Before implementation, agree how to identify the intended member or family and which invoice comes next. Obtain explicit approval for any exception to the [staff confirmation rule](decisions.md#d05-standard-staff-roles).

Verify that €10 left from a €60 payment against €50 reduces the next €50 balance to €40 exactly once. Cap allocation at the outstanding balance and preserve any remainder. Leave ambiguous matches for staff review. Respect financial holds, prevent duplicate allocation on retries or concurrent actions, and preserve audit and reversal history.

### Manual payment reminders

- [ ] **W2 follow-up requested 28 December 2026 · No deadline.** Allow staff to preview and send a reminder for an overdue invoice through MMS. Recheck reconciliation, the outstanding amount and recipient eligibility at confirmation. Block reminders for settled invoices or uncertain payment status. Record each reminder separately from initial delivery and prevent duplicate sends on replay.

### Annual invoice numbering

- [x] **W2 · Application accepted on 29 December 2026.** [Owner sign-off and QA evidence](acceptance/january-invoicing.md#owner-sign-off-on-29-december-2026) cover annual numbering, invoice PDF changes, agreement terms and payment reference matching.
- [ ] **W2 · Operations.** Verify production configuration and obtain operational approval for [opt-in rollover](local-billing.md#annual-invoice-numbering). Launch with [the configured 2027 series](w2-readiness.md#release-evidence-rechecked-on-27-december-2026) starting at `FKC-2027-0001`. Verify the deployed configuration before January 2028. Start the new series at `FKC-2028-0001` and preserve prior series and counters.

Select the series by actual issue date. Test a November charge issued in January and verify that it uses the new year’s series while retaining November coverage. Keep the ordinary December exclusion in force. Verify that concurrent issuance across year-end cannot duplicate a full invoice number. Preserve prior invoices, including voided numbers, and verify portal access, delivery history, corrections, reconciliation and register totals across series.

### Other candidates

Reassess unresolved items from the [previous backlog](archive/milestones-2026-12-23.md) against current evidence before scheduling. Examples include eParaksts verification, unfinished application handling, custom invoices, analytics validation and digest acceptance. Consider coach access and attendance only where a pilot shows a concrete need. Calendar, messaging, events, adult membership and federation integrations remain ideas. No dates or customer commitments are implied.

Programme IDs M0–M4 refer to the managed service. Older M1–M6 and P-series labels belong to the archived MVP plan.
