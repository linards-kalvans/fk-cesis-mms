# Persistent W2 dev application handoff

The local candidate builds on `dev` at `61d7af718777a0d7b52b176db03fe162e95e42a5`. It targets the agreed held and test profiles for the synthetic environment. No live operation, grant change, publication or deployment is included.

## Image and upgrade boundary

Use one approved immutable MMS registry manifest digest (`sha256:` followed by 64 lowercase hex characters) for both services. **Digest pending publication and independent image verification.** The base commit, a local dependency image and a mutable tag cannot identify this working tree. Verify the image contains these changes with `python manage.py help check_w2_dev` and the real preflight. An unknown command or any nonzero result must stop startup. Earlier releases can silently ignore the configuration variable and cannot be started with these profiles. Keep W2 disabled on existing installations which omit it. Their empty mappings, empty series, memory-only synthetic sink and disabled gate defaults remain available. Explicit invalid advisory thresholds now fail at settings import.

No new migrations. Application leaves verified on a clean PostgreSQL 18 database follow.

| App | Leaf |
| --- | --- |
| billing | `0036_receipt_source_history` |
| core | `0024_reconciliation_intelligence` |
| accounts | `0006_emailverificationcode_origin_session_key` |
| addresses | `0003_vzd_weekly_import_schedule` |
| agreements | `0011_attested_primary_unsigned` |
| documents | `0007_medicalpermit` |
| members | `0012_memberexporttemplate` |
| registrations | `0014_applicationcorrectionmessage_resolution` |
| django_q | `0019_alter_task_options_alter_ormq_key_alter_ormq_lock_and_more` |
| Django | admin 0003, auth 0012, contenttypes 0002, sessions 0001 |

