# WeasyPrint Offline Disable Implementation Plan

**Goal:** Implement Slice C behind an explicit, inactive-by-default provider mode.

**Architecture:** Add a fail-closed provider mode and guard web/queue mutations at their entry points. Route authorized offline staff PDF reads to verified archives only when source, identity and classification match. Preserve local generation, signed uploads and parent access unchanged.

**Tech stack:** Django 6, django-q2, PostgreSQL, existing private storage.

**Spec:** [Rollout and preservation, Slice C](../specs/2026-11-26-weasyprint-rollout-and-docuseal-preservation-design.md). Baseline: `d720ec4` in the existing isolated migration worktree.

## Global constraints

- Code and synthetic tests only. Do not deploy, change default configuration, call DocuSeal, use operational data, run imports against actual archives, close sessions, or commit/push.
- No changes to signing semantics for local rows, existing signed uploads or parent access. No provider or stub fallback, guess at a DocuSeal export format, or inferred classification.

### Task 1 — Explicit provider fence

- [ ] Add failing tests in `tests/integrations/test_agreement_disabled_mode.py` and focused web tests for disabled adapter, worker, enqueue, webhook, and admin actions. Test no outbound call, stub use, queued work, lifecycle mutation, email, billing, or bogus archive success. Pin enabled modes with existing regression suites.
- [ ] In `agreement_platform.py`, expose `provider_disabled() -> bool`; explicit `AGREEMENT_PROVIDER_MODE=disabled` raises `AgreementPlatformDisabledError` (subclass of `AgreementPlatformError`) on create/sync/archive/list/stream/template operations; webhook verification refuses without processing. Keep the existing default. Guard direct HTTP entry through `docuseal.py` as defense in depth.
- [ ] In workers and enqueue helpers, raise the recognizable non-transient disabled error before provider work; don't update legacy state or report success for outstanding jobs. Staff stale retry/sync POSTs show a redacted Latvian error before DB changes. Block legacy handover/signing in disabled mode before effects; for void of a legacy row with an external ID, refuse visibly before effects rather than silently skipping the remote archive. Preserve local and provider-independent lifecycle behavior elsewhere.
- [ ] Keep local blank preview working with `AGREEMENT_DOCUMENT_MODE=local`. In disabled mode, a legacy preview may not serve an old cache or enqueue remote refresh. Web and worker share selector/validation. Existing legacy/new row selection unchanged; require an explicit local setting before activation.

### Task 2 — Verified offline documents

- [ ] Add failing integration tests in `tests/agreements/test_offline_archived_documents.py`: verified matching PDF succeeds; unauthorized, detached, wrong source/submission, corrupt/missing, unconfirmed or ambiguous originals fail closed. Keep local shadow PDF readable and block new forwarding, retries, and delayed shadow jobs in disabled mode. Exercise private headers and audit failure paths.
- [ ] Extend the existing normalized import classification with `attested_primary_unsigned` (only for `unsigned`) to distinguish the independently attested original primary PDF from generic unsigned artifacts; add a choices migration only. Existing records stay unchanged. Zero or multiple eligible originals is unavailable. Use existing archive hash/size verification; never render missing history or use a signed artifact for shadow.
- [ ] In disabled mode shadow comparison requires a current linked legacy row, matching shadow submission ID, matching configured source namespace, and its stored DocuSeal API-base fingerprint matching explicit offline `LEGACY_ARCHIVE_SHADOW_API_BASE_FINGERPRINT` (no live credentials or connection). Do not require `Agreement.is_current`: historical agreements are supported. Refuse stub/unknown provenance and identity mismatch. Do not change online comparison routing.
- [ ] Use existing staff routes and checks; archived reads also require the artifact view permission. Serve an audited, verified PDF through existing staff disposition/header rules. For normal historical staff PDF views, select one provider-attested signed PDF only for a signed/superseded/discontinued legacy agreement; select a confirmed unsigned primary only for an unsigned legacy agreement; refuse if missing/ambiguous, unknown, non-PDF or wrong identity. Keep detached retrieval in the archive browser only. Do not expand any parent routes.

### Task 3 — Verification and handoff

- [ ] Run focused tests red/green, full isolated PostgreSQL suite, Ruff, mypy, migration drift and diff checks; independently review disabled/error paths, authorization, matching and audit handling.
- [ ] Document configuration and test evidence. Activation still requires authorized capture, final delta and exception disposition, verified restore, quiesced processes and reconciled sessions/jobs, exact-candidate acceptance, and separate authorization. Rollback/re-enable and shutdown are separate operator decisions.
