# W2 — Native billing production readiness, D8 and D9

Read AGENTS.md and follow the repository's configured native Codex
development workflow.

Your objective is to complete the remaining engineering work required
to make FK Cēsis MMS native billing ready for production approval.

Investigate the actual implementation, establish the outstanding gaps,
implement the necessary changes, independently review them and verify
the integrated result. Do not stop after producing a plan.

## 1. Starting context

Work on the existing dev branch.

The previous session ended with substantial uncommitted changes,
including completed and owner-accepted W2 functionality. Preserve all
existing work, including untracked files, local data and worktrees.

The last observed HEAD was 9986b81. Establish the current state yourself.

Start with:

- git status --short --branch
- git diff
- git diff --cached
- Relevant untracked files
- Recent commits and existing worktrees

Do not reset, discard, overwrite or silently replace existing work.

Do not commit, merge, push or deploy without explicit authorization.

## 2. Required reading

Read at minimum:

- AGENTS.md
- docs/w2-native-billing-delivery-plan.md
- docs/w2-invoice-ninja-removal-f0.md
- docs/w2-native-invoice-batch-prompt.md
- docs/w2-dec-6-operations.md
- docs/w2-reconciliation-intelligence.md
- docs/w2-reconciliation-intelligence-development-prompt.md
- docs/milestones.md
- docs/admin-hub.md
- docs/testing.md
- docs/local-docker-smoke.md
- .github/workflows/ci.yml

Locate and inspect all applicable financial acceptance contracts,
recovery specifications, prior test reports, deployment configuration,
backup procedures and worker configuration.

Check dated documents against the actual working tree. Some older
documents describe superseded decisions or earlier candidates.

Use the project skills:

- mms-plan
- mms-test
- mms-implement
- mms-review
- mms-accept

Use native subagents for bounded investigation, testing,
implementation and independent review as prescribed by AGENTS.md.

## 3. Completed functionality to preserve

The owner has completed the current functional LAN TEST acceptance
as of 2026-12-19.

Existing functionality includes:

- Native individual invoice issuance and immutable PDF generation.
- Staff-confirmed batch invoice issuance.
- Month dropdown and select-all batch controls.
- Duplicate-safe issuance and existing PDF retrieval.
- Private staff and parent invoice access.
- Synthetic invoice delivery and recovery.
- Invoice corrections, credits, voids and termination handling.
- Payment receipt recording and reconciliation.
- Partial payments, sibling splits and reversals.
- Swedbank FiDAViSta and camt statement imports.
- Receipt classification and reconciliation intelligence.
- Remembered payers with explicit staff consent.
- One-click allocation and combined payer recognition.
- Overpayment detection, discrepancy review and advance handling.
- Financial register and CSV exports.
- Register calendar shortcuts and responsive layouts.

Do not redesign or rebuild accepted functionality unnecessarily.

Trace the actual implementation before assuming a capability is
complete. Distinguish TEST functionality, production implementation,
automated acceptance, owner acceptance and activation approval.

The relevant implementation is primarily in:

- apps/billing/native_issuance.py
- apps/billing/native_batch.py
- apps/billing/native_delivery.py
- apps/billing/native_corrections.py
- apps/billing/native_reconciliation.py
- apps/billing/direct_allocation.py
- apps/billing/native_financial_register.py
- apps/billing/native_statement_import.py
- apps/billing/payer_memory.py
- apps/billing/receipt_review.py
- apps/admin_hub/
- apps/integrations/
- templates/admin_hub/
- tests/billing/
- tests/acceptance/

For example, trace the Hub batch issuance journey from its URL through
native_batch_preview and native_batch_confirm, issuance permissions,
signed selection, confirm_batch, the single native writer, stored
document evidence, PDF download and audit.

Check equivalent Django admin, worker and parent portal entry points.

## 4. Owner decisions already established

Reuse the recorded owner decisions. Do not reopen settled questions
unless a concrete technical or accounting conflict requires it.

Important decisions include:

- Invoice Ninja was never used in production.
- No Invoice Ninja financial history migration or backfill is required.
- MMS native invoicing is the intended independent billing system.
- Initial payments use direct bank transfers.
- Swedbank is the club's bank.
- Staff must retain explicit control over payment allocation.
- Invoice delivery should support the stored PDF attachment and
  authenticated parent portal link, subject to live approval.
