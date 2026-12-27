# Club MMS documentation and platform transition

**23 December 2026 · Scope plan.** The owner added generalisation to the documentation consolidation scope. The [productisation programme v0.2](../specs/2026-12-10-club-mms-productisation-programme-v0.2.md) is the parent proposal. Its targets and architecture require validation. This plan authorises no implementation, migration, production operations or commercial launch.

## Product direction

Build a managed membership administration service for small and medium-sized youth sports clubs, initially in Latvia. Keep FK Cēsis working as the first club and the compatibility reference. A second club should be onboarded by configuration alone. Keep administration, agreements, receivables and self-service central. Evaluate attendance or coaching tools against pilot needs. Keep payment custody, outsourced bookkeeping and bespoke club development outside the service.

The proposed architecture keeps one Django codebase and one immutable release image. Each club runs a separate web and worker instance with its own domain, database and role, secrets, private files, mail identity and independently restorable backups. Measure shared-host capacity and failure risks. Avoid customer forks, identity-based branches, shared-table tenancy, a new control plane or repository renames. Keep the existing deployment until adoption is separately approved.

## Consolidation deliverables

1. Inventory the original May vision, specifications, plans, root reports, prompts, operator guides and acceptance evidence. Label each current, proposed, superseded or historical. Preserve dates, decisions, approval limits and references to tested builds. Keep the [May product spec](../../archive/specs/2026-05-08-fk-cesis-mms-product-spec.md) as the historical baseline.
2. Rewrite the project entry point and create a docs index. Maintain a product overview, architecture, business rules, decision register, roadmap and changelog. Separate current behaviour from target design on every page. Use the [documentation index](../../README.md) for the current references and [roadmap](../../roadmap.md) for sequencing.
3. For each workflow, document who can act, the normal path, permission checks, failure and retry behaviour, record history and acceptance evidence. Cover parents, club staff and service operators separately. Explain the Admin Hub and Django admin, registration and import, medical and identity documents, agreements, billing, reconciliation and recovery.
4. Separate reusable product rules from Latvian policy, club settings and operator configuration. Produce a configuration inventory and FK Cēsis compatibility profile. Record source, owner, validation, precedence, default, effective date, affected records and migration behaviour. Keep credentials and real customer data out of examples.
5. Keep detailed release checks and runbooks in one authoritative place. Link from guides to [local billing](../../local-billing.md), [readiness](../../w2-readiness.md), [recovery](../../w2-recovery.md) and the [runtime contract](../../runtime-contract.md). Maintain one copy of the programme and link to it from infrastructure planning.
6. Archive completed plans, historical reports and obsolete handovers after extracting durable decisions. Preserve links used by tests, agents and acceptance kit generators. Check references, documentation contract tests and guide accuracy against source. Obtain independent review of financial, privacy and operational claims.

**Example for the inventory.** Trace the [existing member import](2026-12-23-existing-member-import.md) from the [Hub form](../../../templates/admin_hub/member_import.html) through [staff confirmation](../../../apps/members/external_import.py) to [billing](../../../apps/billing/external_members.py). Separate club branding and fee policy from access control and immutable invoice evidence. Include [club payment details](../../../apps/billing/club.py) and agreement templates. A later settings change must leave issued PDFs and signed documents intact.

## Consolidation record

The [index](../../README.md) now separates current product behaviour, guides, decisions, planned work and evidence. The [archive](../../archive/README.md) preserves the earlier milestone map and dated work. The [configuration inventory](../../organisation-configuration.md) and [acceptance matrix](../../acceptance/README.md) start M0. The proposed bootstrap format still needs joint review with infrastructure. No cross-club deployment has been demonstrated here.

## W2 implementation baseline

As of 23 December 2026, the staff-run [native billing workflow](../../local-billing.md) is implemented on dev. It includes individual and batch issuance, stored PDFs, guardian access, delivery, corrections, bank imports, reconciliation, the register and CSV export. Local billing mode blocks legacy Invoice Ninja operations. The 10 December programme predates this implementation.

