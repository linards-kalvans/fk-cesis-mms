# Legacy archive — dev capture pilot and reconciliation, 2026-12-01

## What was run

- Deployed the `dev` branch image (`ghcr.io/linards-kalvans/fk-cesis-mms@sha256:9a194386…`,
  built 2026-12-01T10:37Z) to the dev stack (`members.mplytics.eu`) through the
  Ansible `local_vm` inventory. Compose project and `.env` were re-rendered; no
  other configuration drifted (check mode showed only the two expected changes).
- Migrations `0008_agreement_pdf_shadow` … `0011_attested_primary_unsigned`
  applied on dev during web startup.
- Set `LEGACY_ARCHIVE_SOURCE_NAMESPACE=docuseal-dev` in the Ansible role and
  `local_vm` inventory before any capture, so dev and prod identities cannot
  collide (they are separate DocuSeal instances whose submission IDs overlap).
- `AGREEMENT_PROVIDER_MODE` stays `docuseal`; `AGREEMENT_DOCUMENT_MODE` is not
  set. DocuSeal creation, signing and shadow comparison are unchanged.
- Dev smoke suite: **21/21 passed** after deployment.
- Read-only inventory: `inventory_legacy_agreements` paginated to
  `next_cursor=null`.
- Read-only source inventory: DocuSeal `GET /submissions` with
  `archived=true|false`, `status` and `after` cursor. Aggregate counts only.
- Capture pilot: `scripts/pilot_legacy_capture.py`, `dry_run=True` only. No
  archive rows, artifacts, private files or storage objects were written.

## Results — MMS side (dev)

`{"scanned": 11, "linked_archive_metadata": 0, "unlinked_archive_metadata": 11,
"multiple_linked_archives": 0, "duplicate_external_id": 0,
"missing_external_id": 5, "failed_sync": 0, "next_cursor": null}`

Agreements: 11 non-local rows — 10 `signed`, 1 `sent`; all `document_backend=docuseal`;
6 carry an external submission ID (61, 62, 63, 72, 73, 74); 5 are paper-path rows
with no provider and no external ID. No row has a stored signed artifact or
generated document.

## Results — DocuSeal side (dev)