- Unknown email delivery outcomes require explicit staff resolution.
- Discounted zero-value billable invoices are intended to be issued
  and delivered, subject to accounting validation.
- Ordinary billing excludes July and December.
- Existing sibling discount rules must be preserved.
- Unattended monthly billing will activate only after one successfully
  reconciled staff-run live billing cycle.

Read the detailed decisions concerning numbering, delayed charges,
due dates, upfront payments, corrections and privacy in the W2 plan.

Identify any differences between owner preferences, the existing
implementation and accountant-approved policy.

Never invent accountant approval.

## 5. Phase A — Establish the remaining production-readiness gaps

Produce a concise, evidence-based readiness matrix covering:

- D0–D7 remaining gaps.
- D8 infrastructure and recovery.
- D9 integrated rehearsal.
- Outstanding DEC-1 through DEC-8 decisions.
- FIN acceptance criteria.
- F0, F1, F2 and F3 release gates.

For each item distinguish:

- Implemented and verified.
- Implemented but requiring verification.
- Missing engineering work.
- Owner, operator or accountant decision required.
- External evidence or production authorization required.

Investigate especially:

- Remaining TEST-only hardcoding.
- Live numbering and invoice lifecycle requirements.
- Production-compatible invoice generation and storage.
- Provider-independent installment and catch-up handling.
- Native delivery readiness and ambiguous send recovery.
- Financial permissions and operational controls.
- Bank import retention, backup and restoration.
- Existing Invoice Ninja dependencies.
- Jobs, management commands, signals, schedules and workers.
- Deployment and environment configuration.

Give me a short implementation plan and then proceed autonomously
with authorized engineering work.

Do not allow unresolved external decisions to block independent work.

## 6. Phase B — Complete production-capable native billing foundations

Implement missing internal engineering capabilities identified by
the investigation where recorded decisions provide sufficient authority.

Requirements:

- Preserve existing TEST operation.
- Keep production financial writes and real delivery disabled by default.
- Separate issuance, delivery and operational readiness controls.
- Fail closed on missing, inconsistent or unsafe configuration.
- Preserve immutable issued document snapshots.
- Prevent duplicate issuance, payment allocation and email delivery.
- Preserve financial audit evidence.
- Enforce authorization server-side across every entry point.
- Ensure recovery never silently reissues documents or resends email.
- Provide actionable Latvian staff feedback for blocked operations.

Implement configuration, adapters and synthetic verification for
production-capable operation where appropriate.

Do not activate live providers or choose unapproved legal/accounting
policy on the owner's behalf.

## 7. Phase C — D8 native-only infrastructure and recovery

This is the principal engineering objective.

Build and verify an operationally independent native billing runtime.

### 7.1 Invoice Ninja independence

Inventory every remaining Invoice Ninja dependency, including:

- Django services and integration clients.
- Admin and Hub actions.
- Background tasks and django-q2 schedules.
- Signals, retries and management commands.
- Docker services and deployment configuration.
- Environment variables and credentials.
- Health checks, startup scripts and backup procedures.

Ensure the native runtime can operate with:

- No Invoice Ninja container.
- No Invoice Ninja credentials.
- No reachable Invoice Ninja endpoint.
- No permitted Invoice Ninja financial writes.

Demonstrate this using actual isolated web and worker processes.

Preserve unrelated historical evidence and upgrade compatibility.
Do not perform destructive legacy removal merely to satisfy tests.

Verify old queued tasks cannot produce financial side effects after
the native-only fence is enabled.

### 7.2 Operational safety controls

Implement and verify appropriate controls for:

- Financial operation readiness.
- Issuance enablement.
- Delivery enablement.
- Emergency pause.
- Worker startup and restart.
- Legacy job fencing.
- Safe restored-environment startup.
- Configuration validation and operator diagnostics.

Use existing domain services and authorization patterns.

Check gates immediately before consequential side effects.

### 7.3 Backup and restore

Design and implement the native billing backup and recovery workflow.

Cover:

