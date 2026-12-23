# D9 synthetic rehearsal and evidence

19 December 2026 · dev working tree based on c0ad6ac. This is a local engineering record. See [production gaps and approvals](../../w2-readiness.md), [native runtime inventory](../../w2-legacy-fence.md) and [operating procedure](../../w2-recovery.md). The functional LAN sign-off before this increment does not cover the new controls or constitute F1.

## 21 December 2026 integrity recheck

The local candidate based on `b8d8a65` uses synthetic signed agreements linked to confirmed billing records. The earlier rehearsal seeded generated agreements, which now correctly fail ordinary issuance. The shared Hub fixture uses a legacy blank agreement start for scenarios that supply the record’s own start. The earlier preflight example now sets its confirmed amount to the €790 sum of its stored rows. The expected eligible months, €40 charge and genuine zero are unchanged.

The four native-only D9 cases passed on PostgreSQL 18.6. The network-isolated rehearsal included migration from a populated billing 0033 schema through 0036, repeat migration, backup verification, rejection of a mismatched checkpoint, logical restore and physical recovery to the later WAL boundary. The register closed with €160 received, €60 allocated, €100 unallocated and €200 receivable. The two-worker confirmation, single captured message, interrupted worker, retained pending attempt and recovery hold checks passed. No external delivery or hold release occurred. See the [current assessment](../../w2-readiness.md#financial-integrity-candidate) for the separate approval gates.

The PostgreSQL run collected 4,735 tests. It passed 4,733 with two fixture failures and no skips. One test mocked the old outstanding-only helper and one Hub recovery fixture expected an issuance link without a signed linked agreement. After updating those fixtures without changing the assertions, all 46 tests in the two affected modules passed. This is combined evidence across runs. Earlier counts below belong to earlier builds.

The explicit DEC-6, reassessment, invoice-action and reconciliation race selection passed all 23 tests. Chromium covered 390 and 1440 pixels, including overspending prevention on a partially reserved balance and the €125 receipt, €100 confirmation and €25 remainder. The legacy fence, parent finances and recovery selection passed 30 tests. These selections overlap normal discovery. Django system and migration drift checks, repeat migration, Ruff and mypy passed. Independent review identified additional schedule drift, lock ordering, source history and reserved balance issues. PostgreSQL rechecks passed after repair.

## Reproduce

Use PostgreSQL 18, Python 3.14 and the locked dependencies. The container drill needs a trusted, locally cached MMS development image with the project dependencies including pytest, PyMuPDF and WeasyPrint 70, plus postgres:18-alpine. The cached development tag on this machine lacked WeasyPrint. The successful run used the local fk-cesis-mms:shadow-candidate dependency image with Django 6.0.8. The script copies the current application, templates, static sources and tests into a new runtime directory. It does not deploy an image or mount the checkout. The command accepts W2_LOCAL_IMAGE as an override. Keep Python assertions enabled.

```sh
bash -n scripts/w2_rehearse.sh
scripts/w2_rehearse.sh
```

All clusters are new. Each application container shares its own PostgreSQL container's network namespace with only loopback, no published port, no Invoice Ninja service and no imported dotenv. The script cleans up only its own containers and anonymous volumes. Protect the printed 0700 working directory. It holds synthetic PostgreSQL backups, file trees, independent checkpoint digests, captured messages and the [accountant sample pack](../../w2-readiness.md#accountant-sample-pack). Do not use the script with real data or attach a volume. The archive experiment has no independent off-host custodian.

For pytest, create a separate disposable PostgreSQL 18 instance, assign DATABASE_URL and a synthetic DJANGO_SECRET_KEY in the shell and use a temporary private root. Do not select LAN or shared queues. Supply the executable path to Chrome Headless Shell as in CI and make Python Playwright available. This run used the local Playwright 1.66.0 package and Chromium headless shell build 1254. The environment isolation helper loads only its temporary fixture file.

```sh
export PYTHON_DOTENV_DISABLED=1 DJANGO_DEBUG=false W2_STRICT_ACCEPTANCE=1 Q_CLUSTER_SYNC=1
export INVOICE_PROVIDER_MODE=stub AGREEMENT_PROVIDER_MODE=stub OCR_PROVIDER_MODE=stub
uv run python manage.py check
uv run python manage.py makemigrations --check --dry-run
uv run python manage.py migrate --noinput
uv run python manage.py migrate --noinput
uv run ruff check .
uv run mypy .
uv run pytest -q --junitxml=/tmp/w2-full.xml
uv run pytest -q tests/acceptance/dec6_browser.py
uv run pytest -q tests/acceptance/test_reassessment_browser.py tests/acceptance/test_invoice_actions.py
uv run pytest -q tests/acceptance/w2_reconciliation/test_races.py
uv run pytest -q tests/billing/test_w2_recovery.py tests/billing/test_native_preflight.py
W2_NATIVE_ONLY=true W2_OPERATIONS_READY=true W2_ISSUANCE_ENABLED=true W2_DELIVERY_ENABLED=true \
  uv run pytest -q tests/acceptance/w2_d9
```

On an **isolated synthetic** database the advisory first-cycle report accepts repeated staff-selected record IDs. It uses a read-only repeatable-read transaction when invoked standalone on PostgreSQL. Results are aggregate counts, totals, dates and exclusions. Upfront estimates use a separate day, default 10. Review exceptions, existing issues, candidate membership and cutoff separately. This report never authorizes or confirms a write.

```sh
uv run python manage.py w2_preflight --record-id 1 --record-id 2 \
  --from-month 2026-08 --issue-date 2026-12-29 --include-next-month --upfront-due-day 10
```

## Evidence by scenario

The main cycle uses Django HTTP tests with CSRF and actual domain services under fixed Europe/Riga clocks. Gunicorn and qcluster run separate process-level probes in the same rehearsal script. Native delivery remains synchronous. The worker-crash injection is a test adapter, with no production job or schedule registration.

| Contract | Observed engineering evidence and limits |
| --- | --- |
| FIN-01 | At 1 January 2027 the two sibling records give six €100/€50 obligations, €450 total. Repeated preparation and Hub confirmation leave two January documents totaling €150. The fixture schedule uses the 20th and TEST PDFs the 10th. Approval of the legal rule remains open. |
| FIN-02 | TEST obligations exclude skipped months. Stored coverage survives due-date movement. The main scenario credits an issued April invoice and cancels an explicitly selected unissued June installment. The proposed historical catch-up-to-20th fixture conflicts with the later next-10th preference. No fixture was silently replaced. |
| FIN-03 | Two Gunicorn PIDs rendezvous before submitting the same signed approval. Both and a replay return the same document. One row and one counter value result. Existing PostgreSQL tests cover rollback, stale previews and independent connections. No scheduled native issuance job exists. |
| FIN-04 | Immutable stored PDF, digest denial, one verified refusal and explicit retry, then separate ambiguous closure. A qcluster test process exits after MIME acceptance and before settlement. Its replacement cannot resend the committed pending intent. Acceptance does not prove receipt by a guardian. |
| FIN-05 | One €20 credit on €100 leaves €80. Replayed confirmation fails and the original bytes match. No accounting credit series assumed. |
| FIN-06 | Synthetic camt and FiDAViSta suites cover preview, overlap and invalid inputs. Malformed-file rejection versus row quarantine remains format-specific. Verify actual bank exports. |
| FIN-07 | The additional exact €255 exercise closes three balances with €250 allocated, €5 excess and refusal of the extra €1. The contention test in w2_reconciliation/test_races.py uses two independent PostgreSQL connections against one €100 receipt, leaving €30. |
| FIN-08 | Partial sibling split, explicit payer consent, review as advance without allocation, mistaken €10 allocation reversed once. Separate register/import tests cover conflicting and unmatched evidence. |
| FIN-09 | Staff, guardian, unrelated guardian, anonymous, role, direct request, CSRF, audit and private retrieval checks span the domain suites. No production role changes. |
| FIN-10 | The May CSV re-computes €280 invoiced, €20 credit, €160 receipts, €70 allocations and €10 reversed, leaving €100 unallocated and €200 receivable. The separate statement-import acceptance example covers €120/€100/€20. |
| FIN-11 | No external network or legacy service. The real web process previewed, issued, downloaded and accepted one exact PDF attachment. The ledger recorded €100 paid and zero remaining. A real ORM worker consumed seven legacy task paths without provider work. |
| FIN-12 | Disposable prior billing 0033 schema populated with a marked €100 sent row, an unknown attempt, a clean obligation and private synthetic PDF. Upgrade twice preserves the legacy balance and file hash, prevents native duplication and leaves the clean obligation eligible. No conversion into a native legacy invoice. The plan supersedes that migration assumption pending fixture confirmation. |
| FIN-13 | Queued legacy operations are inert. After a restore, processes restarted with the environment recovery switch removed still refuse a valid confirmation and report the persisted delivery hold. Failed reconciliation leaves both paths closed. Real deployment controls and old-process retirement remain external. |
| FIN-14 | Excluded. No approved opening-balance exception. |
| FIN-15 | Separate logical backup and fresh PostgreSQL restore of one €100 invoice, €40 receipt and linked allocation, €60 outstanding. Source and restored PDF size and SHA-256 match. The independent review inspected the code and rehearsal log. No production backup-system attestation. |
| FIN-16 | No authoritative text in this checkout or the proposed recovery worktree at f8ecc4f. The proposal below needs owner, operator and accountant review. No formal pass claimed. |

### Post-backup experiment

The first verified snapshot intentionally fails comparison to the later evidence. A physical base backup was made before the late events and checked with pg_verifybackup. PostgreSQL archived WAL segments to a separate path. A new network-disabled database recovered from that base and the archived WAL to a named boundary, without loading the later logical dump. Repeated verification found the later €80 and €0 documents numbered 5 and 6, the €40 payment/allocation, the accepted attachment with the original hash, and one unknown outcome. The fresh sink stayed empty. The later file tree was restored separately. Unexplained or uncertain delivery prevents a clean reopening regardless of the database comparison.

**Proposed FIN-16, pending approval.** Start from FIN-15 at independently recorded boundary A. Through witnessed boundary B add a numbered document, linked correction, receipt/allocation/reversal, one accepted send with independent acknowledgment and one lost acknowledgment. Recover exact original bytes, all financial event identities and balances through B. Compare to authenticated independent evidence including every acknowledged event and verify continuous coverage. Reject missing segments, missing or different PDFs, stale or conflicting identities, reused numbers, unexplained gaps, unknown deliveries and wrong restore or approval identity. Restart web and worker while closed. Repeating reconciliation must leave rows, counters and sink counts unchanged. Only a separate authorization bound to the restored instance and resolved B may permit the next unique issue. Verify no resend or duplicate allocation. The current drill covers a subset. The off-host witness, approved uncertainty resolution and release mechanism remain open.

## Review and verification

Independent review identified agreement completion during pause, lock ordering, late send checks, bulk admin deletion, retention under a hold, evidence coverage, served paths, incomplete WAL publication and safe startup of restored processes. Corrections include transactional draft creation, retryable callback refusal, PostgreSQL no-key locking and guardian ordering, gate rechecks, a held restore before any application access, grant and ownership fingerprints, and atomic WAL archive publication in the drill. Independent final targeted PostgreSQL verification passed 141 tests. The later symlink refusal check also passed independently.

The initial full run found 18 settings-isolation failures. The runner disabled dotenv globally, which also suppressed fixture files in the subprocess. The helper now clears inherited switches, loads the explicit temporary file, and disables the root dotenv before Django setup. All 32 settings tests passed on rerun. No financial acceptance inputs were changed.

The full isolated PostgreSQL 18.6 rerun passed **4,637 tests** with zero skips, failures or errors in 23 minutes 4 seconds. It reported 2,071 warnings including missing local collected static files and a WeasyPrint dependency deprecation. The run started before final edits. **17 additional tests** added after collection passed in a separate PostgreSQL run. A fresh collection of 4,654 cases matches those two JUnit reports by module, test function and parameter count. A separate 339-test regression run also passed. The network-disabled rehearsal passed again with atomic WAL publication, a two-process confirmation barrier and one consumed sequence value.

The integrated role and recovery runs included 170 issuance, batch, correction, Hub and D9 checks, 93 gate/preflight/legacy checks, and 99 admin, recovery, issuance and browser checks including eight explicitly selected DEC-6 browser cases. These overlap and must not be added together. Django check, migration drift, repeated disposable migrations, Ruff and mypy passed. The DEC-5 queries ran only on a disposable empty schema.

## LAN TEST preparation

A private database dump, application archive and fixture/configuration checks were preserved before updating the authorized instance. Migration 0034 was the only pending migration. The existing LAN-only statement template and payer key were preserved. Current source, untracked modules, templates and static sources were compared. Native-only operation is enabled there, retaining synthetic issuance and the prior disabled delivery setting. The existing Docker probe needed its loopback host recognized in LAN-only settings. No network binding or staff grant was changed.

After restart the health probe passed. Two Chromium checks at 1440 and 390 pixels opened and reloaded invoices, reconciliation, register and import with no page overflow. Before and after fingerprints matched for the 22 pre-existing billing models checked, including four issued documents and thirteen receipts. No recovery experiment ran on LAN. That check verified page loads but missed the empty invoice list.

### Owner follow-up on 19 December 2026

The owner reported no invoices, confirmed reconciliation was visible and approved the register in LAN TEST. On 20 December the owner confirmed invoice visibility and requested clearer download links. This feedback does not authorize live operations.

The native-only Hub still queried legacy sync rows. The original LAN screen returned zero invoice links. In native-only mode, staff with issue_native_invoice now see issued EUR TEST invoices by default, including settled and voided documents. Receipts count only through unreversed allocations. The list includes credits, outstanding balances and links to the original PDFs.

Independent review found a fractional-cent SQLite classification error and a navigation link visible to unauthorized staff. Regression tests reproduced both and independent recheck passed after repair. Overlapping PostgreSQL runs interfered with disposable database teardown. The separate final run passed all 34 focused PostgreSQL cases. Ruff, mypy and Django checks passed. The full run above predates this follow-up.

After a fresh backup and LAN TEST restart, Chromium at 1440 and 390 pixels verified all four invoice links after reload on both the default and Visi tabs. All four PDF downloads matched stored hashes at both widths. Reconciliation, register and import also reloaded with no page overflow. Fingerprints matched across all 23 checked billing models including RecoveryHold. LAN-only settings, fixture and payer key checks matched. PDF access generated normal audit records.

On 20 December the invoice links gained blue buttons, download icons and invoice-specific Latvian accessible labels. All 13 focused PostgreSQL tests passed. After backup and a template-only LAN TEST update, Chromium clicked all four buttons at both 1440 and 390 pixels. The eight downloads matched the stored PDF hashes and the billing fingerprints remained unchanged.

The 20 December follow-up extended the button to six more Hub screens. A 68-test PostgreSQL run passed. A stronger phone-width check then exposed overflow on billing, preview, delivery and correction pages. Scoped CSS resolved it. A final overlapping 14-test run passed including Chromium at 390 and 1440 pixels on synthetic staff and parent journeys. Independent review and recheck found no remaining blockers. After backup and restart, LAN TEST served the matching CSS and both widths retrieved the four list PDFs and two January batch preview PDFs with matching hashes. No batch was confirmed. All 23 checked billing model fingerprints matched. Individual member and portal journeys used isolated fixtures because the LAN documents lacked linked applications and delivery remained disabled.
