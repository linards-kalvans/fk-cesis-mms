# Project Overview

Follow this workflow for work in this repository. Keep this file focused on durable decisions, project boundaries and how to verify changes. Record milestones, test counts and sign-offs in the linked project documents.

## Scope

FK Cēsis MMS manages youth football club membership. A guardian verifies an email address, registers a child in Latvian and follows the application in the parent portal. Staff review applications, manage families and training groups, prepare agreements, issue invoices and reconcile payments.

| Area | Where to start | Boundary to preserve |
| --- | --- | --- |
| Parent registration and portal | `apps/accounts`, `apps/registrations`, `apps/addresses`, `apps/analytics` | Verify guardian ownership on every request. Keep the Latvian flow usable on phones. |
| Identity documents and OCR | `apps/documents`, `apps/integrations` | OCR runs in the background. Parents can correct results and complete the form after an OCR failure. |
| Members and agreements | `apps/members`, `apps/agreements` | Reuse canonical guardians. Preserve signed records, billing terms and the document backend selected for each agreement. |
| Billing and bank imports | `apps/billing`, `apps/integrations` | Keep installment schedules, family discounts, issuance, delivery and payment evidence consistent across staff and parent views. |
| Staff operations | `apps/admin_hub`, domain admin modules, `apps/core` | The Hub at `/hub/` and Django admin share domain rules and audit infrastructure. Reuse existing actions and services. |

Keep business rules in domain services or rules modules. Views enforce request permissions and validate input. Templates render derived state. Look in `templates/`, `static/` and the matching `tests/<domain>/` before introducing a new pattern.

### Current operating boundaries

- New agreements default to local PDF generation. Respect existing DocuSeal records and configured overrides. See [local agreement PDFs](docs/local-agreement-pdfs.md) and [legacy archives](docs/legacy-agreement-archive.md).
- [Staff-run native billing](docs/local-billing.md) is implemented. Keep local and synthetic profiles separate. Scheduled delivery only sends existing invoices. Invoice Ninja code still exists. Keep its [installment catch-up rules](docs/billing-past-due-catch-up.md) separate from native invoicing.
- Live billing, delivery and bank operations need separate approval. Consult the [W2 plan and owner decisions](docs/w2-native-billing-delivery-plan.md) and [DEC-6 operations](docs/w2-dec-6-operations.md) for scope, migrations, permissions, FiDAViSta and retention. See [reconciliation intelligence](docs/w2-reconciliation-intelligence.md) for TEST payer keys, advisory review and owner acceptance. Keep payer identifiers separate from transaction identity and require explicit staff consent.
- Use the [staff operations guide](docs/guides/staff-operations.md) for current workflows. Preserve FK Cēsis compatibility during platform planning. Earlier approvals apply only to their recorded scope.

## Documentation and planning

Start with the [documentation index](docs/README.md). Check [business rules](docs/business-rules.md), [architecture](docs/architecture.md) and [decisions](docs/decisions.md) before changing behaviour. The [roadmap](docs/roadmap.md) owns priorities. The [changelog](docs/changelog.md) links to delivery evidence. Consult the current `docs/superpowers/specs/` and `docs/superpowers/plans/` for relevant proposals and active work.

Update the owning guide and rule when behaviour changes. Record significant decisions with rationale, scope and date. Link to bounded acceptance evidence, keeping tests, owner acceptance, deployment and live approval distinct. Archive superseded material under [docs/archive](docs/archive/README.md) after extracting pending work and checking references. Treat historical prompts as evidence only.

## Tech Stack

This is a server-rendered Django monolith with minimal JavaScript. Use Python 3.14+, uv, the Django version locked in `uv.lock` (currently 6.0), PostgreSQL 18 for CI parity and django-q2 with the Django ORM broker.

## Workflow Rules

Start with local instructions, `git status --short --branch`, relevant diffs, untracked files, recent commits and the applicable plan. Preserve unrelated work, worktrees and local data. Confirm navigation results in source. Interpret “Proceed” within the last agreed scope and permissions.

- Keep planning, verification questions and review read-only. For review or acceptance alone, return evidence and gaps. Repair only when in scope.
- Handle small edits directly and verify proportionally. For bugs, reproduce, identify the cause, add regression coverage, apply the smallest fix and rerun affected tests.
- For substantial features, use mms-plan to define actor, action, success, failure and exclusions. Reuse recorded decisions and ask only about material unknowns. Give a short plan. Establish coverage with mms-test, implement with mms-implement and inspect the combined diff.
- For substantial or consequential changes, delegate independent review of the integrated candidate to a fresh reviewer. Include security, privacy, integrity and operational checks for auth, permissions, personal data, OCR, agreements, money, imports, integrations, data migrations and deployment.
- Reproduce actionable findings, add regression coverage, repair within scope, rerun affected checks and obtain independent recheck. Continue until blockers are resolved or progress is concretely blocked. Separate optional preferences. Report missing review or unresolved blockers before claiming readiness.
- After review, use mms-accept for integrated acceptance. Exercise UI changes on desktop and phone with synthetic data, including submission, reload and download contents. Route defects through the same fix cycle. Record LAN acceptance in the relevant plan only after explicit owner feedback.
- Update the affected plan or runbook for behavior changes and decisions. Report changes, commands and outcomes, skipped checks, risks and next step. Distinguish local evidence, owner acceptance, live approval and deployment.

### Keep testing proportional

