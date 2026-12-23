# WeasyPrint Legacy Archive Implementation Plan

> **For agentic workers:** Use tests-first and independent code review. Do not stage, commit, push or deploy unless separately requested.

**Goal:** Build the provider-independent part of Slice B: local inventory, immutable private artifact import and verification, and audited staff retrieval.

**Architecture:** Inventory MMS records separately from artifact capture. Accept normalized evidence supplied by trusted offline tooling, not a guessed DocuSeal export contract. Link archives only to explicitly verified legacy agreement IDs, preserve independent archive identity after deletion, and do not route existing downloads to the archive.

**Tech Stack:** Django 6, Python 3.14+, PostgreSQL, existing private storage and Django admin.

**Spec:** [WeasyPrint rollout and DocuSeal preservation design, Slice B](../specs/2026-11-26-weasyprint-rollout-and-docuseal-preservation-design.md).

## Global constraints

- Start from `origin/dev` at `3073090`. No live provider access, data export, activation, shutdown, signing, mail, billing, or background-job behavior changes.
- Preserve existing downloads, staff signed uploads, and parent access. Archive access is staff-only, explicitly permissioned, private, attachment-only and audited. Do not put source URLs, filenames, payloads, credentials or identity fields in logs, audit metadata or CLI output.
- No inferred signature validity, automatic artifact classification from lifecycle, retention duration, purge, or silent reattachment. No claim that normalized fixtures demonstrate production capture completeness.

## Review focus

- Duplicate remote IDs and no-ID rows are not proof of identity or absence.
- A deleted agreement must not remove preserved artifacts or allow them to relink.
- Same source identity with changed bytes or classification must conflict; missing or corrupt bytes must never be treated as an idempotent success.
- Concurrent import must serialize publication, with verified storage and cleanup on known rollback; no shared filename overwrite.
- Direct staff URL must enforce permission and refuse bytes if integrity or audit recording fails.

### Task 1: Archive domain and inventory

**Files:** `apps/agreements/models.py`, additive agreements migration after `0009`, new `apps/agreements/legacy_archive.py`, `apps/agreements/management/commands/inventory_legacy_agreements.py`, `tests/agreements/test_legacy_archive.py`.

**Contract:** `LegacyAgreementArchive` identifies one DocuSeal submission by explicit source namespace and submission ID, optionally linked to `Agreement` via `SET_NULL`; archive identity never depends on member or agreement PK. `LegacyAgreementArtifact` identifies one source artifact per archive; records unsigned/signed/evidence/unknown kind, explicit classification basis, capture time, SHA-256, byte count and opaque private file. No metadata that is not needed to reconcile. Closed enum for classification basis (unsigned/signed/evidence only with explicit source attestation; otherwise unknown). No parent surface.

- [ ] TDD: add coverage for all legacy states/currentness including failed/no-ID and upload presence; excludes local rows; keyset paging and bounded duplicate detection across page boundaries. Inventory includes state and safe flags, not content; management command emits aggregate counts and resume cursor. Expose domain inventory rows to a future reconciliation tool.
- [ ] Verify tests fail before adding `inventory_legacy_agreements(*, after_id: int = 0, limit: int = 100)` and command. Scope capture/association to a single configured deployment namespace during actual operation; never infer provider inventory from MMS inventory.
- [ ] TDD: add detachment/cascade, publication, replay, classification conflict, scoped linking, corruption, storage failure, and actual PostgreSQL concurrent replay tests. An explicitly unlinked archive must never be silently attached on replay; an explicitly linked one must never be reassigned. Reject local or mismatched provider/ID associations and ambiguous duplicates.
- [ ] Verify red, then implement `import_legacy_artifact(capture: LegacyArtifactCapture, *, agreement_id: int | None = None, dry_run: bool = True) -> LegacyImportResult` and `open_verified_legacy_artifact(artifact: LegacyAgreementArtifact) -> BinaryIO`. `LegacyArtifactCapture` is a typed normalized input (source namespace, submission ID, artifact ID, kind, basis, aware capture time, size, hash, and binary source). Validate bounded size (20 MiB per artifact), use unique storage name, verify read-back, commit one item independently, catch and report known archive failures without raw exception data. Use bounded reads; return verified bytes from same open copy, never verify one stream and return another. On a divergent replay report conflict, not overwrite or auto-repair. Process one artifact per call, so callers resume by replaying stable keys without a speculative provider parser or persisted batch scheduler.
- [ ] Verify focused PostgreSQL tests, lint, type and migration checks.

### Task 2: Staff-only archive retrieval and runbook

**Files:** `apps/agreements/admin.py` or imported `legacy_archive_admin.py`, `tests/agreements/test_legacy_archive_admin.py`, `docs/legacy-agreement-archive.md`, `docs/milestones.md`, `AGENTS.md`.

- [ ] Add failing tests for staff without permission, authorized staff, detached artifact, format/nosniff headers, failed audit, corrupt/missing file, and absent parent access. Register a read-only Django admin for artifacts with the standard dedicated model view permission. Serve attachment with `application/octet-stream`, `private, no-store`, and `nosniff`. Record actor plus internal artifact ID with existing document-download audit action, fail closed if audit cannot be saved. Do not allow UI edits, uploads or deletion. Do not expose private paths.
- [ ] Document scope, dry-run, replay, conflict/unknown resolution, backup/restore checks and gates: authorized capture exercise, supported export normalization, production inventory, source-to-manifest and final delta, data-owner dispositions, tested restore, separate authorization before cutover or disable. State gaps explicitly; do not activate anything.
- [ ] Run full PostgreSQL pytest, ruff, mypy, migration drift and diff checks; run independent review. No production acceptance claim.
