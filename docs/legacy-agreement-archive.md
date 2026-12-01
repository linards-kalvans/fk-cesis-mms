# Legacy agreement archive

## Scope and status

The legacy archive provides an MMS-side inventory, a trusted normalized artifact import API, and private staff retrieval. It does not contact DocuSeal, export or discover provider artifacts, validate signatures, send mail, or change signing, billing, or agreement lifecycle state. Parent and signed-upload routes are not redirected to this archive. In explicit disabled provider mode, eligible staff agreement PDF and shadow-original routes can read verified archive artifacts under the stricter rules in [DocuSeal offline mode](docuseal-offline-mode.md).

This is a local implementation, not evidence that deployed provider records have been captured. There is no provider export or normalization adapter, deployed-provider evidence, final source reconciliation or delta, or authorization to retire or disable the provider. Do not treat archive metadata or a successful import as proof of preservation completeness.

## Inventory

After the applicable migrations have been applied to the intended database, run the read-only inventory in an authorized environment:

```bash
uv run python manage.py inventory_legacy_agreements --after-id 0 --limit 100
```

The command scans non-local agreements in ascending primary-key order, including historical and failed rows. It emits JSON aggregate counts and `next_cursor`, not identities, provider IDs, filenames, or document contents. Pass a non-null `next_cursor` as the next `--after-id`; stop when it is null. The default limit is 100 and must be positive. Each invocation is bounded to one page; it is not a transactionally frozen snapshot across invocations, so concurrent changes require a later delta and reconciliation.

All counts are page-scoped: `scanned`, `linked_archive_metadata`, `unlinked_archive_metadata`, `multiple_linked_archives`, `missing_external_id`, and `failed_sync` count agreement rows. Linked metadata does not prove that any required artifact exists. `duplicate_external_id` counts duplicate provider/submission groups relevant to IDs on the page, checking matching non-local rows across page boundaries. A blank provider makes that submission ID ambiguous across providers. The same group can appear on multiple pages, so do not sum this field as a global unique-group total. `count_duplicate_external_id_groups()` without an ID filter provides a whole-domain group count for trusted tooling.

This inventory describes MMS records, not the provider's inventory. Missing IDs do not prove that no remote record exists; duplicates require investigation, not automatic owner selection. The Python `inventory_legacy_agreements(*, after_id=0, limit=100)` API also returns per-row state, flags and archive IDs for restricted reconciliation tooling; handle its identifiers as sensitive operational data.

## Capture and replay

Only authorized, trusted offline tooling may prepare `LegacyArtifactCapture` and call `import_legacy_artifact(capture, *, agreement_id=None, dry_run=True)` from `apps.agreements.legacy_archive`. No export parser or batch scheduler is supplied. The caller must independently obtain and normalize the source artifacts and establish their provenance; do not infer classification from agreement state.

Each capture supplies the configured source namespace, stable submission and artifact IDs, kind, classification basis, timezone-aware capture time, byte count, SHA-256 hex digest, and a readable binary source. The valid pairs are `signed`/`provider_attested_signed`, `unsigned`/`provider_attested_unsigned`, `unsigned`/`attested_primary_unsigned`, `evidence`/`provider_attested_evidence`, and `unknown`/`unknown`. The primary classification requires independent attestation of the original; replay cannot silently promote a previously imported generic artifact under the same identity. Provider attestation is classification provenance, not cryptographic signature validation. Each artifact must be nonempty and at most 20 MiB; the API reads bounded bytes and checks the supplied length and hash.

`LEGACY_ARCHIVE_SOURCE_NAMESPACE` defaults to `docuseal`. Set a stable, opaque deployment namespace before capture; it must match the configured value exactly, be 1–32 ASCII letters, digits, dot, underscore or hyphen, and start with a letter or digit. It distinguishes source environments and is not the agreement's `docuseal` provider marker. Do not reuse a namespace for different provider environments or change it casually during a capture.