74 submissions: 73 `pending`, 1 `completed`, 0 archived. `audit_log_url` and
`completed_at` present only on the completed submission (#19).

## Reconciliation findings

1. **MMS `signed` does not mean provider-completed.** Six MMS rows carry
   DocuSeal submission IDs (61, 62, 63, 72, 73, 74); DocuSeal reports all six as
   `pending`, with no `completed_at`, no audit log and no signed document. Five
   of those six are marked `signed` in MMS. No signed artifact can be captured
   for them, and MMS state is not evidence of provider completion.
2. **The source holds a completed submission MMS does not reference.** DocuSeal
   #19 is completed with an audit log, but no MMS agreement points at it. It
   imports as an unlinked archive pending an owner decision.
3. **Five MMS rows are invisible to any provider match** (paper path, empty
   provider, no external ID). Their documents exist only on paper; there is
   nothing to capture from DocuSeal.
4. Duplicate external IDs: none in this dataset.

Dev is test data, so these are mechanism findings, not a completeness result
for the club's real records.

## Capture pilot (dry run)

| Submission | Kind / basis | Bytes | Outcome |
| --- | --- | --- | --- |
| 19 (completed, unlinked) | `signed` / `provider_attested_signed` | 116706 | `would_import` |
| 74 (pending, linked to agreement 11) | `unsigned` / `provider_attested_unsigned` | 196613 | `would_import` |

Both payloads begin with `%PDF-` and hashed cleanly. SHA-256 recorded in the
pilot output.

## Adapter findings for the real capture tool

- **Artifact identity must be bounded.** DocuSeal's internal storage key in the
  document URL is 144 characters; `LegacyAgreementArtifact.source_artifact_id`
  allows 128. The pilot uses the provider's stored-file token (64 hex) instead.
  A capture adapter must apply the same bounded, stable mapping or every import
  returns `invalid_capture`.
- **The provider URL token is not a content digest.** Recomputing SHA-256 of the
  served bytes did not match the hex token in the document URL, so hash
  verification must come from the capture itself, not the provider address.
- **Unsigned originals remain unavailable.** `GET /submissions/{id}/documents`
  returns the final signed file for completed submissions and a partially
  filled file for pending ones. Neither is the independently attested original
  primary, so `attested_primary_unsigned` cannot be sourced from the API. Rows
  requiring that basis will fail closed in offline mode unless the originals are
  captured from DocuSeal's own storage or MMS keeps its own rendered originals.

## Offline acceptance (2026-12-01, dev)

Dev was switched to the offline posture through Ansible
(`AGREEMENT_PROVIDER_MODE=disabled`, `AGREEMENT_DOCUMENT_MODE=local`) after the
export.

**Export (published).** `export_legacy_documents --apply` imported six
DocuSeal-generated PDFs, each linked to its MMS agreement:

| Agreement | Submission | State | Bytes | Outcome |
| --- | --- | --- | --- | --- |
| 1 | 61 | signed | 95188 | imported |
| 2 | 62 | signed | 100381 | imported |
| 3 | 63 | signed | 94927 | imported |
| 9 | 72 | signed | 196963 | imported |
| 10 | 73 | signed | 196839 | imported |
| 11 | 74 | sent | 196613 | imported |

All six are `unsigned` / `attested_primary_unsigned` — in this deployment
DocuSeal only generated the PDF; signatures were collected manually in the
Latvian eParaksts portal. Six artifacts re-verified byte-for-byte on read
(`read_verified_pdf_artifact`, 6/6).

**System checks with the provider disabled**

- `provider_disabled() == True`; `create_submission` and `sync_submission`
  raise `AgreementPlatformDisabledError`. No provider call is attempted.
- Staff agreement PDF for the `sent` agreement (11): **HTTP 200**,
  `application/pdf`, `Content-Disposition: attachment`,
  `Cache-Control: private, no-store`. Served from the archive, audited
  (`document_previewed` / `document_downloaded`, `document_backend=legacy_archive`).
- Staff agreement PDF for a `signed` agreement (1): **HTTP 404**. Fail-closed by
  design: the offline route requires a `signed` / `provider_attested_signed`
  artifact and none exists.
- Archive browser `/admin/agreements/legacyagreementartifact/` and its audited
  download route: HTTP 200.
- Full smoke suite in offline mode: **21/21 passed**, including the agreement
  preview, which now renders locally with WeasyPrint (3 pages).
- Local blank preview took ~6.7 s on first render versus ~3.4 s for the
  provider-backed path — first-hit render cost, worth profiling before cutover.

**Consequence.** Only 1 of 11 legacy agreements can be read offline. The other
ten are `signed` rows whose signed PDFs live in eParaksts / club storage and were
never ingested into MMS (five of them never had a provider PDF at all). The
archive is behaving correctly; the missing input is the eParaksts-signed
artifacts.

## Generated-copy fallback (policy change, deployed 2026-12-01)

Owner decision: when a signed agreement has no signed artifact, staff must still
reach the archived generated PDF, clearly labelled so it can never be mistaken
for the signed document. Implemented on `dev` in `a7e3d6a`
(`feat(agreements): serve archived generated copy for signed legacy rows`) and
deployed to dev as image `sha256:37373590…` (CI build of `a7e3d6a`).

Policy as deployed:

- `select_staff_pdf_artifact()` is disabled-mode only; enabled provider mode
  still proxies the provider and never reads the archive.
- `signed` / `superseded` / `discontinued` (and `void` with `signed_at`) prefer a
  unique `signed` / `provider_attested_signed` artifact. Only when zero exist
  does it serve the unique `unsigned` / `attested_primary_unsigned` artifact as
  a generated copy. Duplicate candidates of either kind still fail closed (404).
- The copy is labelled four ways: filename suffix `-genereta-kopija.pdf`,
  header `X-Agreement-Copy: generated-unsigned`, `served_copy=generated_unsigned`
  in the audit metadata, and a Latvian notice on the admin change page.
- Local-backend rows, the shadow-original route and `generated` / `sent` rows are
  unchanged.

Live verification against the dev archive after deployment:

| Agreement | State | Result |
| --- | --- | --- |
| 1 | signed | 200, `X-Agreement-Copy: generated-unsigned`, `…-fkc-2026-001-genereta-kopija.pdf` |
| 2 | signed | 200, same header, `…-fkc-2026-002-genereta-kopija.pdf` |
| 11 | sent | 200, no copy header, `…-fkc-2026-011.pdf` |

Audit rows confirm the split: 264/265 carry `served_copy=generated_unsigned`,
266 (the `sent` row) does not. Full smoke suite after deployment: **21/21**.

## Open gates (unchanged)

- Six generated artifacts are published on dev (2026-12-01) and now serve behind
  the labelled generated-copy fallback. No signed (`provider_attested_signed`)
  artifact exists anywhere: the eParaksts-signed PDFs were never collected into
  MMS or DocuSeal, so a signed agreement never has a signed PDF to prefer.
- DocuSeal document URLs are short-lived signed links and their storage token
  changes between requests, so artifact identity cannot come from the URL.
  `export_legacy_documents` uses the provider's document position
  (`document-<n>`), which makes a provider re-render replay as a conflict rather
  than a silent second artifact.
- `LEGACY_ARCHIVE_SHADOW_API_BASE_FINGERPRINT` is unset, so offline
  shadow-original reads still fail closed by design.
- Prod (`main`) does not contain the archive, local generation or offline-mode
  code, and prod MMS was neither inspected nor captured. Prod needs its own
  namespace, its own source inventory (separate DocuSeal instance and
  credentials) and its own data-owner dispositions.
- No backup/restore rehearsal of database plus private storage has been run.