- PostgreSQL database state.
- Issued invoice and correction evidence.
- Original immutable PDF bytes and checksums.
- Invoice numbering sequences.
- Payment receipts, allocations and reversals.
- Financial register evidence.
- Delivery intents, attempts and uncertain outcomes.
- Retained encrypted bank originals and required key dependencies.
- Payer recognition and review evidence.
- Relevant private files, audit records and configuration dependencies.

Respect existing retention and privacy requirements.

Clearly distinguish data that is included in backups from secrets
that must be managed independently.

Demonstrate restoration into a fresh isolated environment.

Verify exact original PDF hashes and financial balances after restore.
Never regenerate an issued invoice as a substitute for restoring its
original bytes.

### 7.4 Post-backup activity and recovery reconciliation

Address financial activity occurring after the latest backup.

Demonstrate, using synthetic data, recovery scenarios involving:

- An invoice issued after backup.
- A payment or allocation recorded after backup.
- An email attempted or accepted after backup.
- Unknown delivery outcomes.
- Missing or inconsistent recovery evidence.
- A worker restart during a financial operation.

Design independent evidence and reconciliation procedures according
to the existing FIN and DEC-8 contracts.

A restored system must remain closed to financial writes and delivery
until required reconciliation and authorization are complete.

Do not silently invent a recovery architecture or claim FIN-15/16
compliance where the required DEC-8 design or recovery targets remain
unapproved. Propose a concrete design and continue with independently
authorized implementation and synthetic experiments.

## 8. Phase D — D9 integrated acceptance and rehearsal

Run a complete synthetic operational cycle on isolated PostgreSQL 18
with real web and django-q2 worker processes.

Exercise:

1. Upgrade from an applicable synthetic prior schema.
2. Preserve existing MMS records and private documents.
3. Create synthetic families and billing obligations.
4. Preview and issue individual and batch invoices.
5. Verify numbering and immutable PDFs.
6. Verify parent and staff access restrictions.
7. Deliver through an isolated synthetic mail sink.
8. Exercise failed and ambiguous delivery recovery.
9. Import synthetic Swedbank statements.
10. Allocate partial and sibling payments.
11. Exercise remembered payers and discrepancy review.
12. Reverse incorrect allocations.
13. Apply eligible corrections and termination changes.
14. Generate and independently reconcile financial register exports.
15. Create a backup.
16. Create additional financial activity after backup.
17. Restore into an independent environment.
18. Demonstrate recovery reconciliation and safe restart.
19. Repeat relevant operations to verify idempotency.

Verify native operation without Invoice Ninja throughout.

Cover applicable FIN-01–13 and FIN-15–16 requirements.

FIN-14 remains outside the baseline unless a separately approved
opening-balance exception is established.

Locate the authoritative FIN-16 acceptance definition. If it is
missing or conflicting, identify the gap and propose a precise
acceptance contract instead of claiming acceptance.

Use fixed Riga clocks, deterministic synthetic data and explicit
expected financial totals.

Do not modify frozen acceptance inputs to make failing tests pass.
Record and obtain approval for material acceptance-contract changes.

## 9. Accountant and operator readiness

Prepare a practical accountant and operator review package.

Include:

- Synthetic sample invoices and relevant corrections.
- Numbering and legal invoice policy questions.
- VAT wording, rounding and zero-value treatment.
- Due-date examples and delayed billing examples.
- Overpayment, refund and correction examples.
- A synthetic reconciled financial register and CSV.
- Swedbank overlapping-export verification requirements.
- Bank-data retention and access decisions.
- First billing period and cutoff decisions.
- Backup, recovery and reconciliation responsibilities.
- Proposed recovery objectives and contingency procedure.
- A concise list of outstanding approvals.

Separate decisions that require my input from matters requiring
accountant or operator approval.

Prepare a bounded, redacted read-only production inventory procedure
using the previously recorded DEC-5 authorization and operator scope.

Verify the actual authorization, access and evidence requirements
before any production interaction. If approved access or operator
evidence is unavailable, prepare the commands and checklist without
connecting to production.

Never expose sensitive production data in chat, reports or logs.

## 10. Testing and independent review

Follow AGENTS.md throughout.

Establish regression coverage before substantive implementation.