Dry-run is the default: it validates input, reads and hashes the source, checks association and existing records, and writes nothing. A new valid item returns `would_import`; an existing matching item may return `unchanged`. For publication, explicitly pass `dry_run=False`, reopen or rewind the source after dry-run, and call once per artifact at autocommit scope. Publication inside a caller-owned atomic transaction returns `caller_transaction`; each successful call commits independently. Record outcomes securely and resume by replaying stable keys.

An optional `agreement_id` is an explicit, independently verified association, never a guess. A new link requires a DocuSeal-backed agreement with provider marker `docuseal`, a matching nonempty submission ID, and no competing matching DocuSeal or blank-provider row. Publication revalidates that link under the agreement row lock before writing artifact bytes; other writers are not serialized, so quiesce or explicitly coordinate legacy writers that can delete agreements, change provider submission IDs, or create artifacts before a real reconciliation run. Missing or duplicate IDs need data-owner investigation and disposition. Omitting the ID creates an unlinked archive; later replay cannot silently attach or reassign it. An explicit link survives only while its agreement exists: deleting the agreement detaches the archive, and replay cannot silently restore the link.

Archive identity is `(source_namespace, source_submission_id)` and artifact identity adds `source_artifact_id`. Replay compares size, digest, kind and classification basis and verifies stored bytes. Matching verified content returns `unchanged`; changed metadata or bytes produces a conflict, while missing or corrupt stored bytes fail rather than being overwritten or automatically repaired. Capture time is recorded on initial import but is not part of replay comparison. Investigate `invalid`, `conflict`, or `failed` outcomes and unknown classifications with the data owner; do not silently relabel, overwrite, or expose payloads in logs. `imported` indicates one item was published, not that the source inventory is complete.

## Staff retrieval and preservation

The Django admin's **Mantotie līgumu faili** artifact browser is read-only. Staff require the artifact model's view permission. Its GET download route verifies the stored length and SHA-256, records a document-download audit event, and only then streams the verified file as an `application/octet-stream` attachment with `private, no-store` and `nosniff`. Missing, corrupt, unavailable, or unauditable content is refused; there is no provider fallback. The browser does not expose storage paths, and no parent archive access is provided. Audit retention follows the existing audit policy, not an archive retention guarantee.

Files use opaque names under the private document storage root. Import/replay and admin workflows do not overwrite or delete published artifacts; this is not a storage-level write-once guarantee against privileged operators. Deleting an agreement sets the archive link to null and preserves its artifacts. Do not delete archive rows or private files as routine cleanup: artifact rows cascade if their archive itself is deleted, and a detached archive still needs reconciliation and retention decisions.

Back up the database and private storage together using an operationally consistent procedure, including detached archives and their files. Test restoration in an isolated authorized environment: compare archive and artifact metadata, check file presence, byte counts and hashes, and exercise a permissioned audited download without disclosing content. A database-only restore or storage-only restore is insufficient.

Publication attempts clean up files only when they can establish that no committed row references them. A crash, storage failure, or uncertain commit can still leave orphan files or missing references. Reconcile storage objects against database references securely after failures and after restore; investigate discrepancies and retain uncertain files until ownership and recovery decisions are authorized. Do not blindly delete unreferenced objects or overwrite corrupt artifacts. No automated orphan reconciliation or retention/purge policy is supplied.

## Outstanding gates

Before any cutover or provider retirement, obtain authorization for a capture exercise and supported export normalization; inventory the deployed source and MMS; reconcile source records and artifacts to a protected manifest with owner dispositions for missing IDs, duplicates, unknowns, conflicts and detached items; perform a final delta after controlling ongoing changes; and demonstrate a tested database-and-private-storage restore. Deployed-provider evidence and final reconciliation remain outstanding. Cutover, creation cutoff, provider disablement and retirement each require their own explicit authorization; this implementation grants none.
