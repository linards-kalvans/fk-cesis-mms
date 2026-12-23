# Club MMS roadmap

Planning baseline of 23 December 2026. [Delivered work](changelog.md) · [Decisions](decisions.md) · [Programme scope](superpowers/plans/2026-12-23-documentation-and-platform-scope.md)

## Now — prepare the second club

**M0 · W1 and W4 discovery.** Start with the [organisation inventory and draft bootstrap example](organisation-configuration.md). The application and infrastructure maintainers should agree on these outputs before proposing implementation.

1. Map each club-specific value to product defaults, Latvian policy, club settings or operator configuration. Include branding in email and documents, registration requirements, billing identity, rounding, exclusions and discounts. Identify existing settings to reuse.
2. Agree a versioned configuration contract with validation, precedence, migration, ownership and effective dates. Document how repeat provisioning preserves authorised edits. Keep secrets in operator custody.
3. Specify two synthetic profiles, a migration rehearsal for FK Cēsis, negative access tests and an independent restore of the second club. Present D01, D03 and D07 for owner review. Record unresolved policy and privacy decisions.

**W7 · Security and privacy** applies throughout. Minimise identity and medical data. Test role boundaries, audit access, recovery and isolation before pilot use.

## Parallel work — FK Cēsis billing rollout

**W2 staff-run native billing is implemented.** Use the [local guide](local-billing.md) for behaviour and the [readiness record](w2-readiness.md#evidence-and-gaps) for open checks. Preserve the existing workflows as regression requirements. Keep accounting decisions, verification of the deployed environment, recovery rehearsal, explicit release approval and first live reconciliation on their own track. See [F0–F3](w2-readiness.md#first-live-cycle-gates). Daily delivery of existing invoices is distinct from D10 unattended monthly issuance, which remains deferred.

## Next — proposed milestones

| Stage | Work | Evidence to advance |
| --- | --- | --- |
| M1 · W1 + W4 | After F2 and design approval, configure and provision a second club without changing source. | One image, two synthetic clubs. Different policies and branding. Prove isolation, idempotent provisioning and upgrade or restore of one club without affecting the other. Preserve old signed and issued documents. |
| M2 · W3 + W5 + W6 | Fill pilot-critical self-service gaps and prepare monitoring, incident response, onboarding, export and exit. | An unfamiliar club can operate independently. Demonstrate failure recovery, alerts and portable export. Obtain appropriate commercial, licence, privacy and accounting reviews. |
| M3 · W8 | Subject to approval, pilot with two external clubs while keeping FK Cēsis working. | Each completes a billing cycle. Measure errors, active support and onboarding time, resource costs and requests for customisation. |
| M4 · W8 | Decide whether to offer a standard managed service. | Owner reviews evidence, pricing, support and recovery commitments. Stop expansion if isolation, safety or maintenance targets fail. |

## Candidates awaiting prioritisation

Reassess unresolved items from the [previous backlog](archive/milestones-2026-12-23.md) against current evidence before scheduling. Examples include eParaksts verification, unfinished application handling, custom invoices, analytics validation and digest acceptance. Consider coach access and attendance only where a pilot shows a concrete need. Calendar, messaging, events, adult membership and federation integrations remain ideas. No dates or customer commitments are implied.

Programme IDs M0–M4 refer to the managed service. Older M1–M6 and P-series labels belong to the archived MVP plan.
