# Product and engineering decisions

This register records decisions that still govern work and decisions required for the platform transition. The business rules describe current behaviour. The roadmap identifies the next work. [Business rules](business-rules.md) · [Roadmap](roadmap.md)

An implementation, a scoped acceptance result, a deployed revision and live authority are separate records. Read the approval statement against its original scope. [Delivery history](changelog.md) · [W2 readiness](w2-readiness.md)

## Decisions in effect

On 23 December 2026 the owner approved the current local invoice contents, intentional activation defaults and imported-address delivery exception. Retain the current guardian access policy and use Zoho logs to investigate delivery discrepancies. See the [production review decisions and remaining checks](w2-readiness.md#owner-production-review-on-23-december-2026).

| Area | Decision and reason | Source |
| --- | --- | --- |
| Product experience | Keep the parent workflow Latvian and usable on phones. Staff approve applications and manage members through the Admin Hub and Django admin. The server-rendered Django monolith keeps the product and its operating model small. | [Architecture](architecture.md) · [Historical milestones](archive/milestones-2026-12-23.md) |
| Family identity | Reuse the canonical guardian for verified parent access. Ownership is checked when viewing or changing records. Payer recognition supports reconciliation and grants no guardian relationship or portal access. | [Business rules](business-rules.md) · [Reconciliation intelligence](w2-reconciliation-intelligence.md) |
| Documents and OCR | Keep identity documents private, audit sensitive staff access and let parents correct OCR results. Process OCR in the background so a provider problem does not prevent manual completion. | [Audit guide](audit-log.md) · [Historical milestones](archive/milestones-2026-12-23.md) |
| Agreement documents | Default new agreements to local PDF generation and honour the backend chosen for existing agreements. Preserve signed records and historical DocuSeal evidence. The programme treats DocuSeal migration as complete and preserves regression coverage and operational safeguards. | [Local PDFs](local-agreement-pdfs.md) · [Legacy agreement archive](legacy-agreement-archive.md) · [DocuSeal offline mode](docuseal-offline-mode.md) |
| January invoicing · 28 December 2026 | The owner brought automatic rollover into the January application scope. Keep the opening series fixed and use the Riga issuance year so historical obligations preserve their coverage. The child ID is required in both approved PDF positions. Keep allocation manual and preserve signed agreements. | [W2 decisions and restrictions](w2-readiness.md#january-application-candidate) |
| Native receivables | Use MMS for the staff-run local billing workflow without a required Invoice Ninja runtime. Preserve issued snapshots and corrections, require staff confirmation for financial writes and keep legacy operations fenced. The owner confirmed Invoice Ninja was never used in production. Provider compatibility code and historical evidence remain. | [Local billing](local-billing.md) · [W2 decision and evidence record](w2-native-billing-delivery-plan.md) · [Legacy runtime fence](w2-legacy-fence.md) |
| Local season renewal · 29 December 2026 | Let staff confirm a reviewed season in bulk. Keep agreement status separate so staff can approve a specific pending agreement for billing with a reason while signature collection continues. Use existing calendar-year pricing and keep issuance and delivery separate. [Procedure](local-billing.md#season-renewal) |
| Individual discounts · 23 December 2026 | Enter new discounts as percentages and store each approved reduction against its covered month. This preserves imported schedules, sibling calculations and issued documents while allowing staff to grant time-limited reductions. Confirmation locks and rechecks the full selection. | [Individual discounts](local-billing.md#individual-discounts) |
| Planning before activation | Owner confirmed on 23 December 2026 that authorised staff may import existing members and prepare billing records while issuance and delivery remain on hold. This allows preparation before the first invoice. A financial pause or recovery hold also blocks planning. | [Initial deployment settings](local-billing.md) · [Billing controls](../apps/billing/controls.py) |
| Issuance and delivery scope | 27 December 2026 supersedes the earlier exclusion for local billing. Honour the registration choice with one invoice for the agreed season total or individual monthly charges. Preserve coverage and discount history to prevent double billing. TEST stays monthly. Optional scheduled delivery operates on already-issued invoices. Staff review uncertain delivery outcomes. D10 unattended issuance and live sending require separate decisions. | [Local billing](local-billing.md) · [W2 readiness](w2-readiness.md) |
| Reconciliation | DEC-6 adopts Swedbank Latvia FiDAViSta 1.01 for the club, staff-confirmed allocations and permissioned exports and original statement access. Keep technical quarantine separate from unclear payer intent, and require explicit consent for payer associations. Six-month original retention is the owner decision. Verify purge, backup and actual export handling before activation. | [DEC-6 operations](w2-dec-6-operations.md) · [W2 readiness](w2-readiness.md) |
| Existing members | Staff can import existing members without historical balances and attest to external agreements and invoice recipients. Confirm a later registration match, preserve billing history and replace the external agreement only after a new MMS agreement is signed. A parent verifies email before portal access. | [Existing-member workflow](local-billing.md#existing-members-with-signed-external-agreements) |
| Deployment ownership | The application repository builds and publishes the image. The infrastructure repository owns runtime configuration, deployment and operational secrets. Track release evidence separately from activation. | [Deployment ownership](deployment.md) · [Runtime contract](runtime-contract.md) |

## Platform programme decisions

D01–D07 below refer to the productisation programme. W2 uses its own DEC identifiers. The target is a managed youth sports club platform with FK Cēsis as its first club and compatibility reference. One maintained release with isolated instances per club is the [approved architecture](#m0-architecture-approval). [Programme v0.2](superpowers/specs/2026-12-10-club-mms-productisation-programme-v0.2.md) · [Platform scope](superpowers/plans/2026-12-23-documentation-and-platform-scope.md)

The initial M0 interview covered **81 questions** on 27 December 2026. Q01–Q81 identify the answers in interview order, grouped below by decision area. Each choice sets a design requirement. See the [agent handoff](superpowers/plans/2026-12-27-second-club-handoff.md#decision-packet-for-m0) for the remaining evidence and approvals. No implementation, live access or deployment follows from this interview.

| ID | Owner decisions | Next review |
| --- | --- | --- |
| D01 · Organisation configuration | [Operator and staff responsibilities](#d01-configuration-ownership), [mail branding](#d01-queued-email-branding), [portal address changes](#d01-queued-portal-links), [drafts](#d01-registration-drafts), [sibling discounts](#d01-sibling-discounts) and [plan exclusions](#d01-billing-months). | Maintainers agree the versioned interface and shared examples before implementation. |
| D02 · Financial cutover | [Monthly deadlines](#d02-monthly-payment-deadlines) and [financial recovery target](#d02-financial-recovery-point). | Owner, operator and accountant reconcile terms and evidence through [W2 readiness](w2-readiness.md#first-live-cycle-gates). |
| D03 · Deployment isolation | [Host ownership and environments](#d03-environments-and-host-ownership), [hybrid hosting](#d03-hybrid-hosting), [PostgreSQL per club](#d03-database-isolation), [recovery point](#d03-routine-data-recovery-point), [backup history](#d03-backup-history), [weekly tests](#d03-weekly-restore-tests), [alerts](#d03-backup-alerts) and [restoration time](#d03-service-restoration-time). | Infrastructure validates placement and provisional budgets against measurements. Owner and reviewer assess isolation and recovery. |
| D04 · Document providers | [Template approval](#d04-agreement-templates), [pending PDFs](#d04-pending-agreement-pdfs), [signed originals](#d04-signed-agreement-recovery-point) and [OCR opt-in](#d04-ocr-per-club). | MMS verifies compatibility. Owner reviews provider changes and any new signing need. |
| D05 · Privacy and security | [Retention](#d05-data-retention), [IDs](#d05-identity-document-collection), [staff roles](#d05-standard-staff-roles), [portraits](#d05-child-portraits), [medical permits](#d05-medical-permits), [deactivation](#d05-parent-account-deactivation), [routine support](#d05-routine-support-access) and [emergencies](#d05-emergency-access). | Owner obtains technical and professional review of collection, access, retention, recovery, controller and processor obligations and incident procedures before external data. |
| D06 · Pilot and service terms | [Outage notices](#d06-service-outage-notices), [exports](#d06-full-club-data-exports), [subscription end](#d06-access-when-a-subscription-ends), [decommissioning](#d06-club-decommissioning) and [archive access](#d06-former-club-archives). | Owner uses pilot interviews and measured workload to decide features, pricing, support and service commitments. |
| D07 · FK Cēsis adoption | [In-place migration](#d07-in-place-migration). | MMS and infrastructure prepare A10 after authorisation. Production adoption needs separate owner approval after W2 activation and a successful rehearsal. |

## M0 architecture approval

**28 December 2026 · Approved by the project owner.** The approval covers the [second-club architecture](superpowers/specs/2026-12-27-second-club-architecture.md) reviewed against MMS `488412c`, including the [environment and ownership constraints](#d03-environments-and-host-ownership) below. This supplements Q01–Q81 and the 27 December repository decision.

- **D01** — Versioned operator-managed configuration, transactional activation and preservation of historical business records.
- **D03** — Independent deployments, ownership-aware placement, per-instance isolation, backup and recovery. Capacity limits remain provisional until measured.
- **D07** — In-place adoption design and populated synthetic rehearsal with interruption, rollback and recovery checks.

The approval covers design only. Maintainers still need to agree interface details. [W2 F2 readiness](w2-readiness.md#first-live-cycle-gates) and explicit implementation permission precede M1. Host use, deployment, live financial activity and customer onboarding require separate authority. Production adoption also requires W2 activation, successful A10 and owner approval of the execution and recovery plan.

## M0 repository structure

**Approved by the project owner on 27 December 2026.** Keep two MMS repositories and use a shared monitoring and backup service.

| Component | Responsibility |
| --- | --- |
| `fk-cesis-mms` | Application, image and application checks |
| `fk-cesis` | Deployment configuration, provisioning and rollout |
| `vps-monitoring` | Shared monitoring and backup service for MMS and other workloads |

This keeps application releases separate from infrastructure changes and lets other workloads reuse the same monitoring and backup service. See the [alternatives considered](superpowers/specs/2026-12-27-second-club-architecture.md#repository-alternatives).

The approval covers repository responsibilities only. The infrastructure and MMS maintainers still need to agree the interfaces, isolation model and recovery procedure under D01 and D03. Use [A08](acceptance/second-club.md#a08-lifecycle-drill) to check whether onboarding requires changes to shared service code. Implementation, deployment, FK Cēsis adoption and live billing retain their separate approval requirements.

## D01 configuration ownership

**Q01 · 27 December 2026 · The owner selected B, infrastructure only.** An infrastructure operator applies every change to club settings, including the display name, logo and contact details. Club administrators request changes through the operator. MMS validates and uses the configuration. The Hub and Django admin provide no club settings editor in this design.

This keeps one route for configuration changes. Even routine updates require operator time. This supersedes the earlier proposal for club administrators to edit settings after onboarding. [A05](acceptance/second-club.md#checks-and-failure-cases) now verifies an operator update, denied staff changes and unchanged historical documents.

**Q02 · 27 December 2026 · The owner selected A for membership fee plans.** These are business records. Authorised club staff continue to manage seasonal fees, installment schedules and excluded months in MMS under the [existing permissions and financial safeguards](../apps/billing/admin.py). This preserves the current workflow. Infrastructure updates must leave plans, confirmed schedules and issued documents intact. Plan maintenance grants no additional issuance or delivery rights. See the [standard staff roles](#d05-standard-staff-roles) for the approved defaults.

**Q03 · 27 December 2026 · The owner selected A for training groups.** Authorised club staff continue to create, rename, deactivate and merge groups and assign members in MMS. This lets clubs organise training without operator intervention. Preserve the [existing permissions](../apps/members/admin.py), including the delete permission required for a merge. Infrastructure updates must preserve groups and member assignments.

The [bootstrap contract](organisation-configuration.md#proposed-bootstrap-contract) illustrates the approved design. Its implementation still requires review.

## D01 queued email branding

**Q51 · 27 December 2026 · The owner selected A.** A queued email keeps the club name and logo in effect when the message was prepared, including on an authorised retry. This preserves the prepared message across a branding change. Newly prepared emails use the active branding. Previously sent emails and issued PDFs stay unchanged.

This decision covers presentation only. Check the recipient, approved sender and links, delivery permissions and applicable account restrictions at send time. Preserve [registration holds for inactive parents](#d05-registration-emails-for-inactive-parents) and [invoice delivery safeguards](local-billing.md#invoice-email). A branding update triggers no send or retry. Verify with captured mail in [A01 and A07](acceptance/second-club.md#domain-checks-and-existing-coverage).

## D01 queued portal links

**Q52 · 27 December 2026 · The owner selected A.** When a club changes its portal address, automatically build ordinary portal links in queued emails with that club’s current verified address at send time. This keeps the intended page reachable even when the previous address has been retired. Keep the [original email branding](#d01-queued-email-branding).

Use the same club and destination for [registration pages](../apps/registrations/services.py) and [invoice downloads](../apps/billing/native_delivery.py). Preserve delivery checks and access restrictions. A change of address triggers no resend. This rule excludes [sign-in links and codes](../apps/accounts/services.py) and leaves previously sent messages unchanged. Verify the transition with captured mail in [A01 and A07](acceptance/second-club.md#domain-checks-and-existing-coverage).

## D01 previously sent portal links

**Q55 · 27 December 2026 · The owner selected A.** While the operator retains verified control of the former domain, redirect ordinary portal links in previously sent emails to the same club’s new [sign-in page](../apps/accounts/urls.py). This gives parents a way back to the portal from old application and invoice emails. After signing in, they can find the record in the portal.

Use a fixed destination without carrying over the original path, record identifiers or query parameters. Exclude [sign-in links](#d01-sign-in-links-after-a-portal-address-change) and verification requests. The old address serves no private content. Remove the redirect before relinquishing control or reassigning the domain. Check this alongside [queued email links](#d01-queued-portal-links) in [A01 and A06](acceptance/second-club.md#domain-checks-and-existing-coverage).

## D01 sign-in links after a portal address change

**Q53 · 27 December 2026 · The owner selected A.** When a club activates a new portal address, invalidate all outstanding sign-in links for that club. Parents must request a fresh link at the new address. This avoids relying on the old domain for sign-in. A branding change alone leaves the links valid under their usual rules.

Cover [existing accounts and first-time parents](../apps/accounts/services.py), including links issued but still awaiting delivery. Do not send, redirect or automatically replace an invalidated link. Preserve single use, expiry, account checks and rate limits for fresh requests. The [ordinary portal link rule](#d01-queued-portal-links) cannot make an old sign-in link valid again. Verify [A01 and A06](acceptance/second-club.md#domain-checks-and-existing-coverage) before rollout.

## D01 sessions and codes after a portal address change

**Q54 · 27 December 2026 · The owner selected A.** Activating a different verified portal address immediately signs out all parents and staff of that club on every device and invalidates all pending one-time verification codes. Everyone signs in afresh at the new address. This gives the club one clear point at which previous access ends.

Include idle sessions, the staff Hub, Django admin and both [code validation and submission](../apps/accounts/views.py). Reinstating a former address cannot revive an old session or code. A branding change or reapplying the same address leaves current access intact. Other clubs are unaffected. Verify the transition in [A01, A05 and A06](acceptance/second-club.md#domain-checks-and-existing-coverage).

## D01 registration drafts

**Q11 · 27 December 2026 · The owner selected B, latest rules.** Every unfinished registration draft must satisfy the club’s current requirements when submitted, regardless of when the guardian started it. This keeps submission requirements consistent across new and existing drafts.

Show changes when a guardian resumes a draft. Recheck the active rules on submission, including a form opened before the change. Preserve still-valid answers, explain any missing requirements and allow completion without restarting. Keep prior acknowledgements tied to the exact notice shown. A prior acknowledgement cannot establish acceptance of unseen wording.

Verify the transition in [A02](acceptance/second-club.md#domain-checks-and-existing-coverage). This decision does not change completed submissions, signed documents or record retention.

## D01 sibling discounts

**Q12 · 27 December 2026 · The owner selected A.** Each club specifies its sibling discount tiers during onboarding. The infrastructure operator applies the approved rates in that club’s billing profile. This allows different family policies without requiring a source change per club.

Preserve FK Cēsis’s [existing tiers](../apps/billing/services.py) of 0%, 50%, 75% and 100%. Both [club administration and invoicing](#d05-standard-staff-roles) cover fee plans and [individual reductions](local-billing.md#individual-discounts). Neither workflow grants permission to change club-wide tiers. [A03](acceptance/second-club.md#domain-checks-and-existing-coverage) covers the proposed variation.

**Q50 · 27 December 2026 · The owner selected A for later changes to sibling discounts.** Revised rates take effect from the club’s next season. This keeps the same rates for families joining at different times during the current season. Use the membership plan’s season to select rates for new schedules, [imports and renewals](../apps/billing/external_members.py), including renewals prepared in advance. Preserve all confirmed schedules, recorded individual reductions and issued invoices.

## D01 billing months

**Q13 · 27 December 2026 · The owner selected A, membership plans only.** Authorised club staff set excluded billing months independently for each plan. An empty exclusion list permits year-round coverage. There are no mandatory club-wide or platform-wide exclusions in the target design. This allows different schedules within the same club.

Today [native issuance](../apps/billing/native_issuance.py) and [existing-member import](../apps/billing/external_members.py) still enforce July and December. For FK Cēsis adoption, preserve those exclusions and any additional plan exclusions where they apply today. Review conflicts against existing obligations before migration. Never add, remove or move confirmed charges as a side effect. This choice concerns covered months only. See the [separate monthly deadline decision](#d02-monthly-payment-deadlines).

## D02 monthly payment deadlines

**Q14 · 27 December 2026 · The owner selected A with a configurable due day.** For an ordinary monthly invoice issued before the deadline, use the configured day of the covered month. For example, a January invoice issued on 5 January is due on 15 January if the configured day is 15.

**Q15 · 27 December 2026 · The owner selected A for the configuration level.** Authorised club staff set one recurring due day per membership plan, without individual month overrides. This keeps payment dates alongside the plan’s fee and installment schedule.

**Q16 · 27 December 2026 · The owner selected A for late monthly invoices.** If the covered month’s deadline is on or before the actual issue date, use the first occurrence of the plan’s due day strictly after issuance. This preserves the existing roll-forward rule. A January charge on a plan due on the 15th is due on 15 February whether issued on 15 January, 18 January or 5 February. A month excluded from fee coverage can still contain a payment deadline.

**Q17 · 27 December 2026 · The owner selected A for short months.** If the configured day does not exist in a month, use that month’s last calendar day. Calculate each candidate deadline from the original plan day before checking whether it falls strictly after issuance. A plan set to 31 therefore uses 28 or 29 February and returns to 31 March. This follows the existing schedule calculation.

**Q18 · 27 December 2026 · The owner selected A for existing FK Cēsis plans.** Preserve day 10 for monthly invoices on migration unless a different deadline is explicitly approved for that plan. This keeps the current [native issuance](../apps/billing/native_issuance.py) behaviour. The [plan field](../apps/billing/models.py) `MembershipPlan.payment_due_day` defaults to 20 and already drives [schedule generation](../apps/billing/services.py). A stored value alone cannot authorise changing the effective deadline. Preserve confirmed schedules and any approved exceptions on repeated adoption.

This migration rule applies to existing FK Cēsis plans only. Reconcile agreement wording, existing and external contracts and effective dates through [W2 readiness](w2-readiness.md#terms-to-reconcile-before-first-issuance). Upfront invoices remain a separate case. Preserve issued invoices and signed originals. This design decision grants no live authority.

## D02 financial recovery point

**Q08 · 27 December 2026 · The owner selected C, up to four hours of financial data loss per club.** The recovery point objective covers issued invoices, receipts, allocations, corrections and delivery records. It matches the routine data target and accepts more manual reconciliation after a failure. It supersedes the zero-loss proposal as the owner’s preferred target.

The operator and accountant still need to review feasibility, independent evidence and the contingency for missing records under [W2 DEC-8](w2-recovery.md#dec-8-proposal-for-approval). A recovery point within four hours can still omit a numbered invoice or a completed payment. Reconcile the entire gap before resumption. Keep billing closed if event, original PDF or delivery evidence remains incomplete. This records a design choice only. It grants no live authority.

## D03 environments and host ownership

**28 December 2026 · Owner clarification and approval.** FK Cēsis currently has DEV and PROD instances on different hosts. Keep DEV and PROD hosts separate. A club can have multiple instances. A host may serve multiple instances only within its ownership, environment, isolation and capacity limits. This protects club-owned resources and keeps product development available independently of customer deployments.

| Environment or host | Placement rule |
| --- | --- |
| Generic DEV | Maintain at least one permanent environment for development, automated tests and synthetic multi-club acceptance. Confirm the current DEV host’s ownership and permitted use before assigning shared workloads. |
| Club-specific DEV | Optional, provisioned on demand for authorised configuration, migration rehearsals and acceptance. Keep it independent of the club’s PROD instance. |
| FK Cēsis PROD | FK Cēsis owns this VPS. Reserve it exclusively for FK Cēsis production. Never place another club or a shared-host rehearsal there. |
| Future commercial PROD | Prefer a VPS owned by the MMS service owner for paying clubs. Apply the hybrid policy below on eligible hosts. A dedicated service-owner or customer-owned host may be agreed separately. No purchase or placement is authorised here. |

Infrastructure must check ownership and permitted workloads before mutation. Verify the [placement scenarios](acceptance/second-club.md#a08-lifecycle-drill) before accepting the design in operation.

## D03 hybrid hosting

**Q04 · 27 December 2026 · The owner selected C.** Use a shared VPS by default within the [eligible commercial hosts](#d03-environments-and-host-ownership). Offer a dedicated VPS for larger clubs or clubs with specific requirements. Each club keeps its own application, database, files, credentials and independently restorable backups in either arrangement.

Sharing keeps routine hosting costs down. A dedicated VPS can limit the impact of high resource use or a host outage on other clubs. Infrastructure should propose placement criteria based on measured load, isolation requirements and recovery needs. Record why each placement fits and reassess if those conditions change.

The [shared-host rehearsal](acceptance/second-club.md#a08-lifecycle-drill) remains part of W4. This policy sets no capacity limit, price or service guarantee. Individual placements, changes to FK Cēsis and deployment still require their own review.

## D03 database isolation

**Q05 · 27 December 2026 · The owner selected A, one PostgreSQL container per club on a shared VPS.** Each club has its own PostgreSQL instance, persistent data volume, database and credentials. This supersedes the earlier option of separate databases in a single PostgreSQL container.

This lets operators maintain and restore one club independently at the cost of more memory per host. A host failure can still affect all clubs on it. Infrastructure should measure resource use and demonstrate in [A08](acceptance/second-club.md#a08-lifecycle-drill) that restarting and restoring B leaves A available and its data intact. The decision grants no authority to alter existing deployments.

## D03 routine data recovery point

**Q06 · 27 December 2026 · The owner selected B, up to four hours of lost routine updates per club.** This recovery point objective (RPO) covers ordinary membership and training group changes. It replaces the initial 24-hour proposal, limiting how much work staff might have to repeat.

The backup operator should demonstrate in [A08](acceptance/second-club.md#a08-lifecycle-drill) that the latest recoverable state is at most four hours old at the time of failure. Backup frequency alone cannot establish that result. See the separate [financial](#d02-financial-recovery-point) and [signed agreement](#d04-signed-agreement-recovery-point) targets. The time to restore service is also separate. This is a design target pending verification.

## D03 backup history

**Q62 · 27 December 2026 · The owner selected A.** Retain 7 daily, 4 weekly and 6 monthly encrypted backup snapshots per club by default. This matches the shared backup service’s local retention counts. Its current source groups snapshots by host, so the operator must verify that each club has independently recoverable history in each tier. Deployed settings and per-club coverage remain unverified.

These counts describe retained history. Continue to verify the [four-hour recovery point](#d03-routine-data-recovery-point) separately. Rehearse tier rotation and recovery in [A08](acceptance/second-club.md#a08-lifecycle-drill). Apply the [current retention rules on restore](#d05-data-retention). This decision authorises no live scheduling or snapshot deletion.

## D03 weekly restore tests

**Q63 · 27 December 2026 · The owner selected A.** Run an automated restore test for every club each week. Restore a backup in isolation and check database integrity, document availability and basic application functionality. This can reveal missing files or an unusable backup even when the most recent backup job succeeded.

Monitor backup freshness and failures continuously. Record the outcome and duration for each club and flag failed or missed tests. Keep the restored environment isolated from live traffic, workers and external services. Use [A08](acceptance/second-club.md#a08-lifecycle-drill) to rehearse these checks. A weekly test cannot establish the [four-hour recovery point](#d03-routine-data-recovery-point) or the full [24-hour restoration time](#d03-service-restoration-time) on its own. Live scheduling and access to real backups need separate approval.

## D03 backup alerts

**Q64 · 27 December 2026 · The owner selected A.** Send automated alerts for failed, missing or stale backups and failed or missed weekly restore tests only to the infrastructure operator. The operator investigates each failure. Club representatives receive no automatic backup alerts, including when a recovery target is missed.

Keep alerts specific to the affected club and omit personal data, documents and secrets. Verify recipients using [A08](acceptance/second-club.md#a08-lifecycle-drill). See [confirmed service outages](#d06-service-outage-notices) for club notices. Privacy incident procedures remain under D05. This decision changes no live notification routing.

**Q65 · 27 December 2026 · The owner selected A for a verified backup older than four hours.** Record the missed [recovery target](#d03-routine-data-recovery-point) and alert the infrastructure operator. Continue normally permitted work on the running instance, including financial operations. This preserves availability while the operator investigates, with the risk of losing more than four hours of changes if the system fails.

Backup age alone triggers no financial pause or read-only mode. Neither an alert nor a fresh backup clears [existing financial or recovery holds](../apps/billing/controls.py). The [restore and resumption procedure](w2-recovery.md#restore-and-post-backup-reconciliation) still applies after an actual failure.

## D03 service restoration time

**Q07 · 27 December 2026 · The owner selected A, restore service within 24 hours.** Measure elapsed time from the outage until the affected club can safely resume normal operations. This internal recovery time objective (RTO) replaces the proposed 4–8 hours and allows more time for operator-led recovery.

Verify the full interval in [A08](acceptance/second-club.md#a08-lifecycle-drill), including detection, restoration, checks and authorised resumption. A missed target must never trigger automatic reopening. The [four-hour routine data loss limit](#d03-routine-data-recovery-point) remains unchanged. Financial recovery still needs [separate DEC-8 review](w2-recovery.md#dec-8-proposal-for-approval). No service guarantee or live approval follows from this target.

## D04 agreement templates

**Q19 · 27 December 2026 · The owner selected B.** Each club has its own independently maintained agreement template and version history. This allows different wording, obligations and layouts without tying one club’s revisions to another’s.

**Q20 · 27 December 2026 · The owner selected A for template preparation.** Each club supplies its agreement wording in Word or PDF. The operator converts it into a versioned HTML/CSS template for the existing MMS PDF renderer. This keeps onboarding compatible with the current renderer without adding automatic DOCX or PDF conversion to MMS.

**Q29 · 27 December 2026 · The owner selected A for template approval.** An authorised representative of the club must approve a sample PDF with fictional member details for every template version, including layout-only changes. This lets the club check how its wording and fields appear in the final document. A changed version needs a new sample and approval.

**Q32 · 27 December 2026 · The owner selected A for recording approval.** Initially the club representative approves the exact sample by email. Before activation, the infrastructure operator verifies the representative’s authority and records the club, template version, reviewed sample, approver, approval date and a reference to the email. Retain the approval history for each version. This keeps onboarding manual and leaves an Admin Hub approval workflow outside the initial scope.

The infrastructure operator activates the approved version for that club. Keep a common application image and PDF generation service. A missing or mismatched template must stop generation. Never substitute another club’s template. Preserve each agreement’s original backend and all generated and signed documents. [A02 and A05](acceptance/second-club.md#domain-checks-and-existing-coverage) check independent updates.

## D04 pending agreement PDFs

**Q30 · 27 December 2026 · The owner selected C.** Once the operator activates a [club-approved template](#d04-agreement-templates), use it for that club’s new and pending local agreement PDFs, including failed jobs when retried. This replaces the earlier proposal to keep the original version for pending jobs. Approval by itself leaves the active version unchanged.

An agreement PDF already saved as ready before activation stays unchanged, even if unsigned. Preserve signed originals and legacy backends. For unfinished work, keep the agreement number, signing path and captured family data. Record the change of template and verify the new rendering inputs. A worker using the previous version must never publish after activation.

**Q31 · 27 December 2026 · The owner selected A for missing information.** Activate the approved template even if a pending agreement lacks a newly required field. Pause only the affected agreements and flag the missing fields for authorised staff to resolve. Other agreements can proceed immediately. Revalidate each affected agreement against the active template before generating its PDF. Keep previously captured values intact and never publish an incomplete PDF.

The [current worker](../apps/agreements/document_tasks.py) checks the version and assets captured at the original request. The new rule is a design decision for M1. Test pending jobs, failed retries and concurrent publication in [A02, A05 and A07](acceptance/second-club.md#domain-checks-and-existing-coverage).

## D04 signed agreement recovery point

**Q09 · 27 December 2026 · The owner selected C, up to four hours of signed agreement data loss per club.** This aligns the recovery point with the other data categories. Recent signed uploads may be absent from the restored state.

In [A08](acceptance/second-club.md#a08-lifecycle-drill), check that the database and private files cover the same point. Identify later uploads from independent evidence. Verify any recovered original against its agreement and signing history. Record missing or mismatched originals as unresolved for staff review. A generated PDF cannot replace a signed original. The target is pending a recovery drill and changes no live storage or retention settings.

## D04 OCR per club

**Q22 · 27 December 2026 · The owner selected A.** New clubs start with OCR disabled. The infrastructure operator may enable it for a club after provider and privacy review. Permitting an [identity upload](#d05-identity-document-collection) does not by itself authorise automated processing. A club can collect a required ID while parents enter details manually.

Preserve the existing FK Cēsis workflow. Parents can correct extracted values and finish registration manually if OCR is off or fails. Verify [A02 and A07](acceptance/second-club.md#domain-checks-and-existing-coverage) with fake providers. This decision grants no live provider approval.

## D05 data retention

**Q56 · 27 December 2026 · The owner selected B.** Start each club with a standard retention policy by record type. Allow approved exceptions for a specific club and record type. This gives clubs a common starting point while accommodating a documented need without changing another club’s policy.

**Q57 · 27 December 2026 · The owner selected A for retention exceptions.** An authorised representative of the affected club and the MMS service owner must both approve the same exception before the infrastructure operator applies it. Joint approval confirms that both parties agree on the affected records and the proposed retention period. Either approval alone leaves the current policy in place.

Record both approvals against the same club, record type, period, reason, effective date and policy version. Keep the standard rule for every unaffected category. Exact periods for identity documents, medical permits, agreements, financial records and other data still require professional review. Include backup expiry, restoration and club closure in [A08 and A09](acceptance/second-club.md#a09-retention-and-club-closure).

**Q58 · 27 December 2026 · The owner selected B for changes to retention periods.** When a revised policy takes effect, apply it to all existing and future records covered by that rule. Calculate each deadline from the original event that starts retention for that record type. This keeps the same rule for records collected before and after the change. Identify records already past their revised deadline at activation. A longer period does not recreate deleted records.

**Q59 · 27 December 2026 · The owner selected A for records that expire when a retention period is shortened.** Block access immediately when the revised policy takes effect. At the next nightly cleanup, automatically delete records still eligible under the active policy. No further operator confirmation is required for the batch. Recheck eligibility before deletion and keep expired records inaccessible if cleanup fails.

**Q60 · 27 December 2026 · The owner selected A for cleanup frequency.** Run retention cleanup nightly for every record type. Access ends at expiry even if the next run is hours away. This aligns cleanup with the [existing audit schedule](audit-log.md#retention) and supersedes the proposed hourly cleanup of original bank statements. Keep recovery checks before reopening access, independently of the nightly schedule.

**Q61 · 27 December 2026 · The owner selected A for backup expiry.** Encrypted backups expire on their own approved schedule. A backup may contain records that have since expired in the active system. This keeps recovery points intact until the backup expires. During an isolated restore, verify the original checkpoint, apply the club’s current approved retention rules and remove expired records from the restored copy before reopening access. Verify removal and keep access closed if any check fails. The [default backup history](#d03-backup-history) is agreed. Review actual expiry and deletion deadlines across copies before activation.

Preserve existing FK Cēsis decisions, including [six calendar months for original bank statements](w2-dec-6-operations.md#retention-and-recovery). These design decisions change no live retention periods or schedules and authorise no live deletion.

## D05 identity document collection

**Q21 · 27 December 2026 · The owner selected A.** The infrastructure operator sets guardian and child identity document collection independently for each club. Each type may be required, optional or disabled. New clubs start with both disabled. Document the purpose for each type before enabling collection, including optional uploads. This lets clubs avoid collecting documents they do not need.

FK Cēsis retains its [current requirements](../apps/registrations/services.py) for both identity documents. The decision concerns identity uploads only. It leaves portrait and medical document rules, retention, access grants and OCR provider approval separate. Verify all modes in [A02 and A06](acceptance/second-club.md#domain-checks-and-existing-coverage) with synthetic data before external use.

## D05 staff access to identity documents

**Q23 · 27 December 2026 · The owner selected C.** Retain [FK Cēsis’s staff access rule](../apps/documents/services.py) for all clubs. Every authenticated staff member of a club can preview and download that club’s available guardian and child identity documents. No separate document permission or registration review role is required. [Audit each preview and download](../apps/documents/views.py).

This keeps staff administration simple. Granting staff status also gives people who only handle training or finance access to identity files. Include that consequence in the privacy review before onboarding an external club. Medical permits, changes to records, exports and access to other clubs remain outside this decision. Verify the boundary in [A06](acceptance/second-club.md#domain-checks-and-existing-coverage). No live grants change.

## D05 staff account administration

**Q33 · 27 December 2026 · The owner selected A for the initial rollout.** Clubs request staff account and permission changes from the infrastructure operator. Only the operator creates or deactivates staff accounts, reactivates them, and grants or removes permissions, including administrator and financial access. Club administrators cannot delegate access or change their own grants.

This gives clubs one contact for access changes and makes them dependent on operator availability when staff leave. Every staff grant carries [identity document access](#d05-staff-access-to-identity-documents). Preserve separate [billing permissions](local-billing.md) and existing audit history. Test operator actions and denied club requests in [A05 and A06](acceptance/second-club.md#domain-checks-and-existing-coverage). This design decision changes no live accounts or grants.

**Q34 · 27 December 2026 · The owner selected A for staff permissions.** Start with predefined roles. The infrastructure operator may adjust specific permissions for an individual staff account without changing the role for everyone else. This makes onboarding repeatable while accommodating different divisions of work across clubs.

Keep the [all-staff ID access rule](#d05-staff-access-to-identity-documents) and the separate checks for [invoicing](local-billing.md) and [bank operations](w2-dec-6-operations.md#access-and-setup). Record each exception and verify the resulting access in [A05 and A06](acceptance/second-club.md#domain-checks-and-existing-coverage).

## D05 standard staff roles

**Q35 · 27 December 2026 · The owner selected A.** The infrastructure operator may assign multiple roles to one person within a club. This lets small clubs combine duties and larger clubs separate invoicing from payment reconciliation.

| Default access before individual exceptions | Club administration | Invoicing | Payment reconciliation |
| --- | --- | --- | --- |
| Manage registration, membership and agreements | Yes | No | No |
| Import existing members from CSV | Yes | No | No |
| Preview and download identity documents | Yes | Yes | Yes |
| Manage membership fee plans and individual discounts | Yes | Yes | No |
| Issue and correct eligible invoices | Yes | Yes | No |
| Email issued invoices manually and review delivery attempts | Yes | Yes | No |
| Import bank statements and access retained originals | Yes | No | Yes |
| View full payer account numbers in the Hub | Yes | No | Yes |
| Record manual receipts and classify eligible receipts | Yes | No | Yes |
| Allocate payments to invoices | Yes | No | Yes |
| Reverse payment allocations | Yes | No | Yes |
| View the financial register | Yes | No | Yes |
| Export the financial register as CSV | Yes | No | Yes |
| Approve [routine support access and individual support corrections](#d05-routine-support-access) | Yes | No | No |
| Prepare a full club data export | No | No | No |
| Manage staff permissions or infrastructure | No | No | No |

**Q49 · 27 December 2026 · The owner selected B for existing-member imports.** Only club administration includes `members.import_external_members` by default. Importers create member records and billing schedules and confirm signed external agreements and invoice recipients. These checks belong with the staff who manage membership and agreements. Combining the two finance roles grants no import access.

Preserve the [existing import workflow](local-billing.md#existing-members-with-signed-external-agreements), including review, explicit confirmation and rollback of a failed batch. Keep issuance and delivery permissions separate. Importing members issues no invoices and sends no email. No live grants change.

**Q36 · 27 December 2026 · The owner selected C for membership fee plans.** Both club administration and invoicing can independently create and edit [membership fee plans](#d01-configuration-ownership), including fees, installment schedules, excluded months and recurring monthly due days. This lets either team maintain the plan. Payment reconciliation alone grants no plan editing rights. Keep financial holds and existing safeguards for confirmed schedules and issued invoices.

**Q37 · 27 December 2026 · The owner selected C for individual discounts.** Both club administration and invoicing can independently apply, revise and revoke [individual discounts](local-billing.md#individual-discounts) on eligible unissued charges. Either team can implement an approved reduction. Keep approval references, reasons, audit history and financial holds. Payment reconciliation alone grants no discount rights. Only the operator can change [club-wide sibling tiers](#d01-sibling-discounts). Issued invoices remain subject to the separate [correction rules](local-billing.md#invoice-corrections).

**Q38 · 27 December 2026 · The owner selected C for issued invoice corrections.** Include the dedicated `billing.correct_local_invoice` permission by default in both club administration and invoicing. Each team can credit or void eligible invoices independently. Payment reconciliation alone grants no correction rights.

Preserve the [existing correction procedure](local-billing.md#invoice-corrections), including payment and delivery checks, staff confirmation, reason, audit history and financial holds. Each adjustment links to the original invoice and preserves its number and PDF. This determines role defaults only. Live grants and [W2 operating approval](w2-readiness.md#first-live-cycle-gates) remain separate.

**Q39 · 27 December 2026 · The owner selected C for invoice issuance.** Include `billing.issue_native_invoice` by default in both club administration and invoicing. Either team can [issue eligible invoices](local-billing.md#issuance-and-reconciliation) individually or in batches. Payment reconciliation alone grants no issuance rights.

Issuance makes the numbered local invoice available to its authorised guardian in the portal. Keep [email delivery](local-billing.md#invoice-email) and scheduling separate. Preserve staff confirmation, financial holds and [live activation gates](w2-readiness.md#first-live-cycle-gates). No live grants or settings change.

**Q40 · 27 December 2026 · The owner selected C for manual invoice email.** Include `billing.email_local_invoice` by default in both club administration and invoicing. Either team can preview and confirm [manual delivery](local-billing.md#invoice-email) of eligible issued invoices individually or in batches. Payment reconciliation alone grants no sending rights.

Retain the recipient, document, duplicate prevention and audit checks. Sending and reviewing uncertain delivery attempts use separate permissions. This decision enables no live email or automatic delivery and assigns no scheduling account.

**Q41 · 27 December 2026 · The owner selected C for invoice delivery review.** Include `billing.recover_local_invoice_delivery` by default in both club administration and invoicing. Each team can investigate and close eligible failed or uncertain [local delivery attempts](local-billing.md#invoice-email). Payment reconciliation alone grants no closure rights.

Closure records the reviewer’s action and preserves the original outcome and audit history. It sends no email and supplies no evidence of delivery. Keep the recovery permission distinct from the sending permission so the operator can adjust either independently. Separate approval still applies to live operations.

**Q42 · 27 December 2026 · The owner selected C for bank statement imports.** Both club administration and payment reconciliation include `billing.import_native_statement` and `billing.retain_native_statement` by default. Either team can preview and confirm imports and access the club’s retained original statements. Invoicing alone grants neither permission.

The [existing import rules](w2-dec-6-operations.md#access-and-setup) require both permissions. Original downloads contain the full XML. Preserve access auditing, retention, expiry and duplicate prevention. Keep unmasked account display in the Hub, payment allocation and financial register export as separate permissions. This decision authorises no live imports or changes to retention.

**Q43 · 27 December 2026 · The owner selected C for payer account visibility.** Club administration and payment reconciliation can see full payer account numbers on authorised Admin Hub screens by default. Invoicing alone grants no such access. This lets both teams check statement details in the Hub. Keep the [existing masking and access checks](w2-dec-6-operations.md#inspecting-payment-details) for anyone without the required permissions.

The current `billing.view_native_statement_bank_details` permission also displays configured club accounts on the [statement import page](../apps/admin_hub/statement_import_views.py). Account for this shared permission in the role mapping. This decision covers payer display only. It changes no live grants, original downloads, retention or exports.

**Q44 · 27 December 2026 · The owner selected C for payment allocation.** Club administration and payment reconciliation each include `billing.allocate_native_payment_receipt` by default. Either team can confirm an allocation against eligible invoices. Invoicing alone grants no allocation rights.

Keep [matching suggestions](w2-reconciliation-intelligence.md) advisory. Only explicit staff confirmation changes balances. Preserve the audit trail and duplicate prevention. [Manual receipt entry and allocation reversals](../apps/billing/native_reconciliation.py) require separate permissions. This decision changes no live grants.

**Q45 · 27 December 2026 · The owner selected C for payment allocation reversals.** Club administration and payment reconciliation each include `billing.reverse_native_payment_allocation` by default so either team can correct a mistaken allocation. Invoicing alone grants no reversal rights.

Keep the [reversal permission](../apps/billing/native_reconciliation.py) independent of allocation and manual receipt entry. Require a reason and explicit confirmation. Preserve the original allocation and link one audited reversal to it. Restore the corresponding invoice balance and unallocated receipt amount without refunding or reallocating funds. Verify these outcomes in [A04 and A06](acceptance/second-club.md#domain-checks-and-existing-coverage).

**Q46 · 27 December 2026 · The owner selected C for manual payment entry.** Club administration and payment reconciliation each include `billing.record_native_payment_receipt` by default so either team can record a verified payment without a statement upload. Invoicing alone grants no receipt entry rights.

This permission also covers [classifying eligible receipts](../apps/billing/receipt_classification.py) as other income and undoing that classification. With the required bank import permissions, it allows staff to [link or record a receipt for an eligible quarantined entry](../apps/billing/quarantine_review.py). Preserve source and reference checks, explicit verification of possible bank overlaps, audit evidence and financial holds. Recording a receipt leaves allocation to a separate staff action. No live grants change.

**Q47 · 27 December 2026 · The owner selected C for viewing the financial register.** Club administration and payment reconciliation each include `billing.view_native_financial_register` by default so either team can check totals and balances. Invoicing alone cannot open the register.

The [register page](../apps/admin_hub/register_views.py) is read-only. Keep CSV export independent. Viewing the register alone grants no download rights. Preserve the [existing register gate](w2-dec-6-operations.md#access-and-setup) and check access on every request. This decision changes no live permissions.

**Q48 · 27 December 2026 · The owner selected C for financial register CSV exports.** Club administration and payment reconciliation each include `billing.export_native_financial_register` by default so either team can download the movements and balances it reviews. Invoicing alone cannot export.

Check export permission independently of register viewing. Preserve the [redacted CSV format](../apps/billing/native_financial_register.py) and [audit each download](../apps/admin_hub/register_views.py) before releasing the file. If the audit fails, withhold the CSV. No live grants change.

Infrastructure and staff account administration remain with the operator. [Individual exceptions](#d05-staff-account-administration) still apply. Map each role to existing permissions before implementation. Preserve separate checks for sensitive financial actions and the [all-staff ID access rule](#d05-staff-access-to-identity-documents). Test each role alone, combined assignments and removal in [A05 and A06](acceptance/second-club.md#domain-checks-and-existing-coverage).

## D05 child portraits

**Q24 · 27 December 2026 · The owner selected A.** The infrastructure operator sets child portrait collection independently for each club. Portraits may be required, optional or disabled. New clubs start with portraits disabled. FK Cēsis keeps its [existing portrait requirement](../apps/registrations/services.py).

A club can request a photo for player identification without requiring ID uploads. Keep portraits outside [OCR processing](../apps/integrations/ocr.py). Check all three settings in [A02](acceptance/second-club.md#domain-checks-and-existing-coverage), including direct uploads and drafts. This decision covers registration only.

## D05 medical permits

**Q25 · 27 December 2026 · The owner selected B.** The infrastructure operator switches the entire [medical permit workflow](../apps/documents/medical_permits.py) on or off for each club. FK Cēsis keeps it on. This reuses the existing workflow without adding a separate confirmation-only mode.

When enabled, keep uploads, replacement, review, staff confirmation of club-held permits and expiry tracking together. Preserve the [medical file access checks](../apps/registrations/views.py) and auditing. Disabling the workflow does not authorise deletion of existing records. Verify both states in [A02 and A06](acceptance/second-club.md#domain-checks-and-existing-coverage).

**Q26 · 27 December 2026 · The owner selected A for the default.** New clubs start with medical permits disabled. The infrastructure operator enables the workflow when the club confirms its need. This avoids collecting medical files for clubs that manage permits elsewhere. Apply the default only when provisioning a new club. Preserve FK Cēsis and each club’s explicit choice on subsequent updates.

## D05 parent account deactivation

**Q27 · 27 December 2026 · The owner selected A.** Deactivating a parent account immediately revokes all its portal sessions across devices. Block sign-in and protected requests while inactive. After reactivation, require fresh authentication. No earlier session can resume. Retain the family’s records and history.

The [registration lookup](../apps/registrations/views.py) and [invoice download](../apps/billing/native_views.py) currently check account activity differently. A single rule prevents access through an old session even if that session stays idle until reactivation. Verify [A01 and A06](acceptance/second-club.md#domain-checks-and-existing-coverage) before rollout. See the separate [registration email decision](#d05-registration-emails-for-inactive-parents).

## D05 registration emails for inactive parents

**Q28 · 27 December 2026 · The owner selected A.** Suspend registration emails to deactivated parent accounts. Flag each withheld approval, rejection or correction request for authorised staff to review. These messages can contain a child’s details and links to a portal the parent can no longer use.

Check the linked account immediately before sending. Keep the application decision and prior communication history intact. Reactivation alone must not send withheld messages. This rule covers [registration review emails](../apps/registrations/services.py). [Invoice delivery](local-billing.md) keeps its separate safeguards. Verify [A06 and A07](acceptance/second-club.md#domain-checks-and-existing-coverage) with captured mail.

## D05 routine support access

**Q78 · 27 December 2026 · The owner selected A.** The infrastructure operator needs the club’s explicit approval for each routine support case before accessing live club records. Limit access to the approved club, case, scope and time window. Audit every access. Stop access when the approval expires or is withdrawn. A new case requires fresh approval.

This lets the club control when troubleshooting exposes family or billing information. Managing [club settings](#d01-configuration-ownership) or [staff accounts](#d05-staff-account-administration) gives no standing authority to inspect live records. [Emergency access](#d05-emergency-access), [full exports](#d06-full-club-data-exports) and [archive retrieval](#d06-former-club-archives) follow separate procedures. Verify the boundary in [A05 and A06](acceptance/second-club.md#domain-checks-and-existing-coverage). This decision grants no live access.

**Q79 · 27 December 2026 · The owner selected B for support corrections.** Approved routine support access is read-only by default. Before the operator changes a live record, the club must explicitly approve that specific correction separately. This lets the club review the proposed change after diagnosis. Approval covers one correction within the active case and expires with it.

Audit each correction against both approvals. Preserve existing permissions, validation and [financial safeguards](local-billing.md#invoice-corrections). A support approval cannot lift a recovery hold or authorise rewriting issued or signed records.

**Q80 · 27 December 2026 · The owner selected B for support approvers.** Any active staff member with the [Club Administration role](#d05-standard-staff-roles) in the affected club can approve the case and, separately, each correction. This lets administrators handle support without waiting for a designated representative. Verify the approver’s role and club at each approval and record who approved what and when.

Neither finance role, even in combination with the other, grants this authority. Club Administration alone gives no authority to approve a retention exception or request a full club export.

## D05 emergency access

**Q81 · 27 December 2026 · The owner selected A.** During a critical outage or data corruption incident, the infrastructure operator may access the affected club’s live records without waiting for prior club approval when necessary for recovery. This allows recovery to start when administrators are unreachable. Limit access to the incident, audit every access and notify the affected club afterwards, including when service stayed online.

End emergency access when the recovery need ends. [Routine support and corrections](#d05-routine-support-access) still require their own approvals. An initial [outage notice](#d06-service-outage-notices) alone cannot confirm what the operator accessed. Keep privacy incident procedures separate.

Emergency access cannot lift [financial or recovery holds](w2-recovery.md), authorise resumption, or bypass reconciliation and release checks. Verify [A08](acceptance/second-club.md#a08-lifecycle-drill) with synthetic data. This policy decision grants no live access today.

## D06 service outage notices

**Q66 · 27 December 2026 · The owner selected A.** For a confirmed service outage, notify only the designated contact of each affected club. This gives each club one point of contact for coordinating its response. Staff roles and parent accounts receive no general outage broadcast. The [infrastructure operator](#d01-configuration-ownership) maintains the contact designated by each club.

**Q67 · 27 December 2026 · The owner selected A for delivery.** The infrastructure operator sends each confirmed outage notice manually. Keep the designated contact details available to the operator through a protected channel independent of the affected MMS instance. This lets the operator reach the club while its portal and workers are offline. Monitoring sends no automatic club notices.

[Backup and restore test alerts](#d03-backup-alerts) still go only to the operator. A backup failure alone does not establish a service outage. Handle privacy incidents separately under D05. Verify recipient selection in [A08](acceptance/second-club.md#a08-lifecycle-drill) using synthetic contacts. This decision sends no notifications.

## D06 full club data exports

**Q68 · 27 December 2026 · The owner selected A.** The infrastructure operator prepares a full club data export only after verifying a request from an authorised representative of that club. This gives the operator a chance to confirm who is requesting the data and which club it belongs to before gathering sensitive records. No staff role provides self-service full exports.

**Q69 · 27 December 2026 · The owner selected C for export contents.** Include structured club records only by default. Keep the relationships between members, agreements, invoices and payments so the receiving system can use those records. Include documents only when the verified request explicitly identifies the files or categories wanted. This limits unnecessary copies of sensitive files during migration.

The default excludes agreement and invoice PDFs, signed originals, identity scans, portraits, medical permits and original bank statements. Apply [retention rules](#d05-data-retention) and check authority for each requested category. A request for one category leaves all others excluded.

**Q70 · 27 December 2026 · The owner selected C for structured export formats.** Provide both CSV and JSON in each full club export. CSV supports spreadsheet review and JSON supports migration. Use the same records, identifiers, relationships and amounts in both formats. The same document exclusions apply to both.

**Q71 · 27 December 2026 · The owner selected A for export delivery.** The infrastructure operator delivers the package by encrypted file transfer outside MMS. Verify the authorised recipient and destination before release. This lets a club receive its export after portal access ends without reopening any accounts. Record the transfer outcome without exposing private data or access credentials.

Keep [member](../apps/members/admin.py), [registration](../apps/registrations/admin.py) and [financial register](#d05-standard-staff-roles) CSV permissions separate. Being the [outage contact](#d06-service-outage-notices) alone confers no export authority. An export request authorises neither club closure nor data deletion. Rehearse [A09](acceptance/second-club.md#a09-retention-and-club-closure) with synthetic data. This decision authorises no real export or transfer.

## D06 access when a subscription ends

**Q72 · 27 December 2026 · The owner selected A.** End all club staff and parent access on the agreed subscription end date, with no read-only grace period. Close existing sessions, including idle devices, and block new sign-ins, outstanding sign-in links, verification codes and direct access to private files. This gives the club a clear cutoff across the parent portal, staff Hub and Django admin.

**Q77 · 27 December 2026 · The owner selected A for pending email.** Stop all unsent club email immediately at the subscription cutoff. This includes queued registration notices, sign-in messages, scheduled invoice deliveries, remaining batch items and retries, even when authorised earlier. Parents should receive no new messages directing them to a closed portal.

Preserve [delivery evidence](local-billing.md#invoice-email) for messages already submitted to the mail provider. Record any later outcome without resending. A provider may still deliver a message submitted before the cutoff. [Retention and backups](#d05-data-retention) and verified [export transfers](#d06-full-club-data-exports) continue independently.

**Q73 · 27 December 2026 · The owner selected A for final export requests.** An authorised club representative has 30 days after the agreed subscription end date to request a final [full club export](#d06-full-club-data-exports). Use the date the operator receives the request to check the deadline. The operator may finish verification and encrypted delivery later. This gives the club time to request its records without extending portal access.

The request window does not extend [record retention](#d05-data-retention). Include only records still available under the applicable rules. Neither ending access nor reaching the request deadline authorises destruction of the instance. Rehearse the cutoff for one club in [A09](acceptance/second-club.md#a09-retention-and-club-closure) while the other remains available.

## D06 club decommissioning

**Q74 · 27 December 2026 · The owner selected A.** After the [30-day export request window](#d06-access-when-a-subscription-ends) closes, the infrastructure operator reviews the club’s outstanding requests and [retention requirements](#d05-data-retention). Resolve all timely export requests and confirm how retained records and backups will be protected through expiry. Only then may the operator manually start decommissioning. A calendar deadline alone cannot start it.

This review protects a club whose final export is still pending. Record the operator, instance, checks and outcome. Keep portal access closed and preserve shared services and other clubs’ data. Rehearse [A09](acceptance/second-club.md#a09-retention-and-club-closure) on disposable resources. This decision authorises no live shutdown or deletion.

## D06 former club archives

**Q75 · 27 December 2026 · The owner selected A.** During decommissioning, preserve only records that still require retention in a dedicated encrypted archive for each former club. This allows retirement of the club’s application and database while protecting the remaining records.

Preserve each record’s original retention start event and applicable deadline. End access at expiry and delete eligible records during [nightly cleanup](#d05-data-retention), even after the club’s workers have stopped. Verify the archive before retiring the source. Keep [backup expiry](#d05-data-retention) independent. Archiving does not reopen the portal or extend the [final export window](#d06-access-when-a-subscription-ends). Rehearse this in [A09](acceptance/second-club.md#a09-retention-and-club-closure).

**Q76 · 27 December 2026 · The owner selected A for archive retrieval.** The MMS service owner approves each retrieval for a documented purpose. The infrastructure operator retrieves only the approved records from the specified former club’s archive. This limits access to the individual request. A previous approval cannot authorise another retrieval.

Check that each record is still within its retention period before release. Audit every retrieval with the approval reference, purpose, scope, operator, time and outcome. Keep record contents and credentials out of the audit. If approval or auditing is unavailable, release nothing. This decision grants no access to real records.

## D07 in-place migration

**Q10 · 27 December 2026 · The owner selected A for FK Cēsis.** Introduce the new configuration gradually on the existing deployment. Keep its database, identifiers, keys, storage and resource names. This avoids copying the live system to a parallel deployment and coordinating a switch between two potential writers.

MMS and infrastructure maintainers should rehearse the [in-place sequence](superpowers/specs/2026-12-27-second-club-architecture.md#adopting-fk-cēsis) on a populated synthetic instance. Record downtime, pre-change and post-change comparisons, interruption handling and the last safe rollback point. A failed rehearsal requires review. It grants no authority to switch to a parallel deployment.

This decision selects the approach only. Production adoption requires W2 activation, a successful [A10 rehearsal](acceptance/second-club.md#checks-and-failure-cases) and separate owner approval of the execution and recovery plan.

## Record a programme decision

See the [M0 architecture approval](#m0-architecture-approval) and [review evidence](acceptance/m0-architecture-review.md). Keep D02 financial authority in [W2 readiness](w2-readiness.md).

For each response update the status above and append a dated record with the following information.

| Record | Capture |
| --- | --- |
| Decision and status | D01–D07 ID, date, actual approver and their role, approved, rejected, deferred or superseded. |
| Scope | Club, environment, revision or proposal version, permitted work, explicit exclusions and conditions. |
| Rationale | Options considered, trade-offs, supporting evidence and consequences for existing records or operations. |
| Follow-up | Responsible person, next check and review trigger. Link any superseded decision, test result and separate deployment or live authorisation. |

Treat decisions to design, implement, operate a test instance, adopt FK Cēsis, activate financial functions and admit external clubs as separate scopes. Do not copy personal or operational secrets into a record.