Review the [DEC-6 upgrade](w2-dec-6-operations.md#access-and-setup) and [recovery runbook](w2-recovery.md) before migration. Check historical due-month assumptions before 0016. Resolve an existing TEST Bank Importers group before 0027. Pause all writers for source backfill. Do not reverse migrations over populated data. Doing so can remove recovery holds, encrypted originals, account bindings or durable source history. The 0036 data backfill has a no-op reverse. Keep the matched pre-change backup, release, queue inventory, private files and key versions. A rollback after new activity needs reconciliation and an authorized isolated restore.

## Inputs shared by web, worker and operator commands

Mount `W2_TEST_CONFIG_FILE=/run/secrets/w2.json` read-only. Use a regular root-owned file, GID 10001, mode 0440, in a root-private host directory. The non-root process needs search access to the mount's parent in the container. No symlinks. Use an absolute canonical path. The file is a UTF-8 object up to 1 MiB. Duplicate and additional properties are rejected. Supply exactly these mappings.

| Required property | Contents |
| --- | --- |
| `NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES` | Synthetic source IDs to printable staff labels up to 255 characters. Include at least one source outside the statement map for manual receipts. |
| `NATIVE_INVOICE_TEST_STATEMENT_ACCOUNTS` | Subset of those sources to distinct synthetic accounts. Case variants collide. |
| `NATIVE_INVOICE_TEST_FIDAVISTA_KEYS` | At least one statement source to its independent 32-byte secret encoded in 64 lowercase hex digits. Unkeyed statement sources use camt. |
| `NATIVE_INVOICE_TEST_EVIDENCE_FIXTURES` | String document ID to a nonempty object mapping synthetic evidence source IDs to `verified_zero` or `unknown`. Only the former can support a correction. |
| `NATIVE_INVOICE_TEST_TERMINATION_FIXTURES` | String billing record ID to synthetic termination source ID. |

IDs for sources and accounts start with an ASCII letter or digit and may continue with ASCII letters, digits or `._:-` up to 255 and 64 characters respectively. Database IDs are positive decimal strings without leading zeros. Evidence sources are independent of bank sources. Start both fixture maps as `{}`. Leave register quarantine empty. Use the [synthetic setup](reference/w2-dev-synthetic.md) and [staff permission matrix](reference/w2-dev-roles.md). Never guess IDs. Private operator attestation remains necessary because signed agreement linkage and a verified synthetic address cannot establish the provenance of every field. Check the manifest again after restores. Removing allowlists closes evidence operations.

Use `DJANGO_DEBUG=false`, a private Django secret of at least 50 characters, a stable Fernet OCR key, an HTTPS origin for `SITE_URL`, and an independent `W2_PAYER_KEY` of 64 lowercase hexadecimal characters. Outside persistent dev an empty payer key disables recognition. Preserve the Django, OCR, payer and per-source keys and mappings under separate versioned encrypted custody. Never regenerate on restart. An encrypted original or source binding may detect some key changes, but a new well-formed secret alone cannot prove continuity. Verify the independently authenticated recovery checkpoint. Keep the existing defaults for `W2_EXCESS_MIN` (10, positive with up to eight integer and two fractional digits), `W2_EXCESS_RATIO` (0.25, greater than zero through one, up to ten fractional digits) and `W2_REVIEW_DAYS` (14, integer 1 through 36500).

Set native-only true, Invoice Ninja URL and key empty, `INVOICE_PROVIDER_MODE=stub`, `BILLING_AUTOSEND_ENABLED=false`, `NATIVE_INVOICE_SERIES=TEST-DEV` and all six `NATIVE_INVOICE_TEST_{DELIVERY,CORRECTIONS,RECONCILIATION,PARENT_BALANCES,REGISTER,STATEMENT_IMPORT}_ENABLED` flags true. Set the W2 switches explicitly using true/false or 1/0.

| Switch | held | test |
| --- | --- | --- |
| W2_NATIVE_ONLY | true | true |
| W2_FINANCIAL_PAUSED and W2_RECOVERY_REQUIRED | true | false |
| W2_OPERATIONS_READY, W2_ISSUANCE_ENABLED and W2_DELIVERY_ENABLED | false | true |
| Database hold | permitted and retained | forbidden |

Mount `/app/private-uploads` privately at mode 0700 owned by the app process. Set `W2_TEST_MAIL_DIRECTORY=/app/private-uploads/w2-mail`. Keep both paths separate from all media and static roots. The command creates only that child at 0700. Existing unsafe directories are refused. TEST invoices persist in the database with canonical PDFs. Statement originals are encrypted in the database and retain the existing six-calendar-month expiry and authorized purge procedure. The native sink writes private 0600 MIME files for verified synthetic recipients, without SMTP or automatic retries. These files persist until separately authorized removal. Agree retention before use, include them in backups, investigate temporary files after interruptions and never serve the volume. Nonbilling mail settings remain unchanged. Enforce independent outbound isolation and a controlled nonbilling mail sink.

## Startup and restore order

Stop old workers, drain jobs, close ingress and isolate egress. Inspect schedules and queued work privately. Keep prior binaries disconnected. Do not replay a restored queue. After taking and independently verifying backups, use these commands in the held environment.

```sh
python manage.py check_w2_dev --expected-mode held --pre-migrate
python manage.py migrate --noinput
python manage.py check_w2_dev --expected-mode held
python manage.py w2_recovery status
```

The first invocation validates process settings, key formats, the mounted file, origin and private directories without database access. Run migrations once. For a restore, create the persistent interlock with `python manage.py w2_recovery hold` as soon as the hold table is available, before any web or worker startup. Keep both process stops set throughout. A restored database cannot identify itself. Follow the [checkpoint and restore procedure](w2-recovery.md#restore-and-post-backup-reconciliation) including `python manage.py w2_recovery verify /secure/checkpoint.json`, independent later-activity reconciliation and a separately authorized release. Startup never removes a hold.

Run the complete command separately before Gunicorn and qcluster. It checks migration history and pending migrations, receipt and import history, statement bindings, retained originals, receipt and quarantine associations, active payer links with retained statements, fixture ownership, invoice digests and sequences, private mail permissions and recipient headers, and recovery holds. The offline recovery checkpoint separately compares fingerprints of the covered domain tables and complete file trees. Use it for missing MIME files, message content changes and payer key continuity after original expiry. Keep workers stopped during recovery even if held preflight succeeds. Unrelated jobs can still run. After explicit TEST release use `python manage.py check_w2_dev --expected-mode test` before each process. Restart both with identical inputs after any authorized change. Preflight cannot compare two independent hosts or prove host backups and egress controls.

## Local delivery evidence

The infrastructure candidate's Compose template passes the five-map file path, six TEST gates, series, sink, thresholds, native controls and legacy fence to both services. Its web command runs the pre-migration check and then the full check after migration. Its worker runs the full check before qcluster. This comparison used source templates only. The actual Vault contents, target ownership, active queue, existing families, staff identities and image digest remain unverified.

Local commands used the existing locked Python environment with `UV_CACHE_DIR` under temporary storage, `PYTHON_DOTENV_DISABLED=1`, stub invoice, agreement and OCR providers, empty legacy credentials, `W2_STRICT_ACCEPTANCE=1` and separate disposable PostgreSQL 18 databases selected by `DATABASE_URL`. No shared queue or external service was attached.

| Command | Observed result |
| --- | --- |
| `uv run --no-sync python manage.py migrate --noinput`, `migrate --check`, `makemigrations --check --dry-run`, `check` | Clean migration, no pending changes or system check errors |
| `uv run --no-sync ruff check .`, `uv run --no-sync mypy .`, `git diff --check` | Passed |
| `bash scripts/w2_dev_smoke.sh` | Passed with current source, real read-only Docker volume, non-root runtime, PostgreSQL, WSGI import and qcluster. Pre-migration accepted an empty database. Full startup refused billing 0035 and refused TEST with a persistent hold. Held startup, checkpoint and worker checks succeeded. |
| `bash scripts/w2_rehearse.sh` | Existing isolated D9 rehearsal passed logical restore, base backup verification, WAL restore, checkpoint mismatch refusal, web and worker hold, interrupted acceptance and no resend. Uses D9 synthetic settings separately from the mounted contract smoke. |
| `docker run --rm --network none fk-cesis-mms:shadow-candidate python manage.py help check_w2_dev` | Previous local image reported unknown command. The smoke script uses only its dependencies with current source copied into a disposable container. |

The tests validate synthetic behavior. They provide no authorization for real billing, bank access, SMTP, rollout, changes to access grants or recovery release.

### PostgreSQL regression results

All 4,966 collected cases passed across two runs. An early `uv run --no-sync pytest -q` during editing had 45 failures and 4,847 passes, including stale imports, an obsolete error assertion, a cursor cleanup problem and the statement download test. The fresh `uv run --no-sync pytest -q -x --tb=short` passed 3,764 cases before reaching the new lifecycle test. Its original URL used an import ID that coincided with the original's ID on an empty database. The test now uses the original's primary key and asserts the exact rendered Hub link. The focused `uv run --no-sync pytest -q tests/acceptance/w2_dev/test_lifecycle.py` passed. The following continuation on a fresh isolated database ran the corrected test and every later node in collection order, with 1,202 passes. The split was a test-only fix. To repeat the entire suite from scratch, run `uv run --no-sync pytest -q`.

```sh
uv run --no-sync python - <<'PY'
import pytest
class Resume:
    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self,items):
        start=next(i for i,t in enumerate(items) if t.nodeid.startswith("tests/acceptance/w2_dev/test_lifecycle.py"))
        assert start==3764, start
        del items[:start]
raise SystemExit(pytest.main(["-q","--tb=short"],plugins=[Resume()]))
PY
```

The independent review reproduced receipt amount corruption, swapped quarantine associations and payer key drift on retained statements. Regression tests and an independent recheck confirmed the refusals. The remaining cases requiring independent controls are listed above.

Run the separately collected Chromium suite with `uv run --no-sync pytest -q tests/acceptance/dec6_browser.py`. All 10 tests passed on standalone runs including 1440 × 900 and 390 × 844 search journeys. One overlapping run with other suites timed out waiting for desktop search results. The final standalone run passed in 50.50 seconds. Warnings included the absent local collected static directory and the WeasyPrint fontTools fallback.

## TEST-DEV email to verified guardians

Set `INVOICE_FROM_EMAIL` to an address authorized by the SMTP relay for native
invoice messages, including batch sends. A blank or missing value uses
`DEFAULT_FROM_EMAIL`. Restart the app after changes. Login and registration
messages keep their usual sender. This setting does not enable delivery or
change SMTP credentials. Local billing has [separate delivery settings](local-billing.md#invoice-email).

Leave `W2_DEV_SMTP_VERIFIED_FROM` empty to keep TEST-DEV invoices local. With a
timestamp set, **any verified owner** on the isolated TEST-DEV instance can
receive the original PDF by real email. There is no mailbox allowlist or
forwarding. Each invoice goes to one current guardian. Use synthetic families
whose inboxes you control. Check their PDF contents, including any printed
child ID. Do not copy production data into this environment.

1. Use the existing native-only TEST-DEV configuration, HTTPS SITE_URL and
   financial gates. Set `DJANGO_DEBUG=false` and configure Django's SMTP
   email backend with TLS or SSL, the sender and relay credentials privately.
   This backend also carries registration and login messages. Verify normal
   OTP mail with a controlled mailbox. A clean instance is simplest. If
   browser-visible debug links were previously enabled, retire old sessions
   through the approved operator procedure before rehearsal.
2. Once every process uses secure login mail, record that instant as
   `W2_DEV_SMTP_VERIFIED_FROM` in ISO 8601 with timezone (UTC suffix Z
   or explicit offset). Use the same fixed value across restarts and services.
   Re-establish the cutoff after any return to debug or test authentication.
   Run the normal held and test startup checks. Preflight checks configuration
   offline. It cannot verify relay reachability or mailbox delivery.
3. For each family, verify the guardian's address via /register/ after the
   cutoff. Older challenges and ordinary login links without a claimed
   address cannot enable email. A missing or mismatched name, stale preview,
   unverified address or changed owner blocks sending. Verified .invalid
   addresses always use the local sink. The original signed document stays
   unchanged. No migration or new permission is required.
4. Use the individual delivery page or Rēķini → Testa rēķinu piegāde.
   Inspect each recipient and the SMTP warning. Confirm within 15 minutes.
   The server rechecks the signed preview and reserves one attempt per
   invoice. HTTP submission is synchronous. SMTP socket waits are limited
   to five seconds each. After 12 seconds the batch defers remaining rows.
   Reopen the unsent list for a fresh preview. Set the web worker and proxy
   timeout above measured delivery times. A socket timeout is not a hard
   deadline for the whole SMTP handshake.
5. Check history, inbox, original PDF and protected link. SMTP acceptance
   does not establish inbox receipt. No local MIME copy is made for SMTP.
   On interruption or ambiguous status investigate the existing attempt.
   Never reset it to resend. Register payment separately by importing the
   synthetic statement, checking the exact reference and confirming allocation.
   Compare the parent balance with the financial register.
6. Clear the setting and restart both services to return to local delivery.
   Existing history and accepted-document access persist.

This DEV profile does not activate production billing or automatic delivery.
