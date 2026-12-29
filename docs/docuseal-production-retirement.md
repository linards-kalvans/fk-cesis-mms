# Save DocuSeal agreements in MMS and retire DocuSeal on PROD

**Production runbook · 29 December 2026 · Pending production verification and approval**

Keep DocuSeal online through the final export and reconciliation. The [DEV pilot](archive/acceptance/2026-12-01-weasyprint-legacy-archive-dev-pilot.md) saved and verified six generated PDFs and demonstrated offline staff access. PROD coverage, the deployed image and recovery have yet to be verified.

The [export command](../apps/agreements/management/commands/export_legacy_documents.py) links original generated PDFs to existing agreements in MMS private storage. It preserves agreement state and the historical backend. FK Cēsis collected signatures separately through eParaksts. **A generated PDF cannot prove a signature.** Locate and account for signed originals separately. Parent access and existing signed uploads remain unchanged.

## Before running a production export

Resolve these issues and rehearse the reviewed version on DEV before even a production dry run. A dry run contacts DocuSeal and downloads private documents.

- Protect the API token. The current downloader sends it to returned document and audit URLs without checking their origin. Require a verified API origin before sending credentials and reject unexpected redirects.
- Establish a complete source inventory independently. The exporter starts from MMS rows with nonempty provider and external ID fields. It picks the first PDF or otherwise the first document. Check provider identity, confirm the one-original-per-submission assumption, and account for additional files and DocuSeal-only submissions.
- Protect manifests and plan for interrupted runs. The current command prints the full manifest even with `--manifest` and writes it only at the end. Individual artifacts commit independently. Rehearse recovery from a partial import and ensure logs cannot expose identifiers, filenames, signed URLs or credentials.

Obtain explicit approval for production capture and classification. Record separate decisions for the creation cutoff, offline activation and retirement. This guide grants no approval.

## 1. Check the deployed MMS environment

Run from the application directory in the intended production environment. Confirm the image revision, target database, persistent private storage and production DocuSeal configuration without printing secrets. Back up the MMS database, private storage and DocuSeal data before changes.

```bash
uv run python manage.py help export_legacy_documents
uv run python manage.py help inventory_legacy_agreements
uv run python manage.py showmigrations agreements
```

Confirm that `0010_legacy_archive` and `0011_attested_primary_unsigned` are applied. Keep provider access enabled with the correct API URL, key and numeric template ID. Check for an existing production archive namespace before setting one. Use the same stable namespace for capture, replay, web and workers. For a fresh production archive an example is `LEGACY_ARCHIVE_SOURCE_NAMESPACE=docuseal-prod`. Never reuse DEV's namespace.

## 2. Compare MMS and DocuSeal inventories

```bash
uv run python manage.py inventory_legacy_agreements --after-id 0 --limit 100
```

Repeat with each returned `next_cursor` as `--after-id` until null. Counts are page-specific and duplicate groups can recur. Use the restricted [inventory API](legacy-agreement-archive.md#inventory) for row-level reconciliation. Compare against the independent production DocuSeal inventory, including historical records. Record owner decisions on missing or duplicate IDs, failed syncs, detached archives and unmatched documents in a protected manifest.

## 3. Dry-run and inspect

Use a fresh, access-restricted, persistent directory for each run. Replace the example path below. The command overwrites existing manifest files. Keep errors in the restricted environment too.

```bash
umask 077
uv run python manage.py export_legacy_documents \
  --manifest /secure/docuseal-prod-dry-run.json > /dev/null
```

For a pilot, add `--agreement-id` followed by a verified MMS agreement ID. Repeat the flag for multiple IDs. For approved audit evidence capture, add `--include-evidence` consistently to dry run, publication and replay. It downloads an audit log only when the submission supplies a URL.

Review every manifest row, including evidence results. A successful process exit alone cannot establish completeness.

| Result or flag | Operator action |
| --- | --- |
| `would_import` | Confirm association, source, classification and expected file before writing. |
| `unchanged` | Existing bytes and metadata matched. Include in reconciliation. |
| `completed_submission` | Review with the owner before applying. The exporter assigns generic unsigned status, which cannot serve as an offline primary PDF. |
| `no_documents`, `not_pdf`, `error`, `invalid`, `failed`, `conflict` | Investigate and resolve or document an explicit owner disposition. Never overwrite or silently relabel an artifact. |

Confirm that each proposed `attested_primary_unsigned` file is the original generated PDF. The exporter assigns this basis whenever status differs from `completed`, including missing status. Stop on ambiguous provenance. Use explicit reviewed IDs to exclude unresolved rows from publication.

## 4. Publish and replay

Use the full-batch example only after clearing the whole selection. Preserve the same namespace, selection and evidence options throughout.

```bash
uv run python manage.py export_legacy_documents --apply \
  --manifest /secure/docuseal-prod-import.json > /dev/null

uv run python manage.py export_legacy_documents \
  --manifest /secure/docuseal-prod-replay.json > /dev/null
```

Expect `imported` or `unchanged` for approved items on publication and `unchanged` on replay. If interrupted, preserve existing evidence, investigate the failure and dry-run again with a fresh manifest path. Compare counts, identities, sizes and SHA-256 digests with both inventories. Resolve discrepancies before proceeding.

## 5. Finish capture and prove recovery

1. After creation-cutoff approval, set `AGREEMENT_DOCUMENT_MODE=local` and `AGREEMENT_DOCUSEAL_CREATE_ENABLED=false` consistently on web and workers. Restart affected services. Keep provider reads available.
2. Coordinate a pause in legacy changes, resolve outstanding signing sessions and reconcile queued, failed and stale jobs. Disabled mode blocks legacy signing, handover and sync.
3. Repeat both inventories, capture the final changes and replay with fresh manifest paths. Obtain owner sign-off on coverage and exceptions.
4. Back up the database and private storage together. Restore both in an isolated authorized environment. Verify archive links, detached items, file presence, sizes, hashes and audited downloads. Rehearse the offline checks below on the restore.

## 6. Activate offline mode and verify

After separate offline approval, apply these settings to web and workers, substituting the exact capture namespace. Restart both.

```dotenv
AGREEMENT_DOCUMENT_MODE=local
AGREEMENT_DOCUSEAL_CREATE_ENABLED=false
AGREEMENT_PROVIDER_MODE=disabled
LEGACY_ARCHIVE_SOURCE_NAMESPACE=docuseal-prod
```

If shadow originals are required, configure the independently verified previous API-base fingerprint as described in [DocuSeal offline mode](docuseal-offline-mode.md).

- Check authorized staff access at `/admin/agreements/legacyagreementartifact/` and agreement previews and downloads. Verify audit events and denial without the required permissions, including `agreements.view_legacyagreementartifact`.
- Check generated and sent agreements open the original PDF. On signed agreements without an archived signed file, verify the generated-copy notice, `-genereta-kopija.pdf` suffix and `X-Agreement-Copy: generated-unsigned` header.
- Verify local generation, blank preview, signing and existing signed uploads using approved test records. Confirm no unexpected provider traffic or unresolved jobs.

**Retire DocuSeal only after owner and operations acceptance and explicit shutdown approval.** Retain recovery data under the approved retention policy. If checks fail, pause retirement, preserve the source and reconcile changes before any separately authorized re-enablement.