- Cover each distinct behaviour or risk at the simplest level that can expose a failure. Reuse fixtures and existing tests. Avoid duplicate scenarios across layers, assertions tied to implementation details and new test infrastructure for one case. Keep integration, browser and concurrency tests where the boundary itself matters.
- Exercise the same business rules in tests and production. Keep synthetic identities, dates, amounts, expected results and scenario selection in fixtures or test settings. Use controlled clocks and fake providers at existing boundaries. Never hardcode test cases, detect the test runner or add production switches solely to pass an acceptance scenario.
- Preserve existing W2 safeguards against real sends, unauthorised access and financial writes. Before adding a runtime restriction, name the operational risk it addresses independently of the test. Do not copy W2 TEST restrictions into new workflows by default.

### Verification and local operation

Before every LAN walkthrough, make sure the authorised LAN TEST instance is running the current tested changes, including untracked files, migrations, templates, static assets and required TEST configuration. Compare the running instance with the working tree, preserve LAN-only fixtures and secrets, back up its data before updating, and restart affected processes. Verify the actual LAN page and unchanged ledger before giving the owner a URL. Report any mismatch or access blocker. Keep owner acceptance and live approval separate.

Use `uv run` for Python commands and uv for dependencies. Settings load the project `.env` automatically. Check the target environment without printing secrets. Use an isolated database, private storage and synthetic provider settings. SQLite is the local fallback and cannot verify PostgreSQL locking behavior.

| Task | Check |
| --- | --- |
| Documentation only | Check links, commands and consistency with source. Run `git diff --check -- AGENTS.md` for this guide. |
| Focused iteration | `uv run pytest -q tests/billing/test_native_statement_import.py` is an example. Select tests for the changed behavior. |
| Fast PR suite | `uv run pytest -q -m "not slow"` |
| Full suite | `uv run pytest -q` on PostgreSQL for substantive changes and before release |
| Code quality | `uv run ruff check .` and `uv run mypy .` |
| Model or migration changes | `uv run python manage.py makemigrations --check --dry-run` and apply migrations to a disposable database |

See [testing](docs/testing.md) and [CI](.github/workflows/ci.yml). For local development, run `uv run python manage.py runserver` and `uv run python manage.py qcluster` in separate terminals with matching settings. Pytest defaults to synchronous jobs. Check real worker behavior when changing queueing or retries. See [local container smoke tests](docs/local-docker-smoke.md).

### Safety and release rules

- Keep secrets out of Git. Use synthetic fixtures. Exclude personal IDs, OCR payloads, bank details, tokens and real exports from logs, screenshots, test reports and prompts. Mask identifiers in lists and searches.
- Keep identity documents under `PRIVATE_DOCUMENTS_ROOT`, separate from public media. Protect encrypted OCR data like the source document. Enforce staff permissions on identity previews and downloads, audit access and test unauthorized requests. Preserve single-use, expiry and rate limits for authentication links and codes.
- For money movements, test duplicate submissions, stale confirmation, rollback and competing writes where relevant. Use independent PostgreSQL connections for lock tests. Preserve issued snapshots and linked corrections. Matching suggestions require explicit staff action before allocation.
- Keep TEST gates and provider boundaries intact. Do not send real mail, contact live providers, change retention or access grants, expose a server externally or deploy without authorization. Ask before destructive operations unless already authorized.
- Develop on `dev`. Obtain authorization before committing, merging or pushing. Keep commits scoped to the task. Pushes trigger CI and can publish images. Release through a `dev` to `main` PR after dev-server verification. Never commit directly to `main`.

## Roles

Use the skill for the current task. Open its linked instructions if absent from the catalog. Select the corresponding native role when delegating.

| Request | Skill | Native agent |
| --- | --- | --- |
| Status, feasibility, next step or fresh-session prompt | [mms-plan](.agents/skills/mms-plan/SKILL.md) | [mms-investigator](.codex/agents/mms-investigator.toml) |
| Reproduction, test design or regression coverage | [mms-test](.agents/skills/mms-test/SKILL.md) | [mms-test-engineer](.codex/agents/mms-test-engineer.toml) |
| Scoped feature or fix | [mms-implement](.agents/skills/mms-implement/SKILL.md) | [mms-software-engineer](.codex/agents/mms-software-engineer.toml) |
| Independent review or recheck | [mms-review](.agents/skills/mms-review/SKILL.md) | [mms-reviewer](.codex/agents/mms-reviewer.toml) |
| Acceptance evidence, integrated checks, browser or LAN walkthrough | [mms-accept](.agents/skills/mms-accept/SKILL.md) | [mms-acceptance](.codex/agents/mms-acceptance.toml) |

### Coordination

The primary session owns scope, integration, documentation and communication. Delegate independent work when useful, including parallel investigation and test design. Give each agent the objective, criteria, paths it owns, exclusions and evidence to return. Prefer fresh context for independent review. If an ephemeral session cannot fork its history, retry with a self-contained assignment and `fork_turns="none"`. Avoid overlapping writes and nested delegation. Inspect actual changes and verify results yourself.

Use a trusted checkout for project agents. They inherit session permissions. Enforce role limits in assignments, including read-only investigation and review. If named roles are unavailable, give a native subagent the linked role and skill instructions. Respect configured model, provider, reasoning and concurrency defaults. Report access or capacity blockers. Use Context7 for uncertain version-specific APIs.
