# DocuSeal offline mode

## Status and configuration

This is a code-only implementation. `AGREEMENT_PROVIDER_MODE` defaults to `stub`, `AGREEMENT_DOCUMENT_MODE` defaults to `local` for new agreements (the model default remains `docuseal` for historical rows), and `AGREEMENT_DOCUSEAL_CREATE_ENABLED` defaults to `true`. Existing deployments may explicitly configure different values. No deployment, activation, shutdown, re-enable, or release approval follows from this implementation.

For a separately authorized offline activation, configure web and workers consistently with `AGREEMENT_PROVIDER_MODE=disabled` and explicitly set `AGREEMENT_DOCUMENT_MODE=local` for new local documents and the local blank preview. The creation cutoff `AGREEMENT_DOCUSEAL_CREATE_ENABLED=false` is a separate control, not a substitute for disabled mode. Apply the additive `agreements/0011_attested_primary_unsigned` migration to the intended database before using the new classification; it changes choices, not existing classifications. Set `LEGACY_ARCHIVE_SOURCE_NAMESPACE` to the exact stable namespace used for capture. For offline shadow-original reads, set `LEGACY_ARCHIVE_SHADOW_API_BASE_FINGERPRINT` to the independently verified fingerprint of the previous DocuSeal API base, not a new URL, credential, or guessed value. The stored fingerprint is SHA-256 of the canonical API base: lowercase scheme and host, omitted default port, preserved path with trailing slashes removed. It must match each shadow's recorded DocuSeal provenance exactly; an empty or mismatched setting fails closed. Handle the provenance and verification evidence as restricted operational records.

## Fence and document selection

Disabled mode refuses provider create, sync, archive, document and template operations without falling back to stub or transport; webhook verification refuses events. Legacy handover and signing are blocked before side effects, as is voiding a legacy agreement with an external ID when its remote archive cannot be performed. Staff retry and sync requests are refused. Local generation, existing signed uploads and parent access retain their existing behavior. A disabled legacy preview cannot serve an old cache or queue a remote refresh. New shadow forwarding, retries and delayed shadow work are blocked; an existing local shadow PDF remains readable under its normal staff checks.

Queued legacy provider jobs that reach a disabled worker fail rather than claim success or change provider state. The disabled error is non-transient at the application boundary, but django-q may retry a failed job once under the configured `max_attempts=2`; inspect and reconcile failed and stale jobs rather than interpreting a retry as permission to contact the provider.

Offline staff agreement PDF routes require their existing staff authorization and `agreements.view_legacyagreementartifact`. They select exactly one artifact from an explicitly linked DocuSeal-backed agreement, matching configured source namespace and submission ID:

| Agreement state | Selection |
| --- | --- |
| `signed`, `superseded`, `discontinued` | Prefer `signed` / `provider_attested_signed`; if no eligible signed candidate exists, serve the unique `unsigned` / `attested_primary_unsigned` as a generated copy. |
| `generated`, `sent` | Require the unique `unsigned` / `attested_primary_unsigned`; it is not labelled as a copy. |
| `void` | If `signed_at` is present, use the signed-state selection above; otherwise unavailable. |
| Other states | Unavailable. |

Exactly one candidate at the selected priority is required. Multiple signed candidates fail closed rather than falling back; multiple unsigned candidates also fail closed. A selected signed artifact with missing, corrupt, unavailable, or nonfunctional PDF bytes does not trigger an unsigned fallback. Missing candidates and identity mismatches likewise fail closed. The fallback applies only to staff agreement PDF reads in disabled mode for `document_backend=docuseal` with the `docuseal` provider marker, not to local-backend rows, shadow-original reads, or online provider mode. Online reads continue to stream from the provider.

The generated-copy response appends the ASCII suffix `-genereta-kopija` before `.pdf` in its `Content-Disposition` filename and includes `X-Agreement-Copy: generated-unsigned`. Its redacted preview or download audit metadata includes `served_copy: "generated_unsigned"`; it excludes filenames, source identifiers, personal data and contents. The agreement admin change page displays a Latvian generated-unsigned-copy notice above the preview iframe when archive selection identifies a fallback; the notice uses archive state without contacting the provider or reading bytes. The actual read still verifies the PDF and requires successful audit. A signed artifact and a normal generated or sent document carry no copy marker. Serving a copy does not change agreement state and is not evidence of a signature.

Shadow-original reads additionally require the shadow's saved submission ID, recorded DocuSeal mode and provider identity, and the verified previous API-base fingerprint. Historical linked agreements are eligible; they need not be current. Only the independently attested unsigned primary is eligible, never a signed substitute. Stub or unknown provenance, missing or multiple candidates, mismatched identities, missing or corrupt bytes, and nonfunctional PDFs fail closed. No PDF is reconstructed from agreement state. Detached artifacts are available only through the archive browser, subject to its permissions and verification.

The new `unsigned` / `attested_primary_unsigned` pair requires independent attestation of the original primary PDF; generic `unsigned` / `provider_attested_unsigned` is not sufficient. Import replay compares kind and classification as well as digest and size: an already imported generic artifact cannot silently be promoted by replaying the same artifact identity with the stronger classification. A conflict requires an explicit, authorized reconciliation decision; do not overwrite or relabel it silently. Provider attestation is not cryptographic signature validation. See [legacy agreement archive](legacy-agreement-archive.md) for capture, immutability, and recovery boundaries.

Archive-backed reads verify size, hash and a functioning PDF before serving. They require a successful redacted audit event; audit failure refuses the bytes. Responses use private, no-store and nosniff headers, with existing inline/attachment and framing rules. These routes do not add parent archive access or expose provider URLs. Archive-browser downloads retain their separate attachment behavior.

## Local verification (2026-12-01)

Full suite on freshly migrated, isolated PostgreSQL 18: **3,431 passed, zero skipped or failed**. Ruff, mypy (546 source files), migration drift and diff checks passed. Independent review approved the implementation and follow-up fixes. No browser, deployed-image, live-provider capture, or backup/restore acceptance was run for this checkpoint.

## Operational sequence and gates

Tests alone satisfy no rollout phase or exit gate. Before any activation, obtain separate authorization for source capture and normalization; inventory the deployed source and MMS; preserve a protected manifest and reconcile records, artifacts and exceptions with owner dispositions, including missing or duplicate IDs, unknown classifications, conflicts and detached items. Coordinate or quiesce legacy writers and sessions, reconcile outstanding jobs, then capture and reconcile the final delta. Back up the database and private storage together and demonstrate an isolated restore with verified metadata, hashes and permissioned audited access. Record evidence without exposing document contents or credentials.

Validate the exact candidate and its configuration, document-owner and operational acceptance, browser and signing workflows, and security/runtime requirements as applicable. Obtain explicit, separate approvals for creation cutoff and offline activation after the evidence and exceptions are reviewed. Provider shutdown or retirement is a separate decision and is not authorized here. Rollback or re-enablement is also a separate operator decision requiring its own authorization and reconciliation; do not infer either from this guide or from passing tests.
