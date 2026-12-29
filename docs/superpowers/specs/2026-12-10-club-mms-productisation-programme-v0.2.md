# Club MMS — Productisation programme

> Planning baseline from 10 December 2026. See the [current scope and sequencing](../plans/2026-12-23-documentation-and-platform-scope.md) before using the dated handover. Sections 7–9 describe the original proposed process and do not authorize execution.

**Version:** 0.2 · 10 December 2026
**Status:** Revised parent specification. W2 is the immediate delivery priority; detailed financial design and production release remain approval-gated.
**Scope:** `linards-kalvans/fk-cesis-mms` and `linards-kalvans/fk-cesis`.
**Owner:** Product owner / service operator.
**Audience:** Product owner, developer agents, infrastructure agents and independent reviewers.

## 0. Priority change and immediate objective

Owner decisions (10 December 2026): FK Cēsis plans to begin operational invoicing in January 2027 and has not started using Invoice Ninja for that purpose. Replace the Invoice Ninja dependency before the first live billing cycle. DocuSeal migration is considered complete by the owner; do not reopen it as a productisation workstream. Confirm residual runtime references only where necessary for deployment cleanup or regression safety.

**First milestone: FK Cēsis can operate its January 2027 billing cycle using MMS-native invoicing and reconciliation, with Invoice Ninja absent from the required runtime.** The target is readiness by 31 December 2026, or before the first actual January billing run if earlier preparation is needed. The precise first issuance date must be confirmed. This is a target, not a promise or justification for bypassing release gates.

W2 is first, before W1/W4 delivery. W7 applies throughout. Narrow application and infrastructure changes needed for W2 are part of W2, not an excuse to start a generic platform refactor. Existing production workflows must remain available. No live invoices, emails or payments may be generated during testing. The owner statement about non-use must be reconciled against any existing external identifiers, test records, real issued invoices, balances and payment history before deciding that no financial migration is required. Do not delete historical records or persistent volumes merely because the provider is believed unused.

## 1. Purpose and product strategy

Turn the existing FK Cēsis membership management system into a standardised, managed administration service for small and medium-sized youth sports clubs, initially in Latvia. The service should be a sustainable side business, not a bespoke software consultancy or a growth-at-all-costs SaaS company. FK Cēsis must remain a functioning production customer throughout the transition.

The core value proposition is reducing administrative work: registration, member and guardian records, agreements, membership charges, child-specific invoices, payment reconciliation, outstanding balances, and practical staff and parent self-service. Attendance is a natural extension where it demonstrably reduces work. Support other youth activity providers only through reusable configuration; do not broaden the marketed product prematurely.

### 1.1 Design decisions proposed for adoption