Use native subagents for independent investigations, test engineering,
implementation and fresh security/integrity reviews.

Review specifically for:

- Financial consistency.
- Authorization and privacy.
- Duplicate submissions.
- Concurrent writes and lock ordering.
- Stale previews.
- Rollback behaviour.
- Worker failure and restart.
- Post-backup financial activity.
- Unsafe recovery or unintended activation.
- Secret handling and outbound network isolation.

Resolve actionable findings, add regression tests and obtain
independent rechecks until no material blockers remain or an actual
external dependency prevents further progress.

Run appropriate checks, including:

uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
uv run ruff check .
uv run mypy .
uv run pytest -q

Also run explicit acceptance modules outside normal pytest discovery,
including tests/acceptance/dec6_browser.py where applicable.

Run the full suite on isolated PostgreSQL 18.

Exercise migrations on disposable databases, real worker behaviour
and independent PostgreSQL connections for concurrency tests.

Resolve test environment and browser dependency issues properly.
Report skipped tests separately. Never count them as passes.

The previous full-suite run encountered two browser-test failures
which were subsequently fixed and passed focused reruns. Establish
a fresh complete regression baseline.

## 11. UI and LAN acceptance

Preserve the existing compact Latvian Admin Hub design.

Any new operator or staff interface must be:

- Consistent with existing navigation and styling.
- Clear and actionable.
- Compact on desktop.
- Convenient on mobile.
- Safe against accidental financial operations.

Perform at least two iterative browser self-reviews of substantial
new interfaces and correct usability problems found.

Verify real Chromium behaviour on desktop and phone-sized viewports.

The existing LAN TEST instance contains owner-created synthetic
financial evidence. Preserve it.

Before any LAN walkthrough:

- Verify that the instance contains the current tested changes.
- Include untracked code, templates, static assets and migrations.
- Preserve LAN-only fixtures, credentials and configuration.
- Back up existing data before updating.
- Restart affected processes.
- Verify the actual LAN page and unchanged existing ledger.

Never use the owner's LAN database for destructive recovery tests.
Use an independent disposable recovery environment.

When an increment is ready, guide me through short, numbered LAN
acceptance steps with direct links and expected results.

Record my acceptance only after explicit feedback.

## 12. Documentation and deliverables

Update the applicable W2 plan, milestones and operational guides.

Create or update dedicated documentation for:

- Production readiness and outstanding decisions.
- D8 native-only architecture.
- Backup and restore procedures.
- Post-backup reconciliation.
- Emergency pause and recovery.
- D9 synthetic rehearsal and evidence.
- First live billing cycle checklist.
- Accountant and operator approval requirements.

Provide reproducible commands, verified outcomes, test reports,
review findings and remaining limitations.

Keep durable project instructions in AGENTS.md and milestone-specific
evidence in the appropriate project documents.

## 13. Explicit exclusions

This task authorizes local development, isolated synthetic verification
and preparation of the existing authorized LAN TEST environment.

It does not authorize:

- Production deployment or cutover.
- Real invoice issuance or email delivery.
- Live bank operations.
- Production financial writes.
- Credential revocation or production configuration changes.
- Destructive operations against existing environments.
- Changes to retention or access grants without approval.
- Git commits, merges or pushes.
- Automatic monthly billing activation.

D10 unattended monthly automation is a subsequent increment.
Preserve compatibility with its requirements, but do not expand
this task into D10 implementation.

## 14. Definition of completion

The desired outcome is an independently reviewed, tested and
documented native financial administration system with:

- Demonstrated Invoice Ninja independence.
- Production-capable foundations behind closed gates.
- Verified synthetic backup and restoration.
- Safe handling of post-backup financial activity.
- A complete synthetic billing-cycle rehearsal.
- Clear accountant and operator approval materials.
- A precise list of any remaining launch blockers.

Distinguish engineering completion from formal F1 acceptance,
F2 deployment readiness, activation and F3 first-cycle sign-off.

Do not claim production readiness where external evidence or
approval remains missing.

Start by reading the repository and reporting a concise gap analysis
and implementation plan. Then proceed with the development, testing,
independent review and verification automatically.

Ask me only about material business decisions, genuine blockers or
actions requiring additional authorization.