Carry these capabilities into the platform as compatibility requirements. Use the [readiness record](../../w2-readiness.md#evidence-and-gaps) for remaining operational work and approvals. Scheduled delivery of issued invoices exists. Unattended monthly issuance (D10) is a separate deferred enhancement.

## Delivery sequence

| Gate | Work and responsibility | Evidence for proceeding |
| --- | --- | --- |
| F0–F2 · W2 release readiness | Verify the existing native billing implementation against the agreed launch scope. Infrastructure verifies the runtime can operate without Invoice Ninja. Complete only the W5 and W7 controls needed for safe billing. | Reconcile existing [W2 decisions](../../w2-native-billing-delivery-plan.md), inventory, accountant decisions, synthetic full-cycle rehearsal, independent review, recovery and explicit owner release decision. |
| F3 · W2 | Owner and accountant reconcile the first authorised live cycle and resolve exceptions. | Recorded totals and sign-off. After F2, platform work may overlap F3 if billing issues take priority. |
| M0 · W1 and W4 discovery | MMS and infrastructure agree the versioned, non-secret bootstrap contract, configuration ownership, isolation model and migration options. | Owner reviews D01–D07 and approves bounded implementation slices. Read-only discovery may start earlier if W2 is unaffected. |
| M1 · W1 and W4 | MMS provides validated organisation settings. The infrastructure repository provisions, updates and restores individual instances. | Run a synthetic FK Cēsis profile and fictional basketball club on the same release. Demonstrate distinct policies and branding, repeatable provisioning, isolation and unchanged first-club data after restoring the second. |
| M2 · W3, W5 and W6 | Close pilot-critical self-service gaps. Prove monitoring, alerts, staged rollout, recovery, onboarding, export, support and exit procedures. | An unfamiliar club admin completes routine work without operator database access. Rehearse provider failures, restore and offboarding. Review legal, accounting, licence and privacy requirements before external data. |
| M3–M4 · W8 | Owner runs two external pilots after approval, preserving FK Cēsis. | Each completes a billing cycle. Measure accuracy, support, incidents, resource cost and onboarding effort. Owner decides whether to scale. |

**W7 applies throughout.** Require least privilege, purpose-based collection of child data, redacted logs, negative access tests, recovery evidence and independent review. The application owns the [runtime interface](../../runtime-contract.md). The [infrastructure repository](../../deployment.md) owns deployment, inventory, secrets and backups. Under the [27 December D01 decision](../../decisions.md#d01-configuration-ownership), the infrastructure operator applies all club settings changes.

The 31 December 2026 readiness target for January 2027 invoicing is a planning target. Do not make platform work a precondition for billing. Existing feature acceptance and image publication do not establish F2 or F3. Keep legacy records accessible and provider removal separately controlled. Do not reopen DocuSeal replacement as a platform workstream.

## Decisions and acceptance

Preserve the programme identifiers in the decision register. Track D01 configuration, D02 financial cutover, D03 isolation and capacity, D04 document providers, D05 privacy and security, D06 pilot scope and terms, and D07 FK Cēsis adoption. Record owner, status, rationale, alternatives and evidence. Keep these distinct from W2-specific decision IDs.

Map A01–A10 from the parent programme to executable scenarios and named evidence. Reuse W2 evidence for A03, A04, A07 and A10 and identify gaps in coverage plus negative permissions, provider absence and restore. For M1 add A01, A02, A05, A06 and A08, including attempts to read another club’s documents and cross database boundaries. Rehearse A09 before external pilots. Use deterministic synthetic fixtures and isolated mail capture.

Treat zero per-club code changes, provisioning under 15 minutes, onboarding under two operator hours and average routine support under 15 minutes per club per month as pilot hypotheses. Measure incidents separately. Pricing, recovery guarantees and service levels remain open.

**First planning output:** M0 discovery for W1 and W4, starting with a classified inventory of club-specific assumptions and the proposed configuration contract. Track remaining W2 launch items separately. Start broader platform implementation only after F2 and approval of the relevant design.