- One maintained application codebase and immutable release image; no club-specific forks or conditional branches keyed to customer identity.
- Single-club application instances, isolated databases/credentials, private storage and per-instance backups. Share host infrastructure where justified; do not introduce shared-table tenancy, Kubernetes or microservices.
- Keep existing repository names and production deployment until a separately approved migration requires change.
- Retain the application's existing open-source licence, subject to licence verification. Charge for the managed service rather than source access.
- Subscription revenue, preferably annual billing where customers accept it; standard paid onboarding if required. Do not become a payment intermediary or provide outsourced bookkeeping.
- Minimise mandatory external integrations and vendor-specific dependencies. Keep optional provider adapters and preserve current production workflows until replacements are validated.
- Club staff manage club data. Under the [27 December D01 decision](../../decisions.md#d01-configuration-ownership), the operator manages all club settings, infrastructure, security and releases. Parents normally obtain support through their club, not the service operator.
- Initial customer target: 10–30 clubs; no customer-specific development obligation. Pricing is a commercial hypothesis, not a technical requirement.

### 1.2 Maintenance budget (targets to validate, not SLAs)

| Measure | Target |
|---|---|
| New club-specific source code changes | Zero |
| Technical provisioning | <15 min elapsed under normal conditions |
| Operator onboarding effort | <2 hours per standard club |
| Routine operator support | <15 min per club/month, averaged over a quarter |
| Shared routine infrastructure maintenance | <3 hours/month |
| Supported production releases | One current release plus temporary staged rollout versions |
| Routine data recovery point objective | [Four hours per club](../../decisions.md#d03-routine-data-recovery-point). |
| Signed agreement recovery point objective | [Four hours per club](../../decisions.md#d04-signed-agreement-recovery-point). Verify signed originals and report missing uploads. |
| Financial recovery point objective | [Four hours per club](../../decisions.md#d02-financial-recovery-point) selected by the owner. Operator and accountant review remains open. |
| Service recovery time objective | [Within 24 hours of the outage](../../decisions.md#d03-service-restoration-time), pending a timed rehearsal |

Measure active operator time, elapsed time, ticket volume and incident time separately. Security updates and exceptional incidents must not be hidden inside the routine-support metric. Review targets after pilots. Do not promise contractual SLAs before validation.

## 2. Target architecture and boundaries

```mermaid
flowchart TD
  U[Parents and club staff] --> E[Shared edge / TLS]
  E --> A[Club A: MMS web + worker]
  E --> B[Club B: MMS web + worker]
  A --> AD[(A database / role)]
  B --> BD[(B database / role)]
  A --> AS[A private storage]
  B --> BS[B private storage]
  A --> P[Optional provider APIs / email]
  B --> P
  O[Operator: inventory + Ansible + release tooling] --> A
  O --> B
  A --> M[Redacted metrics and alerts]
  B --> M
  AD --> R[Isolated off-site backups]
  BD --> R
  AS --> R
  BS --> R
```

Under the [27 December D03 decision](../../decisions.md#d03-database-isolation), clubs on a shared VPS each use a separate PostgreSQL container with an independent data volume, database and role. Enforce least privilege, unique application secrets, explicit host routing, isolated networks/storage permissions, and bounded resource use. A shared VPS remains a common failure and security domain; use dedicated hosts where risk requires it. Evaluate actual memory, CPU, disk and backup overhead before establishing host density.

**Configuration ownership.** The infrastructure operator applies club settings and controls deployment configuration and secrets. The application maintains locale and policy defaults. Explicitly document where each setting lives, how it is validated, and which changes affect existing records. No secrets in admin configuration exports or Git plaintext. Do not introduce a fleet control-plane web application initially; inventory, existing Ansible tooling and a thin command interface should suffice.

## 3. Workstreams

The programme is decomposed by durable ownership boundaries rather than layers or individual UI screens. W7 applies throughout; W8 validates the combined result. All detailed design proposals must first be reconciled with current repository code and documentation.

### W1 — Generic organisation configuration

**Primary:** MMS application. **Interface:** infrastructure bootstrap contract. **Priority:** P1, after the W2 production-readiness milestone.

Inventory hard-coded FK Cēsis assumptions in settings, strings, templates, identifiers, forms, static assets, seeds, email, billing, and agreements. Classify them as club configuration, product defaults, locale/country policy or legitimate deployment settings. Reuse existing configurability rather than adding a second competing configuration system.

Deliver an organisation profile and validated settings where needed; generic branding, identity, registration and document requirements; configurable templates, terminology and existing membership/billing rules. Preserve historical agreement and invoice snapshots when settings change. Define non-secret bootstrap configuration, validation and versioning, and safe defaults for FK Cēsis. Avoid an unrestricted form builder or customer-specific scripting engine.

**Acceptance gate:** two fictional organisations with different branding, legal identities, fee policies and document requirements run the same image, with no source edits. Existing FK Cēsis migration and regression tests pass. Changes to current settings do not rewrite previously issued documents. No production changes in discovery.

### W2 — Native financial administration and Invoice Ninja removal

**Primary:** MMS application; infrastructure agent owns deployment contract and provider retirement. **Priority:** P0, immediate critical path. **Target:** first live FK Cēsis billing cycle in January 2027; target readiness by 31 December 2026. **Decision:** Invoice Ninja must not be a required runtime or financial authority for the first live cycle. Native MMS accounts receivable is the baseline; raise any genuine feasibility blocker before proposing a different provider. Do not scope a general accounting system.

**Discovery and design gate:** inspect current models, workflows, adapters, invoice jobs, templates, bank import/reconciliation, email delivery, runtime configuration, tests and actual deployment contract. Identify which features exist, which are provider-owned, and which are not needed for January. Verify existing invoice/payment history, opening balances, number sequences, drafts and external IDs with the operator; use synthetic data for agent development. Confirm required fields, document retention, tax treatment, numbering, correction procedures, payment documentation, and accounting exports with the club accountant. The owner approves financial semantics, minimum launch scope and cutover plan before coding; internal implementation details are delegated. Do not spend the critical path exploring reseller models unless a genuine blocker is discovered.

**Minimum operational scope (validate during discovery):**

- Generate monthly child-specific invoices from existing membership, agreement, installment and sibling-discount rules; respect excluded months, joining/leaving and adjustments according to agreed policies. Preserve the existing calculation logic where correct.
- MMS is the authoritative invoice and accounts-receivable record. Explicit draft/issue/correction states, transaction-safe numbering, exact decimal amounts and rounding, immutable issued content and saved PDF; corrections via documented credit/reversal workflow rather than editing history. Use existing PDF generation where practical. Define retry/idempotency boundaries for generation, issuing and sending; delivery failures cannot create another invoice.
- Use direct bank transfer as the baseline. Support at least the bank statement format actually used by FK Cēsis (confirm format), preview/validated import, deduplication, suggested matching, manual allocation, split/partial payments, overpayments/unallocated balances, duplicate re-import, and audited reversals. Do not automatically guess ambiguous allocations. No payment custody, direct debit or online gateway requirement for January.
- Admin views for outstanding amounts, issued invoices, delivery failures and reconciliation exceptions; authorised staff can resolve normal cases without operator SQL. Parent access to invoices where already supported or required for January. Deliver PDF via the approved email workflow; account for authorised recipients and retries. Export invoices, payments and balances in an accountant-approved format, with totals that reconcile.
- Confirm legacy data disposition, initial numbering, outstanding balances, and activation controls. Disable Invoice Ninja sync/issuance before enabling native live issuance; no dual issuance. Remove required provider environment variables, routes, workers, health checks and Compose service dependencies from the supported runtime once verified. Keep historical references readable if needed. Optional compatibility adapters may remain dormant only if they impose no mandatory credentials, network calls or runtime services; complete code deletion is not a January prerequisite. Take a verified backup and preserve any legacy volumes until separately authorised for retirement.

**Non-scope for January:** general ledger, payroll, tax filing, bank API integrations, broad multi-bank format support, payment gateways, cross-club settings redesign, automatic reminder campaigns beyond essential requirements, full codebase renaming or multi-instance platform. Defer nice-to-have UI and exports not required by the accountant. DocuSeal replacement is complete; do not reimplement agreements as part of this work.

**Acceptance gate:** on a production-like synthetic installation without Invoice Ninja, execute a complete January billing cycle with deterministic fixtures (including sibling discounts, excluded months, joins/leaves, adjustments and repeated/concurrent jobs), PDF delivery to a safe sink, bank statement import and partial/overpayment/unmatched/reversal workflows, access control, accountant export and reconciliation to expected totals. Demonstrate restart/retry safety, backup/restore including issued PDFs, and absence of required provider connections. FK Cēsis registration/agreements remain compatible. Complete independent financial/security review, accountant validation and owner-approved preflight before production activation. If readiness gates fail, disable live issuance and agree a controlled contingency with the owner/accountant; do not silently revert to dual systems or issue incorrect invoices. After the first real cycle, reconcile totals and capture incidents; retire unused services/volumes only after explicit approval and retention checks.

### W3 — Core workflows and self-service

**Primary:** MMS application. **Priority:** P2, after W2 and baseline gap analysis; prioritise before pilot only where necessary.

Review registration, member/guardian lifecycle, agreement generation, parent account recovery, invoice visibility, payment reminders, staff workflow and coach permissions. Fill gaps that prevent a club from operating independently. Add minimal attendance and coach-facing capabilities if needed for pilot adoption, with scoped permissions and a responsive interface. Document common operational tasks within the product or help material.

**Acceptance gate:** non-technical club staff and parents complete agreed end-to-end scenarios without operator database access or intervention. Coaches see only authorised groups/data. Optional OCR/signing/email outages have explicit recovery paths and do not silently lose registrations. Avoid chat, native apps, analytics and broad scheduling unless a separately approved need exists.

### W4 — Multi-instance provisioning and deployment

**Primary:** infrastructure repository. **Depends on:** agreed W1 bootstrap interface (can develop scaffolding and isolation tests in parallel). **Priority:** P1 after W2; P0 only for deployment changes required by W2.

Extend the existing deployment structure to manage an inventory of club instances. Establish per-instance IDs, domains, secrets, database roles, storage/volume paths, mail identity, networking, release digests and resource budgets. Define validate/plan, provision, deploy, health-check, backup, restore and decommission workflows. Use idempotent playbooks and avoid manual server edits. Preserve FK Cēsis as the initial managed instance without disruption; propose an adoption plan rather than replacing its deployment immediately.

**Acceptance gate:** provision, update and restore a second test club on a shared test host; demonstrate unique routing, credentials and storage, isolation across network/database/files, and no changes to the first club when operating on the second. Re-running provisioning converges. Destructive actions have explicit scope and approval. Measure resource usage and time.

### W5 — Automated service operations

**Primary:** infrastructure; application instrumentation where necessary. **Depends on:** W4 lifecycle contract. **Priority:** P1 after W2; minimum billing health, backup and recovery controls are P0 for W2. Automate further based on measured toil.

Define health signals (web, worker, jobs, failed notifications, billing, backup freshness, disk and certificate expiry), useful alerts with escalation, off-site backup policy, [weekly automated isolated restore tests for each club](../../decisions.md#d03-weekly-restore-tests) and release rollout. Send [backup and restore test alerts](../../decisions.md#d03-backup-alerts) only to the infrastructure operator. If the latest verified backup is over four hours old, record the missed target and continue otherwise authorised operations. Preserve existing holds. Define redacted logs/metrics, runbooks, patch cadence, rollback or forward-recovery strategy, and recovery checks. Application-level health must detect critical job failure, not merely HTTP availability. Ensure tested backups include DB, private files and necessary configuration/key recovery without leaking secrets. A migration may make image rollback unsafe; preflight and recovery strategy must account for this.

Hermes may summarise redacted metrics, triage alerts, and propose remediation for approval. Deterministic monitoring and scheduled jobs remain authoritative; an LLM must not be required for backups, health checks or safe deployment. No unrestricted production access, customer personal data or autonomous destructive actions.

**Acceptance gate:** simulated failure generates actionable alert; restore drill verifies data integrity and accessible documents; staged release can be halted on a failing instance; recovery runbooks work without relying on the original developer's memory.

### W6 — Customer lifecycle and support

**Primary:** both repositories and operator procedures. **Depends on:** W1, W4, basic W5. **Priority:** P2.

Define standard intake, club settings checklist, initial admin invitation, validated import with dry-run and error report, configuration preview, smoke tests, training material and support boundaries. Define operator and club responsibilities, subscription invoicing and incident communication. Start with manual administration where volumes are low. Automate repeated work as demand becomes clear.

- The operator manually sends [confirmed outage notices](../../decisions.md#d06-service-outage-notices) to each affected club’s designated contact.
- For [full club exports](../../decisions.md#d06-full-club-data-exports), the operator verifies the authorised representative’s request and transfers CSV and JSON securely outside MMS using encryption. Include documents only on explicit request.
- [Subscription end](../../decisions.md#d06-access-when-a-subscription-ends) cuts off staff and parent access and stops unsent club email. Allow 30 days for final export requests. The operator can complete a timely request afterwards.
- The operator [starts decommissioning manually](../../decisions.md#d06-club-decommissioning) after the window closes, timely requests are resolved and retention is covered. Keep required records in a [dedicated encrypted archive](../../decisions.md#d06-former-club-archives) per former club. The MMS service owner approves each retrieval and the operator records the outcome. Continue nightly deletion of eligible records and independent backup expiry.

**Acceptance gate:** an unfamiliar club admin can onboard and perform routine operations using documentation; the operator records actual onboarding time. The export and decommissioning rehearsal demonstrates complete portable data within the verified request’s scope and no effect on other clubs. Commercial terms are approved separately.

### W7 — Security, privacy and quality assurance (cross-cutting)

**Primary:** shared responsibility; each workstream owns its controls. **Priority:** P0 throughout.

Verify licence/dependency inventory, role and permission model, database and storage boundaries, secrets management, authentication, privileged operator access and MFA where supported, vulnerability scanning, secure update process, retention/minimisation and audit logging.

Require [explicit club approval for each routine support case](../../decisions.md#d05-routine-support-access), limit the operator’s access to the approved scope and period and audit each access. Any staff member with Club Administration in the affected club can approve read-only access and each correction separately. For [critical outages or data corruption](../../decisions.md#d05-emergency-access), the operator may access affected records for recovery without prior club approval. Audit each access and notify the affected club afterwards. Preserve financial and recovery holds.

Establish data processor/controller roles, subprocessor list, contract and incident procedures with legal review before commercial launch. Evaluate necessity of identity documents, medical data and OCR; avoid collecting or exposing them by default absent a valid purpose. Use synthetic data for dev/test/agent tasks; production secrets and real child records must not enter agent prompts, fixtures or logs.

Testing philosophy: define a finite acceptance suite before coding; browser tests for user workflows, API/integration tests for boundary and failure behaviour, focused unit/property tests for money, permissions, dates and invariants. Use controlled clock, deterministic fixtures/stubs and repeatable isolated environments. Keep provider live-contract checks separate from normal CI. Test actual production-like deployment, not just mocked application paths. No arbitrary coverage percentage; retain existing valuable tests. Never weaken assertions to make a task pass.

**Acceptance gate:** documented threat model, role/data isolation and negative tests, no unresolved release-blocking security findings, verified recovery and approvals appropriate to the stage. An independent reviewer must review changes affecting finance, permissions, sensitive data, storage isolation or migrations.

### W8 — Pilot validation and commercial readiness

**Primary:** product owner/operator, assisted by agents. **Depends on:** W1, W4, minimum W5/W6/W7 and approved W2/W3 scope. **Priority:** Later release gate, not a large software feature.

Use FK Cēsis plus two independently configured external pilot clubs (ideally different fee/registration policies) to validate real usage. First prove a fictional second club. Measure full-cycle financial operation, time to onboard, monthly support, incidents, storage and resource use, willingness to pay, and requests for customisation. Obtain legal/accounting/processor/licence approval and customer documentation before handling external production data or accepting paid customers. Publish transparent support/recovery boundaries. Stop onboarding if maintenance targets or safety gates are not met; simplify before scaling.

**Acceptance gate:** two external pilots complete agreed workflows and at least one full billing cycle each; documented actual operator effort and financial accuracy; no per-club code forks; product owner makes explicit go/no-go decision. Do not extrapolate pilot results into guaranteed revenue or availability.

## 4. Dependencies and delivery milestones

```mermaid
flowchart LR
  D[W2 discovery + design gate] --> B[W2 native billing increments]
  B --> T[W2 deployment without Invoice Ninja + rehearsal]
  T --> J[January billing readiness / owner go-no-go]
  J --> C[W1 generic organisation configuration]
  C --> I[W4 multi-instance provisioning]
  I --> O[W5 fleet operations]
  C --> S[W3 pilot-critical workflows]
  C --> L[W6 onboarding and export]
  I --> L
  O --> P[W8 pilot]
  L --> P
  S --> P
```

W7 applies at each gate. Minimal billing-specific infrastructure and operations run alongside W2. W1/W4 discovery may be read-only and opportunistic if it does not compete for review capacity, but their implementation is deferred until W2 is ready. Preserve the W1–W8 identifiers for traceability.

| Milestone | Demonstrable outcome | Required approval |
|---|---|---|
| F0 — Financial design | Verified dependency map, minimum January scope, accounting decisions, explicit acceptance tests, cutover/contingency | Owner approves design and accountant confirms applicable requirements |
| F1 — Native billing rehearsal | Full cycle on synthetic production-like stack with Invoice Ninja absent; reconciliation, regression and recovery evidence | Independent reviewer and owner accept evidence |
| F2 — January readiness | Production configuration ready, backup verified, no dual issuance, agreed activation and contingency | Owner explicitly approves release; target 31 Dec 2026 |
| F3 — First live cycle verified | Actual issued invoice/payment totals reconciled, exceptions tracked; retirement/retention decisions recorded | Owner/accountant sign off; not required before W1 discovery |
| M0 — Remaining discovery | Current repo map, options, risks, contracts and test matrix for remaining workstreams | Owner approves key ADRs and slices |
| M1 — Second club | Same release runs FK Cēsis-compatible config and a distinct synthetic club; provisioning/recovery demonstrated | Owner and reviewer accept compatibility and isolation |
| M2 — Pilot-ready | Native financial capability, minimum workflow/support/operations controls, import/export and failure recovery | Owner, technical reviewer, legal/accounting as applicable |
| M3 — Real pilots | FK Cēsis preserved and two external clubs operate successfully over a billing cycle | Owner approves measured support and actual costs |
| M4 — Standard service | Repeatable onboarding and commercial terms; no bespoke forks; reliable security/backup/update operations | Owner go/no-go before scaling |

Do not wait for the full productisation programme to deliver F2. Use F0 to assess calendar feasibility and report blockers immediately. Prioritise a safe minimum billing cycle over feature completeness. F3 may overlap subsequent productisation after F2, provided operational issues receive priority. W3/W6 enhancements are prioritised against pilot needs; W5/W7 minimum controls are mandatory.

## 5. Acceptance environments and scenarios

Use existing FK Cēsis defaults in a synthetic regression fixture, plus a fictional basketball club with distinct identity/branding, fee amounts, billing calendar, sibling discount rules and document policy. Use invented identities, deterministic dates, and stubbed email/payment/OCR providers. Example fixture values are test inputs, not commercial defaults.

| ID | Scenario | Verification |
|---|---|---|
| A01 | Two organisations run exactly the same application release with different config | browser + deployment |
| A02 | Parent registers two children and receives club-specific agreements | browser |
| A03 | Billing calendar/discounts and child-specific invoices are correct; rerun is idempotent | browser + finance domain/integration |
| A04 | Bank import, partial allocation, exception, reversal and export agree | browser + integration |
| A05 | Operator updates club settings. Staff changes are denied and historical documents remain unchanged. | operator + browser + integration |
| A06 | Parent/coach/admin access limited; no cross-club document or DB access | negative security + deployment |
| A07 | Failure/retry of email/OCR/provider does not lose or duplicate records | integration + relevant browser journey |
| A08 | New club provisioning, upgrade and restore leave the first club unaffected | real test-host lifecycle |
| A09 | Club data export/decommission and retention procedure work | lifecycle + audit |
| A10 | FK Cēsis existing workflow and data migration remain compatible | regression + migration rehearsal |

For W2 first, expand A03/A04/A07/A10 plus negative access, provider-absence and backup/restore checks using the dedicated W2 handover brief. Expand/confirm these with the owner before implementation. Define expected results and fixtures, including failure states, rather than requiring exact UI layouts unless essential. Keep tests independent of wall-clock date, live credentials, arbitrary environment details and test execution order. Use live external-provider smoke tests only in approved sandbox accounts. Require acceptance evidence per increment.

## 6. Decisions to resolve (ADRs and owner gates)

| ID | Decision | Recommendation / ownership |
|---|---|---|
| D01 | Organisation configuration schema, storage, bootstrap and precedence | MMS + infra agents propose jointly; owner approves before cross-repo implementation |
| D02 | Native billing scope, financial semantics, historical data disposition and cutover | Invoice Ninja removal is decided; MMS agent proposes details, owner/accountant approve at F0 |
| D03 | Deployment topology, isolation, resource budgets and secret handling | Infra agent proposes using measurements; owner/reviewer approve |
| D04 | Agreement/signing and OCR dependencies | DocuSeal migration complete per owner; retain regression coverage; OCR fallback reviewed later |
| D05 | Minimum privacy/security, retention and incident obligations | Agents identify gaps; owner obtains professional validation before external data |
| D06 | Pilot feature scope, onboarding/support boundaries, pricing and SLA | Owner decision informed by pilot interviews and measured workload |
| D07 | Existing FK Cēsis production adoption and migration sequence | W2 activation first; generic infrastructure adoption later. Joint agent plan; owner approves separately before any production change |

The product owner may delegate reversible internal implementation choices to agents within approved boundaries. Changes to financial semantics, security boundaries, customer-visible policy, contracts, data migration, production operations or scope are approval gates. Record rationale and rejected alternatives; avoid ADRs for trivial implementation choices.

## 7. Agent delivery protocol

1. Read repository `AGENTS.md`, applicable instructions, current branch/commit, docs, deployment contracts, models, migrations and test suites. Verify prior assumptions against actual code; do not blindly implement this parent document. Record repository/commit baselines and paths/line references for material findings.
2. Produce a gap analysis and identify existing/in-progress functionality to reuse; distinguish implemented, tested and production-verified capabilities. Report contradictions, unknowns, blockers, risks and options. Do not start a redesign simply because a component could be cleaner.
3. Write a narrow workstream specification: scope/non-scope, data model changes, public/runtime contracts, compatibility, security, migration/rollback, milestones and finite acceptance tests. Identify decisions requiring owner approval. For cross-repo contracts, agree one versioned interface and examples before dependent implementation.
4. After approval, implement coherent vertical slices in separate branches/PRs. Prefer small reviewable increments that complete a user/operational outcome, including tests/docs, over scattering partially implemented functionality across all workstreams. Follow existing repo conventions and preserve currently running production behaviour.
5. Run required tests and record exact commands/results, known limitations, fixtures, CI evidence and manual acceptance steps. Use independent review for high-risk changes. Do not report unrun checks as passed.
6. No production deployment, real customer-data access, secret disclosure, destructive migration or paid service activation without explicit approval. Do not bypass existing release gates. Stop if unexpected data loss, isolation breach, or incompatible financial semantics are found.

### Recommended task distribution

- **First: Agent B (MMS financial lead):** W2 focused discovery and F0 design, followed by approved implementation. Own the native billing contract and acceptance scenarios. Use the companion W2 handover brief.
- **Agent C (infrastructure):** parallel W2 runtime dependency inventory, deployment changes and safe retirement/rollback proposal. Coordinate runtime contract with B; no generic fleet implementation now.
- **Independent reviewer:** review financial invariants, privacy/access, deployment safety, and test evidence at F0/F1; advise the owner on go/no-go.
- **Agent A (MMS):** W1 deferred; may provide read-only observations if spare capacity exists. Do not change shared models/settings in parallel with W2 unless explicitly coordinated.
- After F2, restart W1 and W4/W5 discovery and implementation planning. W6/W8 are owner-led with agent support.

## 8. Initial handover prompt

> Read Club MMS Productisation Programme v0.2 and the companion W2 Invoice Ninja Removal brief. Your immediate assignment is W2 for FK Cēsis, targeting native January 2027 billing. Follow repository instructions; inspect both repositories' relevant contracts and record exact branch/commit and evidence paths. Produce the F0 design and finite acceptance suite for approval before implementation. Focus on the minimum complete safe billing cycle, reuse existing functionality, and remove Invoice Ninja as a required runtime. Do not start generic organisation or multi-instance refactors; DocuSeal migration is complete. Confirm actual historical financial data, numbering, bank format, accounting requirements and launch date with the owner, without accessing real customer data yourself. Flag feasibility blockers and propose a safe contingency if the target cannot be met. After F0 approval implement coherent vertical increments with independent review and deterministic tests. Do not deploy, generate live invoices, send real email, retire volumes or alter production data without explicit owner approval.

## 9. Definition of done and next action

A workstream increment is done only when the agreed acceptance criteria pass (or an explicit owner-approved exception is documented), tests and operational documentation are updated, compatibility and security effects are reviewed, required migration/recovery procedures are demonstrated in a safe environment, and no unexplained customer-specific source changes are introduced. A merged PR is not evidence that a feature is production-ready.

**Next action:** send the programme and W2 brief to the MMS financial lead and infrastructure agent immediately. Require one consolidated F0 design and acceptance matrix, with owner/accountant approval for material financial decisions. Deliver F1/F2 before resuming the broad productisation implementation. Maintain a small decision log and milestone status in the existing repositories, with one canonical copy of this parent specification. Do not create a new repository solely to hold planning documents unless useful later.

**Limitations of this document:** it synthesises prior repository review and agreed low-maintenance direction; it is not a fresh exhaustive code audit or legal/accounting opinion. It does not assert current branch state, licensing approval, resource capacity, actual support cost or completed security controls. Those are discovery/pilot deliverables. The proposed targets, eight workstream boundaries, pilot size and sequencing are planning defaults for owner review.
