# Club MMS roadmap

Planning review of 27 December 2026. [Delivered work](changelog.md) · [Decisions](decisions.md) · [Programme scope](superpowers/plans/2026-12-23-documentation-and-platform-scope.md)

## Now — prepare the second club

Start with the [independent agent handoff](superpowers/plans/2026-12-27-second-club-handoff.md) for the decision packet, implementation sequence and verification commands. The owner [approved two MMS repositories and a shared monitoring and backup service](decisions.md#m0-repository-structure). Use the [review evidence](acceptance/m0-architecture-review.md) to resolve the remaining [design questions](superpowers/specs/2026-12-27-second-club-architecture.md).

**M0 · W1 and W4 discovery.** Start with the [organisation inventory and draft bootstrap example](organisation-configuration.md). The application and infrastructure maintainers should agree on these outputs before proposing implementation.

1. Map each club-specific value to product defaults, Latvian policy, club settings or operator configuration. Include branding in email and documents, registration requirements, billing identity, rounding, exclusions and discounts. Identify existing settings to reuse.
2. Agree a versioned configuration contract with validation, precedence, migration, ownership and effective dates. Apply [operator-only configuration](decisions.md#d01-configuration-ownership). Document how repeat provisioning preserves approved settings and business records. Keep secrets in operator custody.
3. Specify two synthetic profiles, an [in-place migration rehearsal for FK Cēsis](decisions.md#d07-in-place-migration), negative access tests and an independent restore of the second club. Define placement criteria under the [approved hybrid hosting policy](decisions.md#d03-hybrid-hosting). Present the remaining D01 and D03 choices and the D07 execution plan for owner review. Record unresolved policy and privacy decisions.

**W7 · Security and privacy** applies throughout. Minimise identity and medical data. Test role boundaries, audit access, recovery and isolation before pilot use.

## Parallel work — FK Cēsis billing rollout

**W2 staff-run native billing is implemented.** Use the [local guide](local-billing.md) for behaviour and the [readiness record](w2-readiness.md#evidence-and-gaps) for open checks. Preserve the existing workflows as regression requirements. Keep accounting decisions, verification of the deployed environment, recovery rehearsal, explicit release approval and first live reconciliation on their own track. See [F0–F3](w2-readiness.md#first-live-cycle-gates). Daily delivery of existing invoices is distinct from D10 unattended monthly issuance, which remains deferred.

## Next — proposed milestones

| Stage | Work | Evidence to advance |
| --- | --- | --- |
| M1 · W1 + W4 | After F2 and design approval, configure and provision a second club without changing source. | One image, two synthetic clubs. Different policies and branding. Prove isolation, idempotent provisioning and upgrade and restore of one club without affecting the other. Preserve old signed and issued documents. |
| M2 · W3 + W5 + W6 | Fill pilot-critical self-service gaps and prepare monitoring, incident response, onboarding, export and exit. | An unfamiliar club can operate independently. Demonstrate failure recovery, alerts and portable export. Obtain appropriate commercial, licence, privacy and accounting reviews. |
| M3 · W8 | Subject to approval, pilot with two external clubs while keeping FK Cēsis working. | Each completes a billing cycle. Measure errors, active support and onboarding time, resource costs and requests for customisation. |
| M4 · W8 | Decide whether to offer a standard managed service. | Owner reviews evidence, pricing, support and recovery commitments. Stop expansion if isolation, safety or maintenance targets fail. |

## Candidates awaiting prioritisation

### Annual invoice numbering

- [x] **W2 · Application accepted on 29 December 2026.** [Owner sign-off and QA evidence](acceptance/january-invoicing.md#owner-sign-off-on-29-december-2026) cover annual numbering, invoice PDF changes, agreement terms and payment reference matching.
- [ ] **W2 · Operations.** Verify production configuration and obtain operational approval for [opt-in rollover](local-billing.md#annual-invoice-numbering). Launch with [the configured 2027 series](w2-readiness.md#release-evidence-rechecked-on-27-december-2026) starting at `FKC-2027-0001`. Verify the deployed configuration before January 2028. Start the new series at `FKC-2028-0001` and preserve prior series and counters.

Select the series by actual issue date. Test a November charge issued in January and verify that it uses the new year’s series while retaining November coverage. Keep the ordinary December exclusion in force. Verify that concurrent issuance across year-end cannot duplicate a full invoice number. Preserve prior invoices, including voided numbers, and verify portal access, delivery history, corrections, reconciliation and register totals across series.

### Other candidates

Reassess unresolved items from the [previous backlog](archive/milestones-2026-12-23.md) against current evidence before scheduling. Examples include eParaksts verification, unfinished application handling, custom invoices, analytics validation and digest acceptance. Consider coach access and attendance only where a pilot shows a concrete need. Calendar, messaging, events, adult membership and federation integrations remain ideas. No dates or customer commitments are implied.

Programme IDs M0–M4 refer to the managed service. Older M1–M6 and P-series labels belong to the archived MVP plan.
