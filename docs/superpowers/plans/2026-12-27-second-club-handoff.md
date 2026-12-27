# Second club · independent agent handoff

27 December 2026 · **Initial owner interview complete. M0 engineering discovery remains open.** The [decision register](../../decisions.md#platform-programme-decisions) contains Q01–Q81 and the [approved repository split](../../decisions.md#m0-repository-structure). The next agent can start the design work below without another questionnaire. M1 needs [W2 F2 readiness](../../w2-readiness.md#first-live-cycle-gates), design approval and explicit permission for the proposed work. Two-club deployment and acceptance remain pending.

## Start here

Copy the following brief to a fresh session in `fk-cesis-mms` on `dev`.

> Read AGENTS.md and docs/superpowers/plans/2026-12-27-second-club-handoff.md. Continue M0 discovery for a second club. Start read-only. Compare current source and available operator evidence with the recorded revisions. Follow the owner decisions in docs/decisions.md. Keep the application in `fk-cesis-mms`, infrastructure in `fk-cesis` and shared monitoring and backups in `vps-monitoring`. Preserve FK Cēsis and prioritise W2.
>
> Trace the parent sign-in page and its two email paths first. Return a dated configuration proposal (D01), hosting and recovery proposal (D03) and in-place adoption rehearsal plan (D07). Identify evidence gaps, owners and the smallest testable M1 change. Separate approved rules, proposals and observed behaviour. Leave implementation, infrastructure, private data, external services and Git history untouched.

1. Read [AGENTS.md](../../../AGENTS.md). Run `git status --short --branch`, `git log -5 --oneline`, `git diff --stat` and `git diff --cached --stat`. Inspect relevant diffs and untracked paths without printing sensitive data. The source review used `9ee1757`. Later commits `bbbacba` and `45aee23` cover [annual billing and discounts](../../w2-native-billing-delivery-plan.md), [DEV acceptance](../../acceptance/annual-billing-browser.md) and invoice wording. Check for further changes before freezing the compatibility baseline. Preserve unrelated work, local connection state, bank fixtures, archives and bundles.
2. Check [priorities](../../roadmap.md), [delivery order](2026-12-23-documentation-and-platform-scope.md#delivery-sequence) and the [decision register](../../decisions.md#platform-programme-decisions). The [programme](../specs/2026-12-10-club-mms-productisation-programme-v0.2.md) owns workstream and scenario IDs. Its original W2 implementation prompt predates staff-run native billing.
3. Compare the [review evidence and correction to finding 5](../../acceptance/m0-architecture-review.md) with the latest source and CI. The [architecture proposal](../specs/2026-12-27-second-club-architecture.md) explains the alternatives, ownership and recovery design. If a repository or host is unavailable, state what remains unverified. Keep remote reads within authorised access. Never copy secrets or private fixtures into the packet.
4. Work through [the configuration map](../../organisation-configuration.md#field-mapping-worksheet), the first trace below and [A01–A10](../../acceptance/second-club.md). Keep [current architecture](../../architecture.md) and [business rules](../../business-rules.md) distinct from proposals. Return the decision packet even if operator measurements or F2 are pending. No live operations, cross-repository changes, LAN updates, commits, pushes or releases are authorised by this document.

## Immediate parallel work

W2 takes priority. Flag the [payment terms discrepancy](../../w2-readiness.md#terms-to-reconcile-before-first-issuance), the infrastructure CI failure, actual relay and recovery evidence to their respective owners. The deployment report records **staged** production. A date, image, earlier LAN acceptance or approved first number does not grant live authority. Track F0–F3 only in [W2 readiness](../../w2-readiness.md#first-live-cycle-gates). M0 discovery can continue independently. After F2, authorised M1 work may overlap F3 if billing issues take priority.

## First trace and proposed first increment

During discovery trace `/accounts/request-magic-link/` in source. Exercise it on an authorised synthetic instance during M1. Follow [routing](../../../apps/accounts/urls.py), [request_magic_link](../../../apps/accounts/views.py), the [form page](../../../templates/accounts/request_magic_link.html), [base title](../../../templates/base.html) and [logo](../../../templates/includes/site_logo.html). The title, visible club name, asset and alternative text independently identify FK Cēsis. A logo swap alone leaves the wrong club on screen.

A valid POST takes one of two paths in [account services](../../../apps/accounts/services.py). Existing and claimed addresses have separate send functions. Both record the token's send time and use a fixed subject. The one-time code has its own subject. Trace the URL builder and sender settings separately. Display text must never select the verification origin, account, database or credentials.

**First proposed change after approval.** Resolve one validated display name and approved asset per instance. Use them on this page and in the two access-link subjects. Preserve the existing FK Cēsis copy, link behaviour, expiry, single use and throttling. Extend [login tests](../../../tests/accounts/test_login_views.py) and [token tests](../../../tests/accounts/test_magic_links.py) before touching the templates. Verify both POST paths through captured mail. Check the actual message link from `SITE_URL` independently of a debug preview built from the request. Keep preview mode confined to isolated synthetic hosts. Verify public-profile responses never contain a usable sign-in link on either path. Keep token values and links out of reports. Track the code email, [domain emails](../../../templates/emails), Hub, admin and PDFs separately until each is covered.

## Decision packet for M0

### Prepare the next owner review

Return three proposals. For each, include the recommended design, an alternative, the consequence of failure, evidence with revisions, unresolved dependencies and who must approve it. Mark missing measurements explicitly. Carry forward the approved rules and raise a new owner question only if the evidence exposes a material choice.

1. **D01 · Configuration contract.** MMS and infrastructure agree on the [field map](../../organisation-configuration.md#field-mapping-worksheet), storage, precedence, defaults, effective dates, schema upgrades and shared valid and invalid examples. Specify initial application, replay, conflicting updates and interrupted adoption. Show how existing plans, groups, old links, drafts, published documents and financial history survive. Request owner approval before implementation.
2. **D03 · Hosting and recovery.** Infrastructure maps each club’s route, web, worker, PostgreSQL container, storage, credentials, mail and backup to the instance. Propose limits for shared placement and criteria for moving a club to a dedicated VPS. Supply available measurements and a plan for testing contention, isolation, interruption, restore and release. Separate pre-test limits from results that need an authorised host. Owner and reviewer assess the proposal.
3. **D07 · FK Cēsis adoption.** MMS and infrastructure prepare the [in-place rehearsal](../specs/2026-12-27-second-club-architecture.md#adopting-fk-cēsis) on populated synthetic A. Identify who pauses work, validates recovery and authorises resumption. Compare identifiers, keys, resource names, schedules, originals and balances. Measure downtime and establish the last safe rollback point. Production adoption needs W2 activation, a successful A10 and separate owner authority.

### Decisions and verification by area

| Decision | Apply the recorded policy | Evidence or approval still needed |
| --- | --- | --- |
| D01 · Configuration | [Operator-managed settings and staff-managed records](../../decisions.md#d01-configuration-ownership). Apply the [effective dates](../../organisation-configuration.md#proposed-ownership-and-update-rules) for email, draft, template, discount and billing changes. | Demonstrate validation, repeat provisioning, operator updates and denied staff changes. Check [portal links and session revocation](../../acceptance/second-club.md#portal-links-and-account-access) across an address change. |
| D02 · Finance | [Monthly deadlines](../../decisions.md#d02-monthly-payment-deadlines) and the [financial recovery target](../../decisions.md#d02-financial-recovery-point) are design decisions. | Owner, operator and accountant reconcile agreement terms, opening register and recovery evidence through [W2](../../w2-readiness.md#first-live-cycle-gates). Keep issuance, delivery and scheduling approvals separate. |
| D03 · Isolation | [Hybrid hosting](../../decisions.md#d03-hybrid-hosting) with a PostgreSQL container per club on shared hosts. Preserve the [backup history](../../decisions.md#d03-backup-history) per club. | Redacted bindings, idle and peak load, routing checks and [A08](../../acceptance/second-club.md#a08-lifecycle-drill). Verify independent recovery against the four-hour data loss limits and 24-hour service restoration target. |
| D04 · Documents | [Club-approved templates](../../decisions.md#d04-agreement-templates) apply to unpublished local PDFs and retries. Preserve completed PDFs and legacy backend choices. [OCR](../../decisions.md#d04-ocr-per-club) starts disabled for new clubs. | Verify [approval, concurrent publication and missing data](../../acceptance/second-club.md#agreement-templates-and-publication), manual fallback and recovery of signed originals. Review privacy and provider before enabling OCR. |
| D05 · Privacy and access | Apply the [staff role matrix](../../decisions.md#d05-standard-staff-roles), [retention policy](../../decisions.md#d05-data-retention) and [support approvals](../../decisions.md#d05-routine-support-access). [Emergency access](../../decisions.md#d05-emergency-access) requires an audit and subsequent club notification. | Test collection defaults, individual exceptions, direct requests, revocation and support access in A05–A06, emergency access in A08 and retention in A09. Validate processors, retention periods, privileged access outside MMS and incident response before external data. |
| D06 · Club lifecycle | Apply [manual outage notices](../../decisions.md#d06-service-outage-notices), [verified encrypted exports](../../decisions.md#d06-full-club-data-exports), the [subscription cutoff](../../decisions.md#d06-access-when-a-subscription-ends) and [archive controls](../../decisions.md#d06-former-club-archives). | Rehearse [export, exit and expiry](../../acceptance/second-club.md#a09-retention-and-club-closure) before pilots. Decide commercial terms later using measured support time, costs, privacy, licence and recovery constraints against [programme targets](../specs/2026-12-10-club-mms-productisation-programme-v0.2.md#12-maintenance-budget-targets-to-validate-not-slas). |
| D07 · Adoption | [In-place migration](../../decisions.md#d07-in-place-migration) preserves the existing FK Cēsis deployment. | Record pre-change and post-change comparisons, interruption, safe recovery and repeat execution in [A10](../../acceptance/second-club.md#checks-and-failure-cases). |

### Evidence to request through the authorised workflow

- **MMS maintainer** supplies a per-field map, current behaviour and fixture differences, including any billing changes since `9ee1757`. Propose versioned examples, migration compatibility and a mapping from the approved roles to effective permissions. Keep unresolved requirements explicit.
- **Infrastructure maintainer** supplies the selected revision, CI and native play coverage, route owner, anonymised resource bindings, web and worker checks, release and interruption paths, measured capacity and expected operators. Confirm the production versus DEV profile and relay separately from the M1 proposal.
- **Backup operator** supplies installed exporter and coordinator revisions, last independently recoverable point, covered objects and key custody, evidence of off-host integrity, retention by backup tier and club, conflicts with deployment, and a timed isolated restore report. The local `vps-monitoring` file `tools/server_backup/src/server_backup/restic.py` keeps seven daily, four Sunday and six monthly snapshots per host group. Verify deployed settings and show that rotation preserves each club’s required daily, weekly and monthly history. Show per-club results for weekly isolated restores. Capture [operator-only alerts](../../decisions.md#d03-backup-alerts) for backup and restore test failures and missed runs. Check that club contacts receive none. Verify that exceeding four hours raises an alert while otherwise authorised work continues. Preserve existing financial and recovery holds through the alert and a fresh backup. If the second instance does not yet exist, mark its results pending A08.
- **Owner and reviewers** review the recovery drill against the four-hour data loss limits and 24-hour service restoration target. Keep the financial target separate from permission to resume after a failure. Record dated scope in the [decision record](../../decisions.md#record-a-programme-decision). Separate approval to build a synthetic demonstration from acceptance of its results and any production authority.

## Work sequence and exit conditions

| Step | Deliverable | Exit condition |
| --- | --- | --- |
| M0.1 · MMS | Reconcile source, templates, assets, migrations, mail, fixtures and operator overrides with the [worksheet](../../organisation-configuration.md#field-mapping-worksheet). | Every scoped field has type, owner, validation, precedence, default or required status, effective date and historical impact. List unknowns and ask only about material choices. |
| M0.2 · joint design | Agree the D01 input and error examples, D03 resource map, release and backup interfaces, and the D07 in-place migration sequence. | Both maintainers can predict the same outcomes, including denial, conflict and interruption. Identify changes by repository. Collect the applicable design decisions. |
| M0.3 · review | Freeze A and B fixtures, acceptance limits, failure scenarios and the first implementation scope. | Record decisions or explicit deferrals with owners. Before M1 confirm F2, the required approvals and permission for that slice. Leave pending host proofs for the rehearsal. |
| M1.1 · MMS | Capture A on a populated synthetic database before introducing new configuration. Establish regression coverage and expected B failures. | Record passing A results, exact B gaps and immutable comparisons for A10. Preserve the baseline separately from the candidate. |
| M1.2 · MMS and infrastructure | Add validation, stable identity, idempotent initialisation, version history and operator updates. Start visible changes with the access page above. | Invalid inputs cannot activate. Replays preserve approved settings and business records. Prove the scoped A01 and A05 behaviours before expanding the rollout. |
| M1.3 · MMS | Extend supported identity and policy to remaining surfaces, registration, agreements, then separately reviewed billing and reconciliation rules. | A01–A07 application cases pass with the frozen profiles. Test resumed drafts and forms left open across a policy change, direct requests, retries, stale confirmation and historical originals. |
| M1.4 · infrastructure with MMS | Provision two independent instances from one digest on an authorised disposable shared test host. | Repeat without source edits or state loss. Check routes, worker, storage, denial in both directions and capacity under load. Supply A01 and A06 host evidence. |
| M1.5 · infrastructure and backup operator | Rehearse B upgrade, backup and isolated restore including interruption. | Complete [A08](../../acceptance/second-club.md#a08-lifecycle-drill). Verify A throughout. Escalate failed isolation, recovery or capacity before further rollout. |
| M1.6 · joint | Rehearse in-place adoption, interruption, recovery and repeat execution on populated synthetic A. | Complete A10 and present the D07 execution and recovery plan. Preserve the deployed club. Require a separate production decision after W2 activation. |

Close M1 only after the owner and independent reviewer accept compatibility and isolation against the recorded candidate. If the shared test host fails, record the failure and investigate before placing clubs together. A successful dedicated VPS test leaves the shared-host W4 gate open.

W7 applies throughout. Do not add customer branches, shared-table tenancy, a control plane or repository renames. A second club needing source edits is a failed configuration scenario. Record the missing capability before expanding scope. Rehearse [A09](../../acceptance/second-club.md#a09-retention-and-club-closure) before external pilots. [M2–M4](../../roadmap.md) cover operations, pilot and commercial decisions.

## Verification and handback

Use the [two-club scenarios](../../acceptance/second-club.md). Follow [testing](../../testing.md) with Python 3.14+, locked uv dependencies, isolated PostgreSQL 18, dotenv disabled, private temporary storage, synthetic settings, captured mail and blocked external providers. Check the database target without exposing secrets. Use the documented Chromium selector. Run applicable focused checks before and after each change. These commands are for an authorised implementation, after isolation is verified.

```sh
uv run pytest -q tests/accounts/test_login_views.py tests/accounts/test_magic_links.py
uv run pytest -q tests/registrations tests/documents tests/agreements
uv run pytest -q tests/billing/test_local_issuance.py tests/billing/test_native_issuance.py tests/billing/test_external_members.py
uv run pytest -q tests/billing/test_native_statement_import.py tests/billing/test_native_delivery.py tests/billing/test_local_corrections.py
uv run pytest -q tests/billing/test_local_discounts.py tests/acceptance/test_local_discounts_browser.py
uv run pytest -q -m "not slow"
uv run pytest -q
uv run pytest -q tests/acceptance/dec6_browser.py
uv run ruff check .
uv run mypy .
git diff --check
```

Check actual browser results at desktop and phone widths, denied direct requests, submission, reload and file contents. Inspect skips. Add independent PostgreSQL connections for concurrent money tests. Confirm the final worker result and the absence of foreign jobs. Keep local billing and W2 TEST fixtures separate.

For model changes also run `uv run python manage.py makemigrations --check --dry-run` and apply migrations on fresh and populated disposable databases. Exercise real isolated workers for queue changes. Use the project test and implementation skills. Obtain independent review and then acceptance of the same revision and pending diff digest. Recheck fixes.

Return the changed paths, decision links, baseline and candidate results, failed or skipped cases, remaining risks and next unblocked action. Separate local checks, test-host evidence, owner acceptance, deployment and live authority. Update the owning guides and [changelog](../../changelog.md) when behaviour ships.
