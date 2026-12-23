# Historical FK Cēsis milestones through 23 December 2026

> Frozen record from d7f5764. For current priorities see the [roadmap](../roadmap.md). Earlier statements of authority apply to this snapshot only.

## 1. Purpose

This file is authoritative forward-looking milestone base for future development tasks.

Use it for:
- current implemented baseline
- open gaps
- milestone ordering
- acceptance criteria for future work
- future task planning

Do **not** use archived implementation plans for current planning unless user explicitly asks for historical context.

---

## 2. Current implemented baseline

### W2 native billing — local TEST acceptance

- On 21 December 2026 the owner passed all nine [financial integrity checks](../w2-readiness.md#financial-integrity-candidate) on the LAN TEST candidate committed as `35f1856`. The December register and CSV agreed on €125 received, €100 allocated, €25 unallocated and €0 outstanding. The [upgrade procedure](../w2-dec-6-operations.md#access-and-setup) covers billing migrations 0035 and 0036.

- 2026-12-19 local development adds a native-only fence, separate financial controls, read-only preflight, billing migration 0034 and an isolated PostgreSQL 18 recovery exercise. The [D9 rehearsal](evidence/w2-d9-rehearsal.md) and [approval matrix](../w2-readiness.md) distinguish the earlier functional LAN sign-off from review of these additions. Formal F1–F3, DEC-8 and live authorization remain open.

- DEC-6 development signed off for local TEST on 2026-12-18 at `07273d4`. The owner accepted the [reconciliation worklist](../w2-dec-6-operations.md#lan-acceptance), including payment inspection, classification and paginated search. Local D4–D7 workflows are available in TEST. The owner accepted the batch walkthrough on 19 December, the parent overview on 20 December and direct invoice-amount confirmation on 21 December 2026.

- Owner-confirmed scope: Invoice Ninja was never used in production, so no Invoice Ninja data migration is required. The owner approved the synthetic sample invoice (contract revision 3) on 2026-12-13; that approval covers a presentation sample only, not legal, tax or VAT content, numbering or live issuance. The owner also recorded a bounded read-only production inventory authorization on 2026-12-11; it has not been performed and implies no production writes or deployment.
- D1–D3 partial local progress merged to `dev`: a closed financial-operation gate, additive immutable native evidence (billing `0016`–`0018`, core `0014`–`0015`), staff preview → one numbered, immutable PDF issued under a row lock, private no-store staff and parent retrieval, and one synthetic delivery attempt to the owning verified `.invalid` guardian through `locmem`, behind a default-off gate.
- The owner signed off the single-invoice TEST flow and both UAT fixes on 2026-12-14. Hub staff can preview, issue and simulate delivery. The native Hub payment page hides the Invoice Ninja panel, and the parent portal shows issued details with payment status unverified. Independent PostgreSQL 18 and Chromium acceptance passed **2,214 tests**, zero failures or skips. See `730f05c:VERDICT.md`; the earlier D3 evidence remains at `3300849:VERDICT.md` and `3300849:TEST-REPORT.md`.
- Limits: test-only, synthetic parties, `TEST` series, synthetic memory or private file sink, no real sending, no production issuance, no deployment. Accountant validation and operational acceptance remain pending. Local automated suites satisfy no F1/F2/F3 or rollout gate.
- Plan: `docs/w2-native-billing-delivery-plan.md`. D2 batch walkthrough brief: `docs/w2-native-invoice-batch-prompt.md`. Accountant questions: `docs/w2-accounting-alignment.md`.

### DocuSeal offline mode — code-only implementation, operational gates open

- Explicit disabled provider fencing and verified archive-backed staff PDF reads are implemented without changing defaults. The additive `agreements/0011_attested_primary_unsigned` migration adds the independently attested primary classification. Capture and reconciliation evidence, tested restore, exact-candidate acceptance and separate approvals remain outstanding; tests alone satisfy no phase or exit gate. No activation, shutdown or re-enable is authorized. Configuration, scope and sequence: `docs/docuseal-offline-mode.md`.

### Legacy agreement archive — local implementation, reconciliation pending

- Bounded MMS inventory, normalized private artifact capture and audited staff retrieval are implemented; the archive does not replace existing document routes. No provider export adapter, deployed-provider evidence, final reconciliation/delta or retirement authorization exists. Operational boundaries and remaining gates: `docs/legacy-agreement-archive.md`.

### WeasyPrint Slice A — local implementation, acceptance pending

- Local generation is implemented with DocuSeal still the default for new rows;
  deployment, activation and release acceptance remain unapproved. Final isolated
  PostgreSQL gate: **3273 passed, zero failures or skips**; independent reviews
  approved after fixes. Exact-image, document-owner, authenticated browser,
  manual signing and cutoff gates remain open. Evidence and outstanding recovery
  work: `docs/acceptance/2026-11-26-weasyprint-slice-a.md`; operator guide:
  `docs/local-agreement-pdfs.md`.

### Agreement PDF shadow forwarding — local implementation, acceptance pending

- Default-off `AGREEMENT_PDF_SHADOW_ENABLED` mirrors future successful primary
  submissions into separate private comparison PDFs. DocuSeal stays authoritative;
  lifecycle, sending, mail and billing are unchanged, with no historical backfill.
  Existing primary admin and shadow original downloads now reject split-origin blobs.
- Additive `agreements/0008_agreement_pdf_shadow`; read-only staff comparison/retry
  at `/admin/agreements/agreementpdfshadow/`. Root DB intentionally unmigrated,
  no activation, deployment, commit or push.
- Latest 2026-11-25 real-clock PostgreSQL gate: **2989 passed, no failures, errors
  or skips**. Deterministic test fixtures fixed the prior 81 date-sensitive results
  without weakening production guards or dropping tests. Static checks passed;
  independent code review approved with deferred minor findings. Evidence:
  `docs/acceptance/2026-11-25-shadow-test-repair-and-review.md`.
- Historical 2026-11-18 isolated PostgreSQL **2964 passed, zero failures/errors/skips**; static
  gates clean; exact image build and offline non-root rendering passed. Fixable H/C
  image gate passed for that candidate after targeted zlib refresh, but four
  introduced unfixed Expat HIGH findings remain open. No exact-latest-source image
  build or scan has been performed; security risk acceptance and live provider/browser
  acceptance remain open.
- Operator guide: `docs/agreement-pdf-shadow.md`; evidence and boundaries:
  `docs/acceptance/2026-11-18-agreement-pdf-shadow.md`. Full DocuSeal replacement is
  future work, not a completed milestone or release sign-off.

### Foundation and platform
- **Runtime image security (2026-11-03, locally verified candidate):** pinned Python 3.14.10/Bookworm, targeted dependency remediation and pre-promotion final-image scan gate. Same-DB baseline **3 CRITICAL/56 HIGH** → candidate **2 CRITICAL/36 HIGH**, **0 fixable H/C** and no new H/C. Final-runtime PostgreSQL suite **2918 passed/18 Node skips** (the exact 18 passed separately); web/worker/native/encryption smoke passed on 3.14 and the 3.12 comparison. Remaining unfixed OS findings stay visible. Publication, deployed acceptance and coordinated web/worker digest-template support remain pending; no release sign-off. See `docs/runtime-image-security-2026-11-03.md`.
- Django project scaffold exists and boots
- `uv` workflow is in place
- `.env` autoload works for local commands and app startup
- acceptance-test baseline available on LAN at `http://192.168.3.245:8000`
- deployment runtime ownership is split: this repo owns app image build/tagging and local smoke; `https://github.com/linards-kalvans/fk-cesis` owns deployed runtime configuration and rollout docs.

### Accounts and parent access
- `ParentAccount` and `MagicLinkToken` exist
- magic-link issue / send / consume services exist
- request / verify / logout views exist
- current parent portal exists

### Registration workflow (P1 delivered)
- `/register/` is guardian email entry with one-time code verification
- `/register/verify/` completes verified parent access before continuation
- `/portal/` acts as chooser/dashboard for verified guardians
- `/applications/new/` starts a new verified registration with guardian-only prefill
- `/applications/<id>/` is the canonical parent application workspace
- Anonymous same-browser draft continuation removed; edit/submit require verified parent ownership
- Registration form uses one form with **save draft** and **submit application** actions
- Grouped form sections: guardian, child/player, documents
- `RegistrationApplication` workflow with `draft`, `submitted`, `fix_requested`, `approved`, `rejected`
- `fix_requested` save preserves status
- **Registration agreement preview (2026-10-31):** implemented in the editable **Piekrišana** step, above signing/payment preferences. Blank configured DocuSeal template rendered to private cached PNG pages by a background worker; active verified-parent access, navigation/enlarged dialog, no PDF/download/print/signing controls, no submission creation. Full local gate **2897 passed / 2 existing PostgreSQL-only skips**, ruff/mypy/migration/JS syntax checks clean; isolated desktop/mobile Chrome interactions checked. Live DocuSeal and deployed worker/private-volume acceptance pending. See `docs/registration-agreement-preview.md` for cache, limits, operations, and the browser-save limitation.

### Documents and OCR
- **Registration preview split-origin fix (2026-10-31):** explicit `DOCUSEAL_TEMPLATE_ALLOWED_ORIGINS` supports internal DocuSeal API + public template blob URLs without removing origin validation or allowing redirects/credential forwarding. **2915 passed / 2 existing PostgreSQL-only skips**, ruff/mypy/migration clean; deployment config/restart and real preview acceptance pending. See `docs/registration-agreement-preview.md`.
- **Registration agreement preview acceptance (2026-10-31):** user accepted the local LAN instance and authorized commit/push to `dev`; deployed worker/private-volume validation remains pending. Details: `docs/registration-agreement-preview.md`.
- `Document` model exists
- private storage root `PRIVATE_DOCUMENTS_ROOT` / `private-uploads/` exists
- admin-only protected preview/download endpoints exist
- anonymous users redirect to admin login
- authenticated non-admin users receive `404`
- real OCR integration delivered (P3): tiny-IDP provider behind stub/real adapter; synchronous extraction on guardian/member identity uploads; encrypted payload + summary in `DocumentExtraction`; classified error code persistence
- `OCR_PROVIDER_MODE` (`stub` / `tiny_idp`), `TINY_IDP_API_URL`, `TINY_IDP_API_KEY`, `OCR_ENCRYPTION_KEY` are the canonical config names
- live validation evidence committed at `docs/p3_tiny_idp_validation.md`

### Admin review and member creation
- admin review lives in Django admin (P7 Slice C-i, 2026-06-14): custom `change_form_template` renders document/OCR panels, agreement module, and training-group module above the native edit form, with flow actions in a top action bar
- review actions exist: request fix, reject, approve — all audited
- approval reuses canonical Guardian and creates Member idempotently (P6 Slice A, 2026-06-10)
- optional active `TrainingGroup` assignment at approval plus post-approval reassign/clear exists (P5 Slice B, 2026-05-28)

---

## 3. Open gaps and debt

- **Parent self-service email change with OTP** remains deferred — requires OTP re-verification of the new address.
- **Legal review/versioning of personal-data consent text** remains an operational prerequisite before any material text change.
- Roadmap / current validation status lives in §4.

---

## 4. Priority order for future development

### Current validation / operational list

Open items requiring attention:

1. **P5 DocuSeal generated-document proxy:** live DocuSeal validation pending.
2. **P10 analytics:** provider setup and dashboard smoke pending before production enablement.
3. **P11 family hub:** live DocuSeal validation pending; do not claim production sign-off.
4. **P15 calendar-year partial billing:** dev complete, LAN sign-off pending.
5. **P22 digest:** local PostgreSQL verification passed; GitHub CI rerun and LAN/email acceptance pending.
6. **M6:** production env / second-host, scheduled off-host backups, integration config docs, final security checklist.
7. **P23 medical permits:** DEV complete + LAN acceptance COMPLETE — signed off 2026-09-18. Automated gate: 2632 passed, ruff/mypy/makemigrations clean. P16-A integration gate resolved; audit migration `core/0012` cleanly depends on `core/0009`.
8. **W2 native billing.** The current reconciliation worklist passed LAN acceptance. The owner accepted [reassessment and excess detection](../w2-reconciliation-intelligence.md#owner-lan-walkthrough) on 2026-12-18. The one-click allocation and payer consent walkthrough passed on 2026-12-19. The owner accepted [TEST batch invoicing](../w2-native-billing-delivery-plan.md#staff-workflow-in-admin-hub) on 2026-12-19. The owner accepted the remaining reconciliation walkthrough on 2026-12-19. The owner passed the [nine financial integrity checks](../w2-readiness.md#financial-integrity-candidate) on 21 December. Launch still requires the read-only inventory, accountant decisions and formal acceptance of native recovery (D8) and integrated rehearsal (D9). Monthly automation (D10) follows separately.

---

### P16-A — Signed-agreement upload + secure serving
**Status:** LAN acceptance COMPLETE — signed off 2026-09-04. Targeted verification passed (85 P16-A tests; code review approved; mypy and migration check clean).

**Target outcome**
- staff-only upload of a signed PDF or `.edoc` file (up to config 20 MiB), attached to an Agreement
- private artifact fields on `Agreement` (`signed_artifact` FileField); accessible through authorization-checked proxy views from admin detail, family hub, agreement detail, and verified guardian portal
- separated from the DocuSeal-generated document
- one current artifact per Agreement; replacement permanently deletes the prior file only after the new upload succeeds and is audited
- redacted `AuditEvent` on upload/replace (no signer data, no file bytes, no validation results in metadata)
- authorized staff and guardian proxies only; guardian proxy enforces ownership of the linked member
- immediate publication on upload — no verification, provider, state, or billing mutation
- see `docs/superpowers/specs/2026-09-02-p16a-signed-artifact-upload-serve-design.md`

### P16-B — eParaksts signature verification
**Status:** Blocked — eParaksts test credentials required.

**Target outcome**
- later background SignAPI verification of P16-A artifacts
- minimum persisted verification result (signer names, signing time, format, pass/fail)
- valid results show signer details; guardians see safe invalid status or neutral `Status nav pieejams` when unavailable; staff can distinguish valid vs invalid vs unavailable in admin
- no agreement state or billing mutation from verification
- prerequisite: live eParaksts test-credential validation before implementation
- see `docs/superpowers/specs/2026-09-02-p16b-eparaksts-verification-design.md`

### P17 — Configurable member export
**Status:** complete (2026-08-26).

**Why second**
- P7 Slice B static CSV exports are insufficient for recurring reports; staff need reusable templates with custom columns and filters

**Target outcome**
- shared saved staff-created export templates; all staff may include sensitive columns
- staff-only, audited; never export values/bytes in logs or audit metadata
- one Member row per export; selected member/guardian/current-agreement/training-group columns via stable allowlisted keys only
- agreement statuses: OR within each chosen set; selected training groups use OR within their group set; the two predicates use AND when both filters are configured; current agreement only; empty = unfiltered
- CSV/XLSX per run; XLSX default when available; CSV keeps UTF-8 BOM + semicolon + formula guard; direct download only
- P7 static CSV exports remain unchanged (additive)
- out of scope: guardian-row templates, scheduled email exports, arbitrary formula columns, arbitrary queries

**Delivered**
- Shared `MemberExportTemplate` admin templates: any active staff user can create, edit, delete, and run templates, including sensitive columns.
- One Member row per direct export; ordered member/guardian/current-agreement/training-group column keys come only from a server registry. Current-agreement state filters use OR, group filters use OR, and both predicates use AND.
- XLSX is the default direct in-memory attachment (`openpyxl`); CSV retains UTF-8 BOM + semicolon. Both formats apply the formula guard. No output storage, jobs, or provider calls.
- Template mutation/run audits use generic targets and redacted metadata; P7 static exports remain unchanged.
- Migrations: `core/0008`, `members/0012`. Verification: `2033 passed`, ruff clean, mypy clean (436 files; existing unchecked-function notes only), migration check clean; code review approved.
- Spec: `docs/superpowers/specs/2026-08-26-p17-configurable-member-export-design.md`. Plan: `docs/superpowers/plans/2026-08-26-p17-configurable-member-export.md`.

### Admin Hub Member export runner
**Status:** DEV complete. No migration. No LAN/manual acceptance.

**Context**
P17 delivered the shared `MemberExportTemplate` machinery (admin CRUD, column registry, filter semantics, XLSX/CSV rendering, audit). This extension surfaces a staff-only Admin Hub runner (`/hub/eksporti/`) so staff can preview and download templates without navigating to Django admin.

**Delivered**
- New staff-only route `/hub/eksporti/` with top-nav `Eksporti` entry beside `Pieteikumi` and `Rēķini`.
- Member-only, run-only adapter over the existing P17 `MemberExportTemplate` machinery. Template authoring/edit/delete/default/pin/reorder remain Django-admin-only.
- Templates render in existing alphabetical `name, pk` order; no default template.
- Staff can temporarily replace agreement-status and training-group filters for one preview/download. Empty input removes that predicate. Overrides never persist — P17 query/render services own filter semantics and output rendering.
- Preview returns exact matching count plus first N rows, default `EXPORT_PREVIEW_ROW_LIMIT=20`. Malformed/missing/non-positive env values safely fall back to 20.
- XLSX default, CSV optional. Direct in-memory response only: no retained file, provider, job, schedule, or email.
- All active staff can run sensitive templates; sensitive marker present.
- Only successful downloads produce an existing redacted `MEMBER_EXPORT_RUN` audit event with effective structural filters, count, and format. Previews do not audit; no values, PII, or template name are recorded.
- Corrupted templates refuse preview/download and link to the Django-admin repair surface.
- Verification evidence: focused Hub suite 47 passed after review fixes; full repository evidence `2427 passed`, ruff clean, mypy clean (483 source files), `makemigrations --check` no changes.
- Code review approved after two minor fixes: invalid POST retains selected sensitive metadata; audit group IDs sorted numerically.
- Design: `docs/superpowers/specs/2026-09-11-admin-hub-member-export-design.md`. Plan: `docs/superpowers/plans/2026-09-11-admin-hub-member-export.md`.

### Admin Hub gap fixes — search, previews, medical upload, correction history
**Status (2026-10-23):** Slices 1–4 are implemented and code-review approved. Scoped local browser/PostgreSQL acceptance has exercised all four slices; history acceptance remains partial. The acceptance-found tooltip defect was fixed; post-fix review is APPROVED with no critical or minor tooltip findings remaining, and focused CSS **4 passed**. The controller's completed post-fix full regression passed **2769 tests, 0 failures/errors/skips**; full ruff, mypy, migration and diff checks passed. Deployment, outstanding acceptance and aggregate milestone/release sign-off remain open. See [the acceptance record](acceptance/2026-10-23-admin-hub-gap-fixes.md).

**Historical per-slice implementation progress and evidence (2026-10-21)**

The dated evidence below preserves earlier automated totals and then-pending browser status. The 2026-10-23 local acceptance summary supersedes those pending statements only for the tested environment and scenarios; historical totals are not the post-tooltip-fix full regression result.
- **Slice 1 — search:** Explicitly authorized and implemented: child/guardian split-name token search, whitespace normalization with a 200-character cap, filtered tab counts/pagination, encoded query-preserving links, and a labeled form with clear/no-match states. README/query documentation and synchronized Hub/style-guide CSS are included. No schema, dependency, or analytics/logging change. Review approved after normalization-boundary, accessibility, and test suggestions were applied.
- **Historical failed-run evidence (superseded):** Focused queue tests initially reported **38 passed, 0 skipped**. The earlier controller-inspected full pytest output was **2632 passed, 3 failed, 17 setup errors, 1028 warnings, 0 skipped, 310.36s**. All 20 failures/errors came from pre-existing billing fixtures hardcoding `2026-09`, rejected by the cutoff-derived billing-month guard on `2026-10-21`; the implementer reproduced them on clean `dev`. The test engineer then reproduced **3 failed, 47 passed, 17 errors** across the four affected modules. These runs explain the former blocker; they are not the current gate status.
- **Authorized test-only maintenance:** Scoped monkeypatches pin `localdate` to `2026-09-01` only in `tests/admin_hub/test_family_hub_actions.py` (2 direct tests), `tests/registrations/test_admin_agreement_billing_setup.py` (1 direct test), `tests/admin_hub/test_review_action_next_redirect.py` (`signed_active_application` fixture), and `tests/registrations/test_admin_signed_billing_actions.py` (`signed_app` fixture). Existing `2026-09` assertions and the production cutoff guard are unchanged; `timezone.now` is untouched, with no suite-wide freeze or skips. The test-maintenance code reviewer approved; the prior Slice 1 search review remains approved.
- **Slice 1 verification evidence:** The four maintained modules plus Slice 1 search passed **105 tests, 0 skipped**, with JUnit proof. The controller's fresh `uv run pytest -q` passed **2652 tests, no failures or errors**. Ruff and mypy passed; the migration check reported `No changes detected`; `diff --check` passed. Browser/manual search and PostgreSQL acceptance remain pending. No graph exists, so graph update is not applicable; no deployment or live email was performed.
- **Slice 2 — previews:** Implemented and review-approved, with two minors fixed and reviewer re-approval. Titled private native PDF iframe; visible open/download fallback for every available file; JPEG/PNG/WebP/HEIC image/error path with escaped filename; no HTML/SVG/office embedding. All four original tabs remain, with first-available selection and an all-missing state. Controls, keyboard transforms, and readout apply only to loaded images; fit preserves rotation. The demonstrated PDF blocker was `X-Frame-Options: DENY`: only inline PDF MIME + extension responses now use `SAMEORIGIN`; non-PDF/mismatched responses and attachments retain `DENY`. Authorization/audit, schema, dependencies, upload allowlists, and the classifier are unchanged.
- **Slice 2 verification evidence:** The controller's initial focused selection passed **265 tests**; after two added regression tests, the engineer's selection passed **267 tests**. The controller's final fresh full-suite JUnit inspection confirmed **2681 passed, 0 skipped, no failures/errors** in 316.596 seconds (`/tmp/opencode/fk-hub-slice2-full.xml`). Ruff, mypy, `makemigrations --check`, and diff check exited 0 (496 source files reported by the engineer). No browser acceptance was performed: actual desktop/mobile multi-page PDF, native fallback, HEIC image errors, and image transforms/touch remain pending. Implementation file inventory is recorded under Task 2 in the plan.
- **Slice 3 — medical uploads:** Implemented; review **APPROVED** after the critical fix placing the medical card and checklist in the same right column and gating medical file links/tab/upload by the registered application admin's change permission. Status/date remain readable, and confirmation-only permits have no file tab. The standalone multipart CSRF upload uses the existing admin writer; only its three upload redirects changed to honor safe `next` on success/error, with unsafe/no-next admin fallback. All four original viewer tabs use explicit proxy URLs; the fifth medical tab requires a real file and change permission. Existing matching PDF/JPG/JPEG/PNG/HEIC validation (at most 25 MiB), replacement, validity, linkage, confirmation clearing, and audits remain with the existing writer; no WebP upload, OCR, or confirmation controls were added.
- **Slice 3 narrow design reconciliation:** The designated registrations medical proxy previously accepted only parent sessions and returned PDF responses with `DENY`. It now additionally accepts authenticated active staff only when the registered `RegistrationApplicationAdmin.has_change_permission(request, permit.application)` grants access. Parent ownership and anonymous/foreign/missing behavior remain intact. Only inline matching PDF MIME/extension responses use `SAMEORIGIN`; non-PDF, mismatched, and download responses remain `DENY`. Focused response tests cover this necessary extension. No global frame loosening or service/model/dependency/schema changes were introduced. Implementation file inventory is recorded under Task 3 in the plan.
- **Slice 3 verification evidence:** The engineer's fresh exact cockpit + viewer-JS + redirect + documents + queue selection passed **308 tests, 0 skipped**, in 49.10 seconds. The controller independently ran `uv run rtk pytest -q --junitxml=/tmp/opencode/fk-hub-slice3-full.xml`; parsed JUnit confirms **2706 passed**, tests=2706, errors=0, failures=0, skipped=0, time=337.045s. Controller ruff, mypy, migration, and diff checks exited 0; the engineer reported 496 mypy source files. No browser tests were performed: actual upload/replace before and after approval, status/navigation/messages/errors, and desktop/mobile PDF/HEIC fallback remain pending.
- **Slice 4 — correction history (Tasks 4–5):** Implemented and review **APPROVED**, then re-approved after a minor rollback-coverage correction; no outstanding critical or minor findings. `ApplicationCorrectionMessage` and additive migration `registrations/0013_applicationcorrectionmessage.py` record only `request_fix`: exact rendered subject/body, stripped note, nullable actor, created/sent/resolved timestamps, and pending/sent/failed outcomes. Pending is persisted before mail; return 1 means backend acceptance, return 0 means failed, and exceptions record failed then re-raise. Interruption/outcome-write failure may leave pending uncertainty. Actual admin/family callers were verified non-atomic and failed history survives; there is no SMTP transaction, retry/resend/backfill, recipient/provider/error snapshot, or delivery/open claim. Successful submission resets status/review/digest and resolves all unresolved attempts in one small transaction; invalid submission/draft save does not resolve them.
- **Slice 4 Hub contract:** The shared presenter fetches body/note-free current-page summaries in two bounded queries; awaiting-parent comes independently from application status. Staff-only GET `/hub/pieteikumi/<pk>/zinojumi/` serves escaped oldest-first history, 20 per page, invalid-page fallback 1, 404 for unknown applications, and 405 for staff POSTs, with private/no-store headers. AJAX receives a fragment; no-JavaScript navigation receives the standalone shell. Queue/cockpit share hover/focus summaries without fetching and a click/tap dialog with loading/error/paging, native Escape/backdrop/close dismissal, and focus return. There is no new writer or general messaging platform.
- **Slice 4 verification evidence:** Domain focused checks passed **32** before review and **34** after extra tests (`/tmp/opencode/fk-hub-slice4-domain-review.xml`, errors=0, failures=0, skipped=0). Hub focused checks passed **122** before two extra tests; JS checks passed **7**. The controller independently ran `uv run rtk pytest -q --junitxml=/tmp/opencode/fk-hub-slice4-final-full.xml`: **2758 passed**, parsed tests=2758, errors=0, failures=0, skipped=0, time=345.051s. This final full run supersedes earlier totals. Controller `uv run rtk ruff check .`, `uv run rtk mypy .`, `uv run python manage.py makemigrations --check`, and `git diff --check` exited 0; the mypy wrapper emitted notes but no errors (engineer prior full output: 502 files). Optional removal of unused history-summary aggregate queries and stale-response harness coverage are non-blocking suggestions, not bugs or outstanding review requirements.
- **Task 6 and rollout:** Documentation and automated verification are complete. Apply the additive migration before enabling tracked writes/UI; history begins at rollout with no inferred backfill. Correspondence follows application CASCADE deletion, not audit pruning. No new dependency, env setting, or worker is needed. The controller recorded the conditional graph step N/A because the graph was absent during implementation; this documentation session generated or updated no graph. Nothing was deployed, sent live, committed, pushed, or worktreed.
- **Local acceptance (2026-10-23):** Two recovered passes on the current dirty `dev` checkout used isolated PostgreSQL **18.6 / en_US.utf8** and real headless **Chromium 155 via playwriter**: **14 preview/medical main cases passed**, one MIME-contract observation (not a failure), and **7 grouped search/history cases passed**, with one parent-browser resubmission subcase unrun. Migration `0013` was applied only to the disposable test DB; no production DB/data or live SMTP/provider was used (locmem + stub). Search UI/counts/paging and PostgreSQL `ILIKE` confirmed `JĀNIS`/`Jānis` and `BĒRZIŅŠ`/`Bērziņš`; SQL `Berzins` returned 0 (no accent folding). Real multipage PDF rendering was screenshot-confirmed; image transforms/links, missing states, HEIC decode fallback, unsupported-format safety and phone/touch emulation were exercised. Medical first upload/replacement before approval and replacement after approval, preservation/errors/redirects and permission gating passed. Matching extension/declared MIME validation is not byte-sniffing: a mislabeled PDF was accepted consistently with that contract.
- **History acceptance scope:** Dialog/no-hover-fetch, escaping, paging, Escape/close/backdrop/focus return, no-JS navigation, headers/method/access denial and retained last-good send time passed. Abort/redirect and failed rows were simulated and labeled. A real staff browser correction request created sent history through locmem; resubmission was service-driven, then browser history confirmed exact subject/body preservation and resolution. Parent-browser OTP/resubmission was **NOT RUN**. The tooltip interception defect was reproduced and fixed with `pointer-events: none` in both CSS copies; the same-coordinate browser click then succeeded, focused CSS tests passed **4**, and post-fix review was **APPROVED**, with no critical or minor tooltip findings remaining. The independent **2767 passed** full run on **2026-10-22** remains historical, before this fix. The pre-existing medical access-audit ordering issue is unchanged and out of scope.
- **Final controller verification (2026-10-23, post-tooltip fix):** `uv run rtk pytest -q --junitxml=/tmp/opencode/fk-hub-acceptance-final-suite.xml` → **2769 passed**. The parent controller personally inspected the XML: tests=2769, errors=0, failures=0, skipped=0, time=354.149s. Full ruff, mypy, `makemigrations --check` and `diff --check` passed; mypy emitted existing notes only, with no errors. This is supplied controller evidence, not a documentation-session rerun or release sign-off.
- **Outstanding acceptance/rollout:** Parent-browser OTP/resubmission and multiple complete browser correction cycles, physical mobile/touch, non-Chromium behavior, production/deployed and authenticated tunnel acceptance, and live SMTP/provider delivery remain unrun. Final evidence is local, not tunnel-authenticated; recovery identified an origin mismatch, not an established infrastructure outage, and contaminated initial setup entries were excluded. Full provenance, ephemeral report/screenshot paths and limits are in the acceptance record. Apply migration `0013` on the target before tracked writes/UI; local test migration is not deployment proof. No automatic milestone/release sign-off is granted.

**Target outcome**
- Four independently shippable slices, recommended order: application child/guardian-name search; native PDF/image preview with safe fallbacks; medical-permit upload/replace through the existing admin action; correction-request history in the queue and cockpit.
- Search uses child name and the Guardian's split first/family-name fields, with matching filtered tab counts and query-preserving pagination.
- Private previews retain authorization/audit; unsupported formats use open/download fallback, with no conversion service or expanded upload allowlist.
- Medical uploads reuse existing permit validation, replacement, validity, and audits; the upload action honors a validated Hub return URL.
- History covers **only action-required `request_fix` emails**, not approval/rejection, OTP, agreements, billing, or informational messages. A new registrations-owned model preserves send-time text and pending/sent/failed outcomes; sent means mail-backend acceptance, not delivery/open proof. Successful resubmission resolves the request lifecycle.
- No resend, general notification hub, provider monitoring, or inferred historical sends. History starts at rollout and follows application deletion, not the audit-log retention schedule.
- Design: `docs/superpowers/specs/2026-10-21-admin-hub-gap-fixes-design.md`. Plan: `docs/superpowers/plans/2026-10-21-admin-hub-gap-fixes.md`.

### Admin Hub review actions — separate follow-up
**Status (2026-10-23):** Authorized Units 2 and 3 are implemented and independently review **APPROVED** after fixes, including the mobile fix's strengthened media-block test. Scoped local browser acceptance is complete, including genuine parent OTP/wizard resubmission and the reviewed mobile presentation regression fix. Unit 2 trace: **25 PASS / 1 BLOCKED / 2 NOTRUN**; Unit 3 initial run: **18 PASS / 1 FAIL**, with the original failure retained and subsequently resolved. Current parent-completed post-mobile-fix full PostgreSQL gate: **2871 passed, 0 errors/failures/skips, 479.111s**, timestamp **2026-10-23**; personally inspected XML `/tmp/opencode/fk-review-actions-browser-final-pg.xml`. Full ruff/mypy/`makemigrations --check`/diff checks passed, with only existing mypy annotation notes. The **2869** pre-mobile-fix PostgreSQL/concurrency gate and focused **413 Hub / 34 agreement/CSS** passes remain historical. Automated verification is not a browser rerun. Authenticated tunnel acceptance is BLOCKED; physical mobile, non-Chromium browsers and target migrations/deployment remain open. Unit 1 remains operator documentation only, never executed against production. This is not release completion and does not reopen or replace prior gap-fix acceptance; the earlier **2769 passed** result is historical, not verification of this follow-up.

**Numbered units (stable references)**
- **Unit 1 — Operator-only PDF lookup, documentation complete:** Task 1 supplies `docker compose exec -T web python manage.py shell` with read-only `MedicalPermit` ORM queries; run manually from the production Compose directory with the actual service name, not `uv` (absent from runtime). Exclude empty files; match case-insensitive exact declared PDF MIME and original `.pdf` suffix, falling back to the stored suffix only when the original filename is empty. Print count, application ID, child name, original filename and relative cockpit URL; no storage paths, personal IDs, contacts, file bytes or writes. Validity is not filtered and metadata is not a magic-byte guarantee. No production execution occurred. No PDF product UI/filter, queue parameter or change to `apps/admin_hub/queries.py` is planned; preserve the existing Jālabo/FIX_REQUESTED state filter and navigation.
- **Unit 2 — Manual corrections lifecycle and history:** application-level staff resolution returns FIX_REQUESTED → SUBMITTED (Jāizskata/review), resolves all unresolved send attempts, resets submission/review/digest fields, and is row-locked/idempotent. No approval, completeness-gate rerun, email or parent analytics event. Add nullable resolving staff and parent/staff resolution source, selective existing-resolution backfill, and a structurally redacted audit event; preserve send-time snapshots and automatic parent resolution. Apply the new resolution/audit migrations before enabling readers/writers/UI.
- **Unit 3 — Destructive lifecycle UX:** make submitted-only rejection discoverable with deliberate reason confirmation. Distinguish document-only “Anulēt līguma dokumentu” (existing void email/archive, no membership/billing mutation) from “Pārtraukt dalību un norēķinus” (current signed/active membership, explicit selected-invoice processing through existing services). Reuse the admin permission/CSRF/safe-next boundary and invoice candidates; zero selection changes no invoices. No automatic refund/credit application or promise that every future invoice stops. Correct misleading terminal-state controls without a lifecycle rewrite.

**Implemented evidence and review fixes**
- **Unit 2:** Focused SQLite selection **164 passed, 2 PostgreSQL-only skips**; isolated PostgreSQL domain selection **56 passed, 0 skipped**; stronger actual-concurrent staff/staff and staff/parent pair repeated **three times (2 tests per run), no skips**; full resolver module **14 passed on PostgreSQL**. Tests cover selective forward/reverse migration, immutable snapshots, rollback, endpoint permission/CSRF/redirects, history rendering/deleted resolver and no-op behavior. Review fixes preserve parent callers' passed-instance status for analytics and prove actual overlapping connections rather than treating SQLite as lock evidence. Review APPROVED.
- **Unit 3:** Focused selection **253 passed, 0 skipped**; Hub regression **411 passed**. Coverage includes separate forms, submitted-only reject errors, real document-only/repeat void, current/signed/active guards, selected-invoice rollback and zero selection, safe-next/security and native/family callers. Review fixes retain a read-only cancelled-invoice outcome table after discontinuation and correct the service email docstring to match the actual after-inner-transaction call. The table reads persisted cancellation times/actions/local/pending/done/failed states, not inferred remote success. Review APPROVED.
- Engineer lint/mypy (**508 files**) and migration-no-change evidence remains historical implementation evidence. **Historical pre-mobile-fix parent-controller evidence (2026-10-23):** `/tmp/opencode/run-fk-review-pg.py` ran the full suite with `DATABASE_URL` fixed to loopback port **55705**, database `fk_review_actions`, `review_settings`, temporary private storage and stub providers/locmem mail. Parent-inspected XML `/tmp/opencode/fk-review-actions-final-pg.xml` records tests=2869, errors=0, failures=0, skipped=0, time=482.075s, including actual concurrency cases without skips. Full ruff/mypy/migration-consistency/diff checks passed; mypy emitted notes only. This is supplied executed/inspected parent evidence, not a docs-session rerun, a post-mobile-fix gate or a sum of focused totals.
- **Local browser evidence:** PostgreSQL 18.6 `fk_review_browser`, headless Chromium 155 via Playwriter, file-captured local email, stub providers and synchronous jobs; migrations applied only to disposable DB. Genuine staff request-fix/manual resolution, replay/zero-history/security, history provenance/paging/deleted resolver and genuine parent-browser OTP/wizard resubmission passed. Actual reject, generated/sent/signed document-only void with artifact preservation, zero/explicit selected-invoice discontinuation and tamper rollback passed. Persisted completion labels describe stub jobs, not live Invoice Ninja success. Original U3-F failure (390 px overflow to 720 px and intercepted taps) remains historical; scoped table wrappers/mobile clearance/wrapping fix passed normal 320/390 px, desktop 1280, keyboard/no-JS and limited Unit 2 cockpit checks, and review APPROVED after test strengthening. Latest isolated app 42472 was restarted for cached templates and normal-tap proof; secondary read-only 42473 was stopped. Ephemeral report/screenshot paths and method limits are recorded in the acceptance report.

**Rollout/remaining acceptance:** Apply additive `registrations/0014_applicationcorrectionmessage_resolution.py` and choices-only `core/0013_alter_auditevent_action.py` before resolution-field readers/writers/UI. Existing resolved rows alone receive parent provenance; resolving actors remain null. The root default DB is intentionally unmigrated; no production migration/action occurred. No new dependency/env/worker is needed. The post-mobile-fix controller gate is complete and recorded above, not an additional browser run. Authenticated tunnel is blocked: anonymous health 200 did not establish authenticated operation because the native POST lost its session cookie; this is a setup finding, not a proven application-security bug or a claimed infrastructure fix. Physical mobile, non-Chromium browsers and target migrations/deployment remain unchecked. All mutations were disposable; no live SMTP/provider operation, production lookup, commit, push, deploy or worktree occurred. Application/tests and previous gap acceptance remain untouched by this docs pass.

- Design: [Admin Hub review actions](specs/2026-10-23-admin-hub-review-actions-design.md).
- Plan: [Implementation plan](plans/2026-10-23-admin-hub-review-actions.md).
- Acceptance: [Scoped local evidence and remaining boundaries](acceptance/2026-10-23-admin-hub-review-actions.md).

### P18 — Unfinished-application lifecycle
**Status:** Planned.

**Why third**
- draft and fix_requested applications sit indefinitely without reminders or archival

**Target outcome**
- automatic workflow for draft and fix_requested only: generic no-PII reminder emails at 7 and 21 inactive days, archive at 60 inactive days
- daily schedule at 09:00 Europe/Riga (django-q2 Schedule, admin-editable)
- follow-up anchor resets on parent save and request_fix
- at/in excess of 60 days: archive; no reminder sent in the same sweep
- reminder recipient: verified parent-account email when present, else `claimed_email`; blank both means skip reminder (no timestamp), leave eligible for later retry; archive timing unaffected; email goes to `/register/` with standard one-time-code gate
- new `archived` status; retain: anchor, reminder timestamps, archive time, prior state, archive actor (null for automated)
- auto-archived draft/fix_requested can resume (restores prior state, resets timer); manual staff archive for draft/submitted/fix/rejected; approved cannot be archived; manually archived submitted/rejected show read-only in portal, no resume
- audit reminder, archive, resume — no PII in audit metadata
- out of scope: deletion/purge, staff reminders, SMS/WhatsApp, automatic reminders for submitted/rejected, new auth links, automatic reopening

### P1 — Field-set finalization + guardian-email-first verified registration gate
**Status:** completed

**Delivered outcome**
- guardian, member, and application field sets are finalized in code and tests
- one-time email code verification gates registration continuation and portal access
- verified continuation replaced anonymous draft-start as primary registration path
- `/portal/` now acts as chooser/dashboard for verified guardians
- `/applications/new/` starts a new verified registration with guardian-only prefill
- same-browser anonymous draft edit/submit fallback removed

### P2 — Visual system + registration UX redesign
**Status:** complete

**Delivered outcome**
- unified visual system applied across parent-facing flow: guardian-email entry, chooser/dashboard, registration form, parent portal/registration list — all match style guide with canonical tokens, readable typography on desktop/mobile, FK Cēsis identity
- registration form: grouped guardian, child/player, and document sections with shared template primitives
- document-upload UX: guardian and member documents clearly separated; active uploaded document state visible; replace/refresh action understandable
- OCR-prefill review UX: extracted values distinguishable via source badges (`manual_only`, `derived_system_filled`, OCR markers); user can correct without confusion
- validation UX: readable field errors; top-level error summary with anchor links to invalid fields; invalid-submit error summary with heading and anchor target
- no workflow regression: verified entry, chooser, continue draft, start new, save draft, submit still work; no insecure ownership regression
- no schema changes, no business rule changes, no admin redesign

**Why second**
- should be built on final entry-flow model, not current temporary draft model
- improves parent-facing clarity after identity gate is decided

**Target outcome**
- parent flow matches style guide and approved visual direction

### P3 — OCR integration + secure extracted metadata
**Status:** complete — live validation evidence in `docs/p3_tiny_idp_validation.md` (2026-05-22)

**Provider decision (2026-05-15):**
- Provider: **tiny-IDP** (only provider)
- Open risks: no Latvian-specific accuracy data; tiny-IDP post-incident operational resilience unverified; pricing not publicly documented; legal review of DPA still needed

**Why third**
- depends on final field model and stable registration flow
- introduces real extraction and sensitive metadata handling

**Delivered code outcome**
- stub/real OCR provider boundary exists in `apps/integrations/ocr.py` with real tiny-IDP runtime
- identity uploads for `guardian_identity` and `member_identity` trigger synchronous OCR in draft flow
- `member_portrait` stays outside OCR scope
- OCR success persists encrypted payload and encrypted summary in `DocumentExtraction`
- `/applications/new/` reuses active guardian identity document by default and merges prior OCR extraction into parent prefill
- parent workspace shows OCR source markers and decrypted OCR summaries
- admin review detail shows separate guardian/member preview sections, decrypted OCR summaries, and confidence values when provider returns them
- non-blocking OCR failure path is covered in tests
- classified exception mapping: `_classify_exception()` in `safe_extract_document_data` maps typed OCR errors (`provider_misconfigured`, `auth_failed`, `rate_limited`, `request_timeout`, `provider_unavailable`, `invalid_response`) to `Document.ocr_error_code`; unknown exceptions fall back to `provider_unavailable`
- canonical config names: `OCR_PROVIDER_MODE` (`stub` / `tiny_idp`), `TINY_IDP_API_URL`, `TINY_IDP_API_KEY`, `OCR_ENCRYPTION_KEY`

**Verification evidence**
- full suite green: `638 passed`
- lint green: `uv run ruff check .`
- types green: `uv run mypy .`
- live validation harness: `scripts/validate_tiny_idp/`, evidence in `docs/p3_tiny_idp_validation.md`
- live run on 2026-05-22 against `api.tiny-idp.com` surfaced and fixed three integration bugs (auth header, multipart field, response shape) before sign-off

### P3.5 — Async OCR UX + background-job baseline
**Status:** complete (2026-05-23 — phase shipping 2026-05-22, post-merge fixes 2026-05-23)

**Why between P3 and P4**
- P3 delivered real OCR but kept it synchronous: the form blocks for ~4–10 s per upload (live runs showed 4182–9609 ms on tiny-IDP). That latency dominates parent-facing UX.
- M1 already flags background-job baseline as missing. Pulling it forward here unblocks future async work (agreement-state sync in P5, billing sync in P6).
- Belongs before P4 because the agreement-platform sync introduced in P4 should be built on the same job runner, not bolted on later.

**Target outcome**
- Documents upload immediately on file selection (before form submit), in background.
- OCR runs in background after upload completes; the form remains interactive throughout.
- Per-document progress states are visible: `uploading`, `uploaded`, `ocr_running`, `ocr_done`, `ocr_failed`.
- Empty/whitespace fields auto-fill from OCR when it completes; fields that already contain a value display an inline OCR suggestion the user can accept or dismiss.
- Background-job runner adopted: **django-q2** (DB-broker default, single-instance friendly). Worker process documented in `AGENTS.md` run instructions.
- No regression of P3 secure-storage posture: encrypted payload + summary still persisted; non-blocking failure path preserved.

### P4 — Parent-flow UX polish + mobile-first workspace
**Status:** complete (2026-05-25) — Slices A–E delivered. Six pre-existing parent-flow defects surfaced during Slice E LAN verification are tracked in the new P4.5 quality-debt sweep below.

**Why fourth**
- P3.5 deferred its visual polish (spinners, chip styling, source badges, visibility-aware polling, failure-message Latvianization); consolidating leftovers now closes that loop before any new workflow build
- parents are using the live LAN baseline now; compounding clarity on their flow before staff-workflow expansion yields faster ground-truth value
- the approval-to-agreement phase (now P5) reshapes staff workflow, not parent UX — a stable parent surface lets P5 build without re-touching the wizard
- multilingual architecture remains an explicit non-priority (Section 8); the i18n work in this phase is Latvian copy normalization, not translation infrastructure

**Target outcome**
- P3.5 leftover polish landed: calm branded spinner during `ocr_running` ("Apstrādājam dokumentu…"); one-shot "Dokumenta apstrāde pabeigta. Persona atpazīta kā <First Last>." confirmation on `ocr_done`; refined OCR suggestion chip styling and source-badge visual consistency; visibility-aware polling (pauses while tab hidden, resumes on focus); Latvianized failure messages for upload/OCR/validation errors
- Latvian copy normalized across all parent-facing templates, partials, and inline JS strings; zero English leakage on parent flows; admin surfaces unchanged
- name normalization from OCR: ALL CAPS → Latvian title-case applied at the OCR-result-processing layer before the decrypted prefill summary is consumed; handles hyphenated compound surnames and particles; encrypted payload at rest is unchanged
- step-gated wizard with inline validation and auto-save: "Turpināt" CTA on each step disabled until that step's required fields are valid; validation on blur for first-touch and on change for previously-invalid fields; inline error messages; draft auto-saves with ~500 ms debounce on field change, plus on blur and on step transition; subtle "Saglabāts" indicator; transient save failures retry silently; auto-save preserves `fix_requested` status; ownership posture unchanged
- personal data consent on the ID-documents step: required checkbox at the top of step 1; expandable inline T&C (default Latvian draft, pending legal review); "Turpināt" on step 1 disabled until checkbox ticked AND step-1 fields valid; `personal_data_consent_at` and `personal_data_consent_version` persist on `RegistrationApplication`; existing in-flight drafts re-consent on resume
- document/photo upload with camera capture: each upload slot exposes "Augšupielādēt failu" and "Uzņemt attēlu" (HTML `capture="environment"`); no custom `getUserMedia`; camera control hidden gracefully on unsupported devices; reuses P3.5 async upload + OCR enqueue path
- mobile-first registration workspace: `/applications/<id>/` wizard laid out narrow-viewport-first then enhanced for desktop; sticky primary CTA; progressive disclosure; ≥44 px touch targets
- entry + chooser + portal polished: `/register/`, `/register/verify/`, `/portal/`, parent registration list audited for mobile breakpoints, empty/error state clarity, visual cohesion with workspace
- cross-cutting UX primitives: shared empty-state and error-state partials; consistent spinner/toast/inline-error patterns
- minimal schema change scoped to consent: two new nullable fields on `RegistrationApplication` (`personal_data_consent_at`, `personal_data_consent_version`); no other model changes, no admin redesign, no new business rules

### P4.5 — Parent-flow quality-debt sweep
**Status:** complete (2026-05-25)

**Why interleaved**
- Each item is a real user-visible defect or UX gap surfaced during the Slice E manual LAN check on 192.168.3.245. They predate Slice E (earlier P3 / P3.5 / P4 Slice A–B), so they were correctly out of Slice E scope, but they should land before P5's approval-to-agreement work starts shaping staff workflow on top of the same parent surfaces.

**Target outcome**
- Member identity document + member portrait correctly reflect upload state on the workspace (not "not added" after a successful upload + OCR completion).
- New-registration prefill: member fields are not auto-filled from prior applications (only guardian fields carry over); guardian-field prefill does not double the value.
- OCR stub emits the canonical fields the live extractor produces, including `date_of_birth`, so the workspace's prefill path can populate member birth date.
- Mobile users can jump between wizard steps non-linearly (back-navigation already works; forward jump to a previously-visited step should also work).
- New-registration summary step shows "Iesniegt pieteikumu" as the primary action and drops the redundant "Saglabāt melnrakstu" button (autosave already persists the draft).
- On `edit` / `fix_requested` resumption, the step-gating logic recognises pre-filled valid values on initial load and enables "Turpināt →" without requiring a re-touch.

**Out of scope for P4.5**
- Anything that requires a model migration beyond what is needed for the OCR stub schema alignment.
- Translation infrastructure or admin redesigns.
- New OCR providers.

### P5 — Approval-to-agreement flow
**Status:** complete — all slices delivered and LAN-verified; signed off 2026-06-07
- Slice A delivered 2026-05-27 — admin review uses Django admin shell (`admin/base_site.html`), thumbnail grid per document kind opens a `<dialog>` lightbox on click, member portrait surfaced, active vs replaced docs distinguished via `<details>` history with per-doc `preview_kind`; OCR readout uses Latvian-labeled `<dl>` + translated confidence chips; approval-ready inspection grouped on one screen. Covers acceptance items 1 + 2 (item 4 was already implemented pre-Slice A via `approved_member_id` early-return). Includes Revision A (admin styling pivot away from fk-* branding + thumbnail/lightbox UX) and Slice A.1 (templated review-action emails with application/portal URL).
- Slice B delivered 2026-05-28 — training-group assignment inline on the review detail page (during approval via a bundled dropdown; post-approval via a Treniņu grupa module with reassign/clear). New `assign_training_group` service. Approve email enriched with the assigned group name when assignment happens at approval time. Currently-assigned-but-inactive groups surface with a `(neaktīva)` marker so existing state is never hidden. No model changes. Item 3 closed.
- Slice C delivered 2026-05-29 — internal-only Agreement domain (new `apps/agreements/` app): `Agreement` model with `ForeignKey(Member)` + `is_current` flag and partial `UniqueConstraint` enforcing at most one current per member; state machine `generated → sent → signed` with `void` + regenerate-after-void; auto-created inside `approve_application` (now `@transaction.atomic`) honouring the application's `preferred_agreement_signing` (default `electronic`); admin Līgums module on the review-detail page with five POST transitions; parent portal + workspace render Latvian status copy via the `agreement_status_copy` helper; plain-text emails on `sent`, `signed`, and `void` (Slice D will suppress these for the electronic path); Django admin `VIEW ON SITE` link bridges from the read-only Agreement detail to the review-detail page; bidirectional sync invariant keeps `application.preferred_agreement_signing` and `agreement.signing_path` always-equal post-approval; backfill migration creates Agreements for approved Members from before Slice C. DocuSeal reservation fields (`external_*`) on the model stay empty until Slice D. Items 5, 7, 11 closed.
- Slice D delivered 2026-06-06 — DocuSeal self-hosted adapter + signed-state sync + manual signing tracking (items 6, 8, 9, 10). New `apps/integrations/agreement_platform.py` boundary (stub/docuseal dispatch on `AGREEMENT_PROVIDER_MODE`, exception taxonomy, frozen `SubmissionResult`) + concrete `apps/integrations/docuseal.py` provider (HTTP via `requests`, `X-Auth-Token`, status→exception mapping, HMAC-SHA256 webhook verify). django-q2 jobs create/sync/archive submissions with transient-retry vs terminal-fail classification (`external_state="failed"` + `external_error_code` → Latvian copy via `apps/agreements/messages.py`). Electronic path: optimistic `sent`, sent/signed guardian emails suppressed (DocuSeal notifies), enqueue create; empty guardian email degrades to paper; void enqueues archive. HMAC-verified `submission.completed` webhook (`integrations/docuseal/webhook/`, mounted before the registrations catch-all) drives `sent`/`generated` → `signed`; bad signature 403, all other cases ack 200. Līgums module surfaces the failed-state error + retry and a live-submission DocuSeal link + manual sync button. Migration `0003_agreement_external_error_code`. Closes P5.
- P5 Slice D follow-up (2026-08-24) — DocuSeal agreement document preview. Both signing paths now create a DocuSeal submission on `mark_agreement_sent` (electronic with `send_email=True` so DocuSeal sends the signing email, paper with `send_email=False` because the club email already informed the guardian); `void_agreement` archives any non-empty `external_id` regardless of signing path and retains the id so historical download controls stay visible. New `apps/agreements/document_proxy.py` exposes `build_agreement_document_response(agreement, *, disposition)` (valid dispositions: `inline`, `attachment`; everything else → `Http404`) which streams the PDF through Django — the DocuSeal document URL is never rendered, bookmarkable, or persisted. New `apps/integrations/agreement_platform.DocumentStream` + `stream_submission_document(external_id)` boundary; the real provider selects `application/pdf` first, falls back to the first available document, fetches the selected URL via the existing `_request(..., stream=True)`, and closes the upstream response in `finally`. Three staff surfaces share the proxy through named routes: Family hub (`admin:members_guardian_docuseal_document`), Registration admin (`admin:registrations_registrationapplication_docuseal_document`, with `member_id=application.approved_member_id` ownership guard), Agreement admin (view-only `has_view_permission` for staff, `change_form_template` embeds an iframe + download anchor, `has_change_permission` stays False). A shared `templates/admin/_agreement_list.html` partial renders the per-row state label + signing path + download link for any non-empty `external_id` agreement; Family hub prefetches `members__agreements` with a filtered `Prefetch` to avoid per-child N+1. No migrations; `uv run pytest -q` → 1956 passed; `uv run ruff check .` → clean; `uv run mypy .` → clean. Live DocuSeal validation pending — no claim of production sign-off in this status line.

**Why fifth**
- agreement is business basis for billing
- admin review quality should improve before agreement decisions
- simpler first slice avoids premature in-app e-sign orchestration

**Target outcome**
- inline admin document preview in approval flow
- training-group assignment workflow
- generate agreement after approval
- track agreement state from external agreement platform

### P6 — Billing / Invoice Ninja sync
**Why sixth**
- should follow agreement flow in business sequence

**Target outcome**
- membership plan rules
- sibling discount
- automatic billing trigger after agreement platform `completed` state
- Invoice Ninja sync and payment-status visibility

**Status:** complete — live Invoice Ninja push/read-back validation complete (2026-06-09, `in.mplytics.eu`). Acceptance items 7, 8, 9 addressed and 1, 2 verified by Slice C. All code complete + gates green (1115 passed). Live-IN end-to-end validation (push + read-back) confirmed: product + client created (client carries `custom_value1=guardian.pk`), 10 invoices created, idempotent re-push, dedup lookups verified, product-note pollution fixed, payment read-back (full/partial/unpaid) verified via `payments[].date` field.
- Slice A delivered 2026-06-07 — local-only billing domain (new `apps/billing/` app): `MembershipPlan` (staff-editable plan config, one active row by convention) + `BillingRecord` (one per `(member, season)`, money snapshotted at creation, draft/confirmed + upfront/installments choices, manual override). Pure sibling-discount engine (`compute_billing_amounts`) derives the discount from the guardian's children (earliest-created full price, rest discounted; opt-out reuses `support_club_instead_of_multi_child_discount`) plus an installment-schedule helper. `agreement_signed` signal emitted from `mark_agreement_signed`; billing connects a receiver in `BillingConfig.ready()` that auto-creates a DRAFT `BillingRecord` on signing (idempotent; no-ops without an active plan). `recompute_billing_record` + admin plan/record surfaces with a `Pārrēķināt no plāna` action. New `preferred_payment_mode` registration field (`Maksājuma veids`). `backfill_billing` management command for pre-existing signed agreements. No Invoice Ninja calls — that is Slice B. Gate after Slice A: 1053 passed, ruff + mypy clean. **Manual LAN smoke confirmed + signed off 2026-06-07** (7/7 acceptance items: plan activation, signing→draft trigger, billing admin surface, recompute action draft-update + confirmed-skip, idempotent `backfill_billing`, parent `Maksājuma veids` render+persist; sibling discount + opt-out via the green discount-engine unit suite). Plan: `docs/superpowers/plans/2026-06-07-p6-slice-a-billing-domain.md`.
- Slice B delivered 2026-06-08 — admin-confirmed Invoice Ninja push (push-only; payment read-back is Slice C). New `apps/integrations/invoice_platform.py` boundary (stub/`invoiceninja` dispatch on `INVOICE_PROVIDER_MODE`, exception taxonomy, frozen result dataclasses) + `apps/integrations/invoice_ninja.py` provider (HTTP via `requests`, `X-Api-Token`, status→exception map incl. 429→transient, duplicate-invoice-number idempotency recovery). Mapping: Guardian→IN Client, MembershipPlan→IN Product (mirrored, referenced by derived `product_key`), each child's `BillingRecord`→its own invoice stream (no sibling consolidation), upfront=1 invoice / installments=one IN invoice per `derive_installment_schedule()` row, net per line with the sibling discount as a Latvian note. New `BillingInvoice` model (one row per installment) + `external_*` sync fields on `Guardian`/`MembershipPlan`/`BillingRecord`. `push_billing_record` django-q2 job (ensure product → ensure client → materialize → create invoices → roll up; deterministic `{PREFIX}-{record}-{seq}` numbers for idempotency; transient-retry vs terminal-fail with Latvian error copy). `BillingRecordAdmin` "Izrakstīt rēķinus (Invoice Ninja)" confirmed-only action. Gate after Slice B: 1080 passed, ruff + mypy clean. **Manual LAN smoke confirmed + signed off 2026-06-08** (stub provider mode + django-q worker): confirm→push→`synced` with 10 `BillingInvoice` rows, verified IN payload (number/product_key/Latvian label), idempotent re-push, draft skipped, and a testing refinement so already-`synced` records are reported separately rather than re-counted as pushed. Live-IN end-to-end deferred until an instance is provisioned. Plan: `docs/superpowers/plans/2026-06-07-p6-slice-b-invoice-ninja-push.md`.
- Slice C delivered 2026-06-08 — payment read-back + nightly scheduled sync + sync health (acceptance items 7, 8, 9; verifies 1, 2). `invoice_platform.fetch_invoice_payment` + provider `GET /invoices/{id}` with IN `status_id`→`payment_status` mapping (+ amount-derived fallback) and latest-payment-date extraction; payment-projection fields on `BillingInvoice`/`BillingRecord` (migration `billing/0004`, new `PaymentStatus` choices). `sync_billing_payments` nightly batch sweep (per-row error isolation) + `sync_billing_record_payments` manual per-record sync (terminal-error surface / transient re-raise), rolled up by `roll_up_payment_status`. Nightly django-q2 `Schedule` via idempotent data migration `billing/0005` + configurable `BILLING_PAYMENT_SYNC_HOUR`. Read-back terminal errors land on a dedicated `BillingRecord.payment_error_code` (migration `billing/0006`), separate from the push-side `external_error_code`. Admin: confirmed-only "Pārbaudīt maksājumus (Invoice Ninja)" action, payment columns/filter, read-only `BillingInvoiceInline`. Folded in the deferred Slice-B dedup hardening (`ensure_product` by `product_key`, `ensure_client` by `custom_value1=guardian.pk`) and an honest `backfill_billing` count. Gate: 1114 passed, ruff + mypy clean (240 files). Fixed a pre-existing TZ gap (no `TIME_ZONE`/`USE_TZ` was set → Django default America/Chicago): now `TIME_ZONE="Europe/Riga"` + `USE_TZ=True`, so the nightly hour is interpreted in local time. **Live-validated against a real Invoice Ninja instance (2026-06-09):** push (product/client/invoice create + dedup + dup-number recovery) and read-back (paid/partial/date mapping) both confirmed end-to-end through the django-q worker. **Six stub-hidden bugs found + fixed live:** (1) missing `X-Requested-With`/`Accept` headers (IN returned 200+HTML on errors); (2) dup-number message text; (3) `?include=payments` for the payment date; (4) generic line note + invoice `public_notes` to stop product-note pollution; (5) client/product dedup trusting `rows[0]` from IN's ignored `?custom_value1=`/`?product_key=` filters → narrow with `?filter=` + exact-match client-side; (6) dedup reusing archived/soft-deleted rows → `?status=active` + skip `is_deleted`/`archived_at`. Test suite hardened to never hit live providers from `.env`. Gate: 1126 passed, ruff + mypy clean. **Follow-ups deferred:** invoices push as IN **Draft** (auto-issue vs. staff-send policy); guardian dedup-by-email (repeated registrations create separate guardians → separate clients + no sibling linkage). **Operational note:** wiping IN data requires clearing Django `external_*` ids; restart the `qcluster` worker after task-code changes (no hot-reload). Remaining P6 close-out: confirmation pass on the deployed cloud `:dev` artifact.
- Installment calendar + per-plan due day delivered 2026-06-09 (completes acceptance item 6) — `derive_installment_schedule` now skips configured break months (per-plan `skip_months`, default July + December) placing N real installments (Jan–Jun + Aug–Nov for a Jan start), each due on a per-plan `payment_due_day` (default 20, clamped to month length); migration `billing/0007`; go-forward only. Gate: 1123 passed. Plan: `docs/superpowers/plans/2026-06-09-p6-installment-calendar-due-day.md`. Design: `docs/superpowers/specs/2026-06-08-p6-slice-c-payment-readback-sync-health-design.md`.
- Guardian-identity Slice A delivered 2026-06-10 — canonical `Guardian` 1:1 with `ParentAccount`, resolved at initiation and reused at approval; sibling-discount linkage now holds for all go-forward registrations. Gate: 1133 passed, ruff + mypy clean. Plan: `docs/superpowers/plans/2026-06-09-p6-guardian-identity-slice-a.md`. Spec: `docs/superpowers/specs/2026-06-09-p6-canonical-guardian-identity-design.md`. **LAN-acceptance verified 2026-06-10** (live Invoice Ninja); scenarios A–E + H pass — see the AGENTS.md Slice A entry.
- Concurrent-push dedup fix delivered 2026-06-10 (found during the Slice A LAN acceptance, scenario F) — parallel `push_billing_record` workers for sibling records created **duplicate Invoice Ninja clients + products** via an unlocked check-then-create on the shared guardian/plan. Fixed with `select_for_update`-locked `_ensure_client_id` / `_ensure_product_id` helpers in `apps/integrations/tasks.py`; re-test confirmed one client + one product per parent. Gate: 1137 passed. (Latency follow-up: the outbound IN call runs while the row lock is held — fine at current scale, revisit under load.)
- Guardian-identity Slice B1 delivered 2026-06-10 — read-through propagation. 5 guardian-read accessors on `RegistrationApplication` (`guardian_name`, `guardian_pid`, `guardian_contact_phone`, `guardian_address`, `guardian_contact_email`); Guardian profile now populated at draft-save; templates, workspace `initial` dict, prefill, phone-sync, and review-notification read via the accessors; `approve_application` no longer copies the snapshot. Editing a guardian's profile now propagates to every application and agreement (agreements read `member.guardian.*` for free). The `guardian_*` columns remain (dual-written); column drop is Slice B2. Gate: 1146 passed, ruff + mypy clean. Plan: `docs/superpowers/plans/2026-06-10-p6-guardian-identity-slice-b1-read-through.md`.
- Guardian-identity Slice B2 delivered 2026-06-11 — drop guardian columns. The five `guardian_*` columns dropped from `RegistrationApplication` (migration `registrations/0010`); read accessors now read `Guardian`/`ParentAccount` only (no column fallback); read-through is fully landed (B1 + B2). Only Slice C remains (locked-profile UX + admin email change). Gate: 1149 passed, ruff + mypy clean.

### P7 — Admin operations / export / audit polish
**Why seventh**
- builds on earlier workflow completion
- improves day-to-day operations and controls

**Target outcome**
- CSV export
- search/filter polish
- audit completion
- document/admin UX polish

### P8 — Agreement lifecycle ✅ COMPLETE (2026-06-30)
**Why eighth**
- extends delivered approval-to-agreement flow beyond the initial generated/sent/signed/void states
- should happen before deeper billing renewal work because amendments and discontinuation can change billing obligations

**Target outcome**
- staff can amend an active agreement without losing the original history
- staff can discontinue membership/agreement cleanly with reason, date, audit trail, and parent-visible status
- agreement replacement/regeneration rules are explicit and safe around already-signed agreements
- downstream billing behaviour is defined for amendments, discontinuation, and replacements
- DocuSeal / manual-signing states remain understandable after lifecycle changes

### P9 — Billing plan lifecycle
**Status:** complete (2026-07-03) — `Agreement` owns explicit `billing_plan` + `first_billing_month`; `MembershipPlan.is_default` + `billing_start_cutoff_day` with single-default DB constraint and `default-is-active` validation; preselected default plan + derived first-billing-month at `create_agreement_for_member`; `mark_agreement_signed` refuses to mutate state without a billing plan; `set_billing_setup` admin action; selected-member `renew_member_billing` action; draft-only `reassign_draft_billing_record` action (blocks confirmed/sent invoices). Four new `AuditEvent` choices: `BILLING_PLAN_ASSIGNED`, `BILLING_RECORD_RENEWED`, `BILLING_RECORD_RECREATED`, `BILLING_RECORD_REASSIGNED`, `BILLING_RECORD_AMOUNT_OVERRIDDEN`. Spec/plan: `docs/superpowers/{specs,plans}/2026-07-02-p9-billing-plan-lifecycle*`. Gate: 1565 passed, ruff + mypy clean, no migrations.

**P9 extensions (2026-09-05):** `MembershipPlan.is_default` now supports atomic default-plan replacement (old default becomes non-default, new default activates in one transaction). `MembershipPlan.external_product_id` remains integration-owned and hidden from `MembershipPlan` staff add/change forms. Signed applications create a next-season individual draft `BillingRecord` under the same agreement. Direct `BillingRecord` deletion blocked at admin level; staff-confirmed current-season recreation uses no Invoice Ninja lookup and emits redacted audit events. Bulk renewal remains out of scope. **LAN acceptance signed off 2026-09-07:** staff confirmed signed-agreement next-season controls appear after the real signing transition and work as expected.

**Why ninth**
- extends delivered billing instead of changing the signed-agreement trigger ad hoc
- removes the current "latest active plan wins" ambiguity before renewals matter
- builds on agreement-lifecycle rules for amendments and discontinuation

**Target outcome**
- explicit billing-plan assignment for new agreements
- staff can choose or override the plan before billing-record creation
- existing members can be renewed into a next-season plan
- draft billing records can be reassigned safely
- confirmed/synced invoices are never silently mutated; changes use explicit renewal or adjustment flow

### P10 — Public-site analytics + registration funnel
**Status:** Dev complete — parent opt-in consent gate added 2026-12-08; provider/dashboard smoke pending before production enablement.

**Why tenth**
- public launch needs basic evidence about what visitors use before more admin-only workflow polish
- registration funnel visibility helps diagnose drop-off without reading logs or guessing from support messages
- parent portal ops signals help catch confusing empty/error states without tracking sensitive staff/admin work

**Delivered outcome**
- Platform comparison selected Plausible-first (`stub` + `plausible` provider modes), with Umami as fallback and Matomo/PostHog rejected as too heavy/broad for P10.
- Browser analytics and server analytics are independently flag-gated (`ANALYTICS_BROWSER_ENABLED`, `ANALYTICS_SERVER_ENABLED`) and disabled by default.
- Both channels are also gated behind an explicit parent opt-in (2026-12-08): a signed `HttpOnly` consent cookie written by a CSRF-protected POST, deny-by-default for missing/malformed/expired choices, change/withdraw controls on every parent page plus `/sikdatnu-politika/`, and `Vary: Cookie` + private/no-cache headers on consent-dependent HTML. Refusal leaves registration, the portal, the session, and CSRF working.
- Parent-only browser instrumentation emits fixed page/CTA/empty/error/validation hooks; admin pages never render analytics scripts.
- Server milestones emit `registration_start`, `email_verified`, and `application_submitted` without blocking user flow on provider failure.
- Referral attribution supports `/register/?ref=coach-a`, sanitizes to `[a-z0-9_-]` (max 64), consumes the session after first application creation, persists `RegistrationApplication.referral_code`, and sends only the safe `referral_code` property.
- Payloads are allowlist-only for event properties and exclude names, emails, phone numbers, personal IDs, document metadata/filenames, free-text form values, and model PKs. Request metadata (page URL, user agent, and per-adapter/provider the client IP) is sent; provider-side cookies, IP handling, and retention are provider-dependent and unverified here.
- GDPR/privacy posture and production enablement checklist are documented in `docs/analytics.md`; live provider/dashboard smoke remains required before enabling in production.

### P11 — Family admin action hub
**Status:** dev complete (2026-07-09, extended 2026-08-24) — family action queue + Guardian family hub delivered inside Django admin. Staff can review family lanes, approve/request-fix/reject applications, send/sign/retry/sync/void/regenerate agreements, start minor/material amendments, discontinue memberships with invoice selection, confirm/push/sync billing, and inspect the unified `Norēķini un rēķini` block with invoice rows. Statuses render as icon + badge + next-action labels. Agreement billing-plan setup is available before signing, the Guardian changelist shows a next-action column and sorts action-needed families first, the Līgumi lane lists every agreement with a non-empty `external_id` (current + history, paper + electronic) and renders the **Lejupielādēt ģenerēto līgumu** download link through the staff-only Family hub proxy, missing training groups can be assigned inline from **Dalība**, and kit size appears as one canonical **Formas izmērs** value; legacy shorts values stay hidden here. DocuSeal document URLs are never rendered, bookmarkable, or persisted to the database — the proxy fetches each PDF server-side from `stream_submission_document` and yields it through Django. The same shared partial and proxy drive the Registration admin Līgums module and the Agreement admin read-only change page (inline iframe + download anchor). Verification: `uv run pytest -q` → 1956 passed; `uv run ruff check .` → clean; `uv run mypy .` → clean; `uv run python manage.py makemigrations --check` → no changes. Live DocuSeal validation pending — no claim of full production sign-off in this status line.

**Why eleventh**
- staff currently jumps across many Django admin pages to process one family end-to-end
- all underlying service paths already exist (P5–P8); this is presentation/orchestration only
- unlocks faster workflow before adding more billing/parent-facing features

**Target outcome**
- one admin page per family (Guardian) showing applications, agreements, membership, billing/invoices across all children
- action-needed queue as primary entry point, family hub as drill-down
- common actions (approve/request-fix/reject, agreement send/sign/retry/sync/void/regenerate/material amendment, membership discontinuation, billing confirm/push/send/sync) available from the hub
- agreement void and membership discontinuation are clearly separate lanes/actions
- BillingRecord and BillingInvoice shown as one "Norēķini un rēķini" block grouped by child + season
- admin family/member kit-size controls show one form-size field instead of separate shirt/shorts values
- statuses rendered as icon + badge + next-action label, not raw model state strings
- no new business logic, no new model states, no new service methods
- deep edits remain on existing admin change pages

### P12 — Parent invoice visibility
**Status:** dev complete (2026-07-13)

**Why twelfth**
- builds on Invoice Ninja sync and payment read-back already delivered in P6
- gives parents self-service visibility before adding more invoice types

**Target outcome**
- parent portal lists all invoices for the guardian's children
- invoice rows show member, season or event, amount, due date, sent/payment status, and sync freshness
- safe Invoice Ninja payment/view link is shown only when available
- parent access is limited to the verified guardian's own invoices

**Delivered**
- issued membership invoices visible on existing `/portal/`, grouped by child + season
- rows show sequence, due date, amount, sent status, payment status, sync freshness timestamp
- safe stored Invoice Ninja URL opens through Django ownership-check proxy (not raw external link)
- future draft / unissued installments hidden from parent view
- custom invoices remain out of scope (P19)
- verification evidence: targeted P12 tests 28 passed; full gate `uv run pytest -q` → 1703 passed, `uv run ruff check .` → passed, `uv run mypy .` → passed, `uv run python manage.py makemigrations --check` → no changes; code review approved

### P13 — Invoice Ninja client name mapping
**Status:** dev complete incl. mirror cleanup (2026-07-15)

**Why thirteenth**
- Invoice Ninja clients expect separate first-name / family-name values
- MMS previously had one canonical parent full-name field, which made client records weaker and invoice presentation less clean
- this is crucial for MVP billing polish before adding custom invoices

**Delivered**
- `Guardian.first_name` and `Guardian.family_name` added with safe backfill migration `members/0010_guardian_name_parts`; backfill rule uses the last token as family name and earlier tokens as first name
- `Guardian.full_name` mirror dropped by `members/0011_remove_guardian_full_name`; `Guardian.display_name` now derives from `first_name` + `family_name`
- parent registration now renders separate **Vecāka vārds** and **Vecāka uzvārds** fields; production `guardian_full_name` alias removed after backfill cleanup
- guardian OCR maps provider `first_name` / `last_name` into explicit guardian fields and source keys
- Guardian admin edits explicit name fields, shows derived `display_name` read-only, and keeps ParentAccount-owned email/phone consolidation intact
- Invoice Ninja client contact payload sends separate `first_name` and `last_name` while preserving client `name`/`display_name` and `custom_value1` dedup behavior
- display surfaces, DocuSeal payloads, email contexts, exports, and admin search now use `display_name` or explicit name parts; stale mirror sync helpers removed
- verification evidence: cleanup targeted sweep `uv run pytest -q ...` → 290 passed; full gate `uv run pytest -q` → 1757 passed, `uv run ruff check .` → passed, `uv run mypy .` → success (418 source files), `uv run python manage.py makemigrations --check` → no changes; grep check found only historical migrations plus intentional negative tests

### P14 — Family discount tiers
**Status:** complete (2026-07-15)

**Why fourteenth**
- replaces the flat `MembershipPlan.sibling_discount_percent` with graduated tiers (0 %, 50 %, 75 %, 100 %) computed at billing-record creation time
- the discount schedule is fixed club policy, not configurable per plan
- 100 % tier records exist locally for history but do not materialize, push, send, or sync Invoice Ninja invoices

**Target outcome**
- graduated sibling discount: 1st child 0 %, 2nd 50 %, 3rd 75 %, 4th+ 100 %
- ordered by current signed agreement's `signed_at` with `Member.pk` tie-break
- guardian and season isolation for tier computation
- opt-out child occupies its rank but is full-price
- discontinued member (or effective date ≤ first due date) excluded from ranking
- snapshot computed tier atomically under a guardian-row lock
- staff can override draft record total with a required reason (audited; reason excluded from metadata)
- `MembershipPlan.sibling_discount_percent` removed; `BillingRecord.sibling_discount_percent_applied` retained as snapshot

**Delivered**
- Fixed 0/50/75/100 % ranks use current signed agreements ordered by `signed_at`, then member pk; normal signing is season-scoped and guardian-row locked.
- P9 billing-only renewal ranks the guardian's current signed family across seasons; a member without a current signed agreement remains full-price.
- Opt-out stores actual 0 %, stays full-price, and keeps rank; draft recompute/reassign preserve snapshots; blank `first_billing_month` stays blank while scheduling falls back to plan defaults.
- Zero-total records create no Invoice Ninja rows or provider calls and end locally `synced`; draft overrides require a reason including €0, confirmed records lock changes, and audit metadata excludes reason text.
- `MembershipPlan.sibling_discount_percent` is removed; migrations `core/0007` and `billing/0014` landed. Verification: 1791 passed; ruff, mypy, and migration check clean.

### P15 — Calendar-year partial billing ✅ DEV COMPLETE (2026-07-21)
**Why fifteenth**
- extends billing for mid-season signups before adding custom invoices
- ensures parents are only charged for the remaining billable months of the calendar year
- existing records and invoices remain untouched

**Target outcome**
- new agreements only: existing billing records and invoices are not affected
- staff derives default first billing month from plan cutoff; may choose any month inside the plan's season year, including one that already started (2026-12 revision removed the cutoff-derived floor)
- partial total = annual amount × remaining scheduled billable installments ÷ total plan installment count (skip months excluded from count)
- family discount applied after partial calculation
- staff may override total with a reason; system splits it across remaining scheduled installments
- if no billable month remains in the calendar year, staff must explicitly select an active next-year plan before signing (never silently reuse current-year price)

**Delivery state:** DEV COMPLETE. Implementation landed on `dev`. Deterministic test-only clock pin applied; full suite 1956 passed; `ruff`, `mypy`, and `makemigrations --check` green. Not yet LAN-signed-off. Design spec: `docs/superpowers/specs/2026-07-21-p15-calendar-year-partial-billing-design.md`.

**Revision 2026-12-09:** the cutoff-derived first billing month is now a preselection default only. `set_billing_setup` and `reassign_draft_billing_record` accept any month inside the plan's season start year, including one that already started; the season-year refusal, skip-month normalization, snapshot count/base derivation, draft/confirmed/pushed/sent fences, and audits are unchanged. Retired the Latvian "pirms pirmā pieejamā rēķina mēneša" refusal from all three admin surfaces. This intentionally supersedes the "never backdate" line above.

**Concurrency hardening 2026-12-09:** after review found TOCTOU races, `reassign_draft_billing_record` now locks the `BillingRecord` row and re-reads status/invoices/push-claim inside one transaction before deleting or rewriting installments, and then locks the agreement row before syncing its intent. Both confirm writers (billing admin confirm/confirm-and-push, family-hub confirm), `enqueue_push_billing_record`, the `push_billing_record` claim, `set_billing_setup` and `mark_agreement_signed` take or are ordered by the same locks, so confirmed/pushed billing can no longer be reassigned and a month can no longer be written onto a just-signed agreement. Lock order is record → agreement; no path takes agreement → record. Focused regression tests (including a real PostgreSQL lock test) are in `tests/billing/test_billing_lock_coordination.py`.

**Safety follow-ups 2026-12-09 (review BLOCKED fixes):** `record_audit_event` now writes inside a nested savepoint, so a database error in the audit insert can no longer abort the service transaction (proof: the PostgreSQL regression shows signing still persists, emails and signals while only the audit row is lost). The billing admin change form now locks the row and writes only the three fields it owns (override, reason, status), so a stale form can no longer undo a reassignment or a committed push claim, and a stale draft must not reopen a confirmed record. A committed push claim is reported honestly (`Rēķinu izrakstīšana jau notiek`) instead of promising a new push; there is no automated retry for an abandoned claim — operator guidance lives in `docs/admin-hub.md`. Bulk and family-hub push actions skip a pending claim without counting or auditing it, and a refused admin save now suppresses both the success banner and the admin ChangeLog entry. The Hub's confirmed-record reason states that the plan is locked and must not be reopened, and the autosend note is conditional (already-pushed invoices, enabled sweep, successful processing).

### P19 — Custom invoices
**Why nineteenth**
- extends billing beyond membership dues after parent invoice visibility, client name mapping, family discount tiers, and calendar-year partial billing exist
- covers one-off commercial tournaments, camps, kit, and other special events without abusing membership plans

**Target outcome**
- staff can create one-off invoices for a guardian/member with description, amount, and due date
- custom invoices use the same Invoice Ninja push, sync-health, send, and payment-status model where possible
- parent portal shows custom invoices alongside membership invoices
- creation, push, send, failure, and payment-sync actions stay audited

### P20 — Coaches and training groups
**Why twentieth**
- extends the member/training-group admin model before adding attendance or coach-facing workflows
- keeps coach data structured instead of burying it in free-text group names

**Target outcome**
- staff can create and manage coach records
- one or more coaches can be linked to each training group
- coach names are visible on training-group and member admin surfaces
- parent-visible coach info stays optional and explicitly scoped later
- coach portal, attendance, and messaging remain out of this slice

### P21 — Calendar + WhatsApp attendance integration
**Why later**
- explicitly future scope
- likely separate platform/integration boundary

**Target outcome**
- calendar integration, likely external platform such as Google Calendar
- automated WhatsApp attendance polling integration

### P22 — Daily submitted-registration digest notification
**Status:** full CI-equivalent PostgreSQL suite passed locally (2026-07-27: 1855 tests, ruff, mypy, migration check); GitHub CI rerun and LAN acceptance pending.

**Why twenty-second**
- staff need a dependable daily reminder for submissions without repeatedly polling the admin changelist
- reuses the existing Django mail and django-q2 Schedule foundations; no new service or dependency

**Target outcome**
- one Latvian plain-text Bcc digest per day for configured active staff users
- each row shows child and guardian names, Riga submission time, current status, and a direct admin link
- recipients are configured by a superuser in Django admin; Schedule time is admin-editable after its 08:00 Europe/Riga seed
- each initial submission and correction resubmission is delivered at least once; failed sends leave rows pending for the next daily run
- contact details, personal IDs, addresses, documents, and review messages stay out of the email

---

## 5. Acceptance criteria by priority block

### P1 acceptance — Field-set finalization + guardian-email-first verified registration gate
**Status:** complete

P1 is complete when all of the following are true:

1. Guardian field set is finalized:
   - required / optional fields decided
   - validation rules decided
   - source mapping decided for each field
2. Child/player field set is finalized:
   - required / optional fields decided
   - validation rules decided
   - source mapping decided for each field
3. Registration entry starts with guardian email only.
4. Email code is primary entry verification method:
   - short-lived
   - single-use
   - rate-limited
   - typed email alone grants nothing
5. Existing guardian flow works:
   - verified code attaches to existing guardian account
   - user lands on chooser/dashboard
   - if draft exists, **continue draft** is primary action
   - **start new registration** is available on same screen
   - past/current registrations list is visible on same screen
6. New guardian flow works:
   - verified code creates/establishes verified session/account
   - user can continue into new registration flow
7. Same verified gate protects both registration continuation and portal access.
8. Old insecure ownership path is removed:
   - typed email can no longer auto-link or expose another guardian’s registrations
9. Tests prove behavior:
   - existing guardian code flow
   - new guardian code flow
   - chooser behavior
   - continue-draft priority
   - start-new option visibility
   - registrations-list visibility
   - cross-account exposure regression

Verification evidence captured in current codebase:
- full suite green: `349 passed`
- registration suite green: `229 passed`
- lint green: `ruff check .`
- types green: `mypy .`

### P2 Task 4 — Document state, OCR source cues, error summary
**Status:** complete

**Delivered outcome**
- Reusable document card partial (`document_card.html`) shows filename, kind label, active state, and replace action in parent workspace.
- Error summary uses `items` parameter to render field label, validation message, and anchor link to invalid field.
- Source badges render for `manual_only`, `derived_system_filled`, and OCR markers using `SOURCE_LABEL_MAP` in `presentation.py`.
- Invalid-submit error summary shows heading, field label, validation message, and anchor target.
- No schema changes, no business rule changes, no admin redesign.

### P2 acceptance — Visual system + registration UX redesign
**Status:** complete

P2 is complete when all of the following are true:

1. Style guide is applied on parent-facing flow:
   - canonical tokens used
   - typography readable on desktop/mobile
   - public pages reflect FK Cēsis identity
2. Guardian-email entry page is redesigned:
   - clear first step
   - email + code flow feels obvious
   - calm branded entry experience
3. Existing-guardian chooser/dashboard is redesigned:
   - resumable draft is primary if present
   - **start new registration** on same screen
   - past/current registrations visible
   - next action obvious
4. Registration form is redesigned:
   - grouped guardian, child/player, and document sections
   - shared template primitives used
   - layout supports later designer polish
5. Document-upload UX is clearer:
   - guardian and member documents clearly separated
   - active uploaded document state visible
   - replace/refresh action understandable
6. OCR-prefill review UX is clear:
   - extracted values distinguishable
   - user can correct without confusion
   - sensitive metadata shown only where appropriate
7. Validation UX is improved:
   - readable field errors
   - useful top-level summary where needed
   - invalid submit feels understandable
8. Parent portal / registration list matches same visual system.
9. No workflow regression:
   - verified entry, chooser, continue draft, start new, save draft, submit still work
   - no insecure ownership regression
10. Tests cover critical workflow/state behavior without brittle visual-detail assertions.
11. Public visual implementation remains easy to refine with designer assistance.

### P3 acceptance — OCR integration + secure extracted metadata
**Status:** complete (2026-05-22) — live validation evidence in `docs/p3_tiny_idp_validation.md`

P3 is complete when all of the following are true:

1. Real OCR integration exists for guardian and member documents.
2. App config can switch OCR mode between:
   - real OCR provider
   - stub/dummy OCR provider returning deterministic dummy data
3. OCR covers both document roles:
   - guardian identity document
   - member identity document
4. Extracted person fields are mapped according to P1 field-finalization decisions.
5. Extracted document metadata is stored in serialized form where available:
   - document number
   - issuer
   - issuance date
   - expiry
   - similar fields
6. Sensitive OCR data is secured with same posture as raw identity documents.
7. OCR remains non-blocking:
   - registration can continue if OCR fails
8. Manual correction flow works:
   - user/admin can review and correct OCR-filled values
   - corrected values override OCR guesses
9. Basic admin OCR controls exist:
   - admin can see OCR state
   - admin can review extracted data
   - admin can trigger/retrigger OCR where appropriate
10. Provider boundary is clean and adapter-based.
11. Tests cover:
   - real/stub mode selection
   - success path
   - failure path
   - non-blocking behavior
   - metadata storage
   - manual correction path
   - admin retry/review behavior
   - secure handling expectations where testable

### P3.5 acceptance — Async OCR UX + background-job baseline
**Status:** complete (2026-05-23) — plan archived at `docs/superpowers/plans/2026-05-22-p3.5-async-ocr-ux.md`.

**Post-merge fixes (2026-05-23):**
- `/applications/new/` redirects to a freshly created blank draft workspace (was rendering a synchronous wizard form with no application_id, so async upload had no endpoint to POST to).
- Workspace wizard now lands on step 1 (ID documents) instead of the review step.
- Page-load polling: workspace polls any documents already in `ocr_status=PENDING` on load (previously the JS only bound to file-pick events, so PENDING docs from a sync save were never observed).
- Guardian-doc reuse no longer double-prefixes `private/documents/` on the file path (each reuse used to compound the prefix until `FileSystemStorage` ran out of `max_length`).
- `STATICFILES_DIRS` switched to `(prefix, path)` tuple form so `/static/style-guide/tokens.css` resolves correctly.

P3.5 is complete when all of the following are true:

1. Background-job runner is in place:
   - **django-q2** added via `uv add`, configured against the Django DB broker
   - worker entry point documented in `AGENTS.md` (how to start, how to stop, how it behaves in dev vs prod)
   - at-least-once retry policy defined for OCR jobs
   - failure visibility: failed jobs surface in Django admin or equivalent inspection point
2. Document upload is async on the parent registration page:
   - selecting a file POSTs it immediately, without waiting for form submit
   - upload endpoint returns a document ID and initial status
   - failed uploads (size limit, type rejection, network error) surface clear inline errors and do not block other fields
3. OCR is enqueued automatically after upload completes:
   - synchronous OCR path is removed from the upload request/response cycle
   - encrypted payload + summary persistence remains identical to P3
   - classified exception mapping (`provider_misconfigured`, `auth_failed`, `rate_limited`, `request_timeout`, `provider_unavailable`, `invalid_response`) still applies inside the job
4. Per-document progress states are visible to the parent:
   - states: `uploading`, `uploaded`, `ocr_running`, `ocr_done`, `ocr_failed`
   - frontend polls (or receives via SSE) until terminal state reached
   - polling stops on terminal state; no zombie polling loops
   - `ocr_failed` shows a non-blocking message; the parent can still submit
5. Prefill vs suggestion rule is implemented:
   - on `ocr_done`, fields whose current value is empty or whitespace-only are auto-filled and tagged with the existing OCR source badge
   - fields whose current value is non-empty (including `derived_system_filled` from guardian-reuse) show an inline OCR suggestion chip beside the field
   - accepting a suggestion overwrites the value and updates the source badge to OCR
   - dismissing a suggestion hides the chip; the dismissal is not persisted across sessions (acceptable for first slice)
6. Admin and audit posture preserved:
   - admin OCR review screens still show extracted data and confidence values
   - admin-triggered re-OCR still works (enqueues a new job)
   - private-document access controls unchanged
7. No workflow regression:
   - verified entry, chooser, continue draft, start new, save draft, submit still work
   - parent can submit the application even if OCR is still running (submitted application records the pending OCR state)
   - non-blocking OCR failure path still passes its test
8. Tests cover:
   - async upload endpoint (success + validation failure)
   - job enqueue on upload completion
   - job success path persists encrypted payload + summary as before
   - job failure path sets `ocr_failed` and records `ocr_error_code`
   - prefill rule: empty field is filled, non-empty field gets a suggestion
   - suggestion accept/dismiss interactions
   - submit-while-OCR-pending behavior
   - admin re-OCR enqueue
9. Documentation updated:
   - `AGENTS.md` describes the worker process, the job lifecycle, and how OCR fits in
   - `README.md` includes worker startup in the local-dev quickstart

### P4 acceptance — Parent-flow UX polish + mobile-first workspace
**Status:** complete (2026-05-25).

P4 is complete when all of the following are true:

1. **P3.5 polish leftovers landed**:
   - calm branded spinner during `ocr_running` with "Apstrādājam dokumentu…" copy
   - one-shot "Dokumenta apstrāde pabeigta. Persona atpazīta kā <First Last>." confirmation on `ocr_done`
   - refined OCR suggestion chip styling and source-badge visual consistency
   - visibility-aware polling pauses while the tab is hidden and resumes on focus
   - Latvianized failure messages for upload, OCR, and validation errors
2. **Latvian copy normalized** across all parent-facing templates, partials, and inline JS strings; zero English leakage on `/register/`, `/register/verify/`, `/portal/`, `/applications/new/`, `/applications/<id>/`; admin surfaces unchanged.
3. **Name normalization from OCR**:
   - ALL CAPS → Latvian title-case ("JĀNIS BĒRZIŅŠ" → "Jānis Bērziņš")
   - hyphenated compound surnames ("BĒRZIŅŠ-KALNIŅŠ" → "Bērziņš-Kalniņš") handled
   - particles ("VAN DER BERG" → "van der Berg") handled
   - normalization at the OCR-result-processing layer before the decrypted prefill summary is consumed; encrypted payload at rest unchanged
   - unit tests cover representative Latvian + particle cases
4. **Step-gated wizard with inline validation and auto-save**:
   - "Turpināt" CTA disabled until current step's required fields are all valid
   - validation runs on blur for first-touch fields and on change for fields previously shown invalid
   - inline error messages render beneath each field
   - draft auto-saves with ~500 ms debounce on field change, plus on blur and on step transition
   - "Saglabāts" indicator confirms persistence; transient save failures retry silently and surface only on terminal failure
   - auto-save preserves `fix_requested` status; ownership posture unchanged
5. **Personal data consent on step 1 (ID documents)**:
   - required checkbox at the top of the ID-documents step
   - expandable inline T&C (collapsed by default, "Lasīt vairāk" toggle) with default Latvian draft pending legal review
   - "Turpināt" on step 1 disabled until checkbox ticked AND step-1 fields valid
   - `personal_data_consent_at` (timestamp) and `personal_data_consent_version` (text) persist on `RegistrationApplication`
   - resuming a draft with prior consent of the current version does not re-prompt
   - existing in-flight drafts must re-consent on resume (consent fields default to unset)
6. **Document/photo upload with camera capture**:
   - each upload slot exposes "Augšupielādēt failu" (file picker) and "Uzņemt attēlu" (camera capture)
   - camera capture uses HTML `<input type="file" accept="image/*" capture="environment">`; no custom `getUserMedia` pipeline in this phase
   - camera control hidden gracefully on devices/browsers without `capture` support
   - captured images flow through the existing async upload + OCR enqueue path from P3.5
7. **Mobile-first registration workspace**:
   - `/applications/<id>/` wizard laid out narrow-viewport-first, enhanced for desktop
   - primary CTA sticky on mobile
   - wizard steps use progressive disclosure (one step at a time, prior steps collapsible/back-navigable)
   - all interactive controls (wizard nav, document card actions, consent checkbox, camera/upload buttons) have touch targets ≥44 px
8. **Entry + chooser + portal polished**:
   - `/register/`, `/register/verify/`, `/portal/`, and parent registration list audited at mobile breakpoints
   - empty and error states use the shared cross-cutting primitives
   - visual cohesion with the workspace (same tokens, typography, spacing)
9. **Cross-cutting UX primitives**:
   - shared empty-state partial used across surfaces
   - shared error-state partial used across surfaces
   - consistent spinner, toast, and inline-error patterns
10. **No regression**:
    - verified entry, chooser, continue draft, start new, save draft, submit still work
    - async upload, OCR enqueue, suggestion accept/dismiss still work
    - non-blocking OCR failure path still passes its test
    - ownership/security posture unchanged
11. **Schema migration applied**:
    - two new nullable fields on `RegistrationApplication` (`personal_data_consent_at`, `personal_data_consent_version`)
    - migration committed; existing drafts default to unset (forcing re-consent on resume)
    - no other model changes
12. **Tests cover**:
    - name-normalization helper across Latvian, hyphenated, particle, and edge cases
    - "Turpināt" gating: invalid field → disabled; valid field + missing consent on step 1 → disabled; both valid → enabled
    - auto-save debounce, blur, and step-transition triggers; transient retry path
    - consent persistence and resume behavior
    - async upload from camera-capture input
    - OCR success confirmation message renders with normalized name
    - visibility-aware polling pauses/resumes correctly
    - critical mobile breakpoints render expected layout (DOM-level, not pixel-perfect)
13. **Documentation updated**:
    - `AGENTS.md` notes the T&C version handling and consent fields
    - `README.md` worker startup section unchanged from P3.5
    - default T&C text marked as pending legal review

### P5 acceptance — Approval-to-agreement flow
P5 is complete when all of the following are true:

1. Admin review shows inline document preview:
   - guardian and member ID docs visible inline beside applicant data
   - preview remains admin-only
   - active doc clearly distinguished from replaced doc
2. Admin review supports approval-ready inspection:
   - guardian/player data, OCR data, and doc metadata visible together
3. Training-group assignment flow exists:
   - assignment during approval is optional
   - admin can assign during approval or immediately after
   - assignment state is visible and editable
4. Approval remains idempotent:
   - repeated approval does not create duplicate guardian/member/agreement records
5. Agreement is generated after approval.
6. Agreement platform integration exists at metadata/API level:
   - Django can create/register agreement in external agreement platform
   - Django stores external agreement identifiers and state
   - preferred direction is **DocuSeal self-hosted**
   - adapter boundary remains clean
7. Manual signing flow is tracked:
   - `generated`
   - `sent/shared`
   - `signed`
8. Supported manual signing paths are explicit:
   - LV qualified electronic signature
   - paper signing
9. Agreement platform is source of truth:
   - signed documents live in agreement platform, not Django storage
   - signed state comes back to Django via API sync
10. Agreement access/security is defined appropriately.
11. Parent/admin visibility is clear:
   - admin can see agreement state
   - parent can see appropriate status/next step if needed
   - no misleading in-app e-sign UX
12. Tests cover:
   - inline preview access control
   - training-group assignment path
   - approval idempotency
   - agreement generation
   - external-platform linkage/state tracking
   - signed-state sync behavior

### P6 acceptance — Billing / Invoice Ninja sync
P6 is complete when all of the following are true:

1. Billing starts only after agreement platform final state is **completed**.
2. Billing is created automatically after Django sync confirms `completed` state.
3. Membership billing model exists:
   - annual fee baseline
   - payment mode
   - billing start month
   - sibling-discount state
4. Invoice Ninja integration exists:
   - Django can create/update customer/contact data
   - Django can create/register recurring billing setup
   - Django stores external billing identifiers and sync state
5. Sibling discount logic works:
   - second child discount determined from guardian identity linkage
   - full-price opt-out supported
   - manual exception path remains possible
6. Installment schedule rules work:
   - €300 baseline
   - upfront and installment modes
   - agreed installment calendar
   - billing start month respected
7. Invoice Ninja remains source of truth for invoices and payment state.
8. Sync state and retries exist:
   - agreement sync and billing sync failure states visible
   - retry path exists
   - admin can see sync health
9. Payment-status visibility exists:
   - Django reads invoice/payment state back from Invoice Ninja on scheduled sync
   - sync runs at least nightly
   - cadence is configurable
10. Integration boundaries are clean:
   - agreement-platform adapter separate from billing adapter
   - Invoice Ninja logic behind adapter/service boundary
11. Security/data handling is acceptable:
   - payer/billing data handled carefully
   - payload logging redacted
   - secrets/config externalized
12. Tests cover:
   - completed-agreement prerequisite gating
   - automatic trigger after completed-state sync
   - sibling discount logic
   - installment rules
   - scheduled payment-status sync behavior
   - retry/failure handling
   - payment-status sync

### P7 acceptance — Admin operations / export / audit polish
P7 is complete when all of the following are true:

1. Admin search/filter is useful for registrations, members, agreements, and billing records.
2. CSV export exists for both:
   - members
   - registrations/applications
3. Agreed MVP export fields are available, with sensitive fields included only where explicitly allowed.
4. Audit coverage is completed for critical actions:
   - review actions
   - document preview/download/delete
   - agreement/billing sync actions where needed
5. Document admin UX is clearer:
   - active vs replaced clearly distinguished
   - inappropriate preview/download actions hidden or disabled
6. Sync/admin visibility is polished:
   - OCR, agreement, and billing sync states clearly visible
   - failures visible
   - retry/recovery actions understandable
7. Operational detail views are usable with enough linked context.
8. Permissions remain tight and sensitive actions stay staff-only and audited.
9. Exports and audit are safe:
   - no accidental public exposure
   - no sensitive data leakage through logs/export defaults
10. Tests cover:
   - search/filter basics
   - member export
   - registration/application export
   - audit event creation
   - active/replaced document handling
   - admin visibility for sync/error states

### P8 acceptance — Agreement lifecycle ✅ COMPLETE (2026-06-30)
P8 is complete when all of the following are true:

1. Staff can amend an active agreement while preserving the signed original and lifecycle history.
2. Staff can discontinue an agreement/member relationship with an effective date, reason, audit event, and parent-visible status.
3. Regeneration/replacement rules are explicit for generated, sent, signed, voided, amended, and discontinued agreements.
4. Parent and admin surfaces clearly show the current agreement state and the reason/action needed when applicable.
5. DocuSeal-backed and manual-signing paths both follow the same internal lifecycle rules.
6. Billing side effects are defined and safe:
   - draft records can be adjusted where allowed
   - confirmed/synced invoices are never silently mutated
   - credits/adjustments/stop-future-invoices flows are explicit where needed
7. Audit events cover amendment, discontinuation, replacement, and lifecycle-state changes.
8. Tests cover:
   - amendment history preservation
   - discontinuation flow
   - replacement/regeneration guards
   - billing side-effect guards
   - parent/admin status visibility

### P9 acceptance — Billing plan lifecycle
P9 is complete when all of the following are true:

1. New agreements do not rely on "latest active plan wins" silently.
2. Staff can assign or override the billing plan before draft `BillingRecord` creation.
3. Existing active members can be renewed into a new season/plan in bulk or per member.
4. Draft billing records can be reassigned or regenerated safely.
5. Confirmed billing records and pushed Invoice Ninja invoices are never silently mutated.
6. Any confirmed/synced change path is explicit: renewal, adjustment, credit, or new invoice flow.
7. Parent-facing billing amounts remain explainable after renewal/plan changes.
8. Audit events cover plan assignment, renewal, and post-confirmation adjustments where applicable.
9. Tests cover:
   - new-agreement plan assignment
   - renewal creation
   - draft reassignment
   - confirmed/synced no-silent-mutation guard

### P10 acceptance — Public-site analytics + registration funnel
P10 is complete when all of the following are true:

1. Platform comparison selects an analytics tool against three blocker-level constraints:
   - GDPR/privacy posture: EU/self-host option, cookie/IP handling, retention, DPA/config path
   - funnel/event power: public traffic, registration funnel, and parent portal ops events are practical
   - ops burden: simple enough to operate without a custom analytics stack
2. Public-site traffic stats are visible:
   - visits
   - page views
   - referrers
   - top pages
3. Registration funnel is visible in aggregate:
   - public visit
   - registration start
   - verified access
   - application submitted
4. Parent portal operational usage is visible in aggregate:
   - portal visits
   - key CTA usage
   - empty/error-state frequency
   - basic page health signals where the chosen platform supports them simply
5. Scope boundaries are enforced:
   - no admin tracking
   - no ad/tracking pixels such as Google Analytics or Meta Pixel
   - no per-user behaviour profiling
   - no custom BI warehouse or bespoke dashboard unless the selected platform provides it natively
6. Analytics payloads never include sensitive values:
   - no names
   - no emails
   - no phone numbers
   - no personal IDs
   - no document metadata or filenames
   - no free-text form values
7. GDPR/privacy posture is documented before production enablement:
   - hosting model
   - cookie use or cookie-free mode
   - IP anonymization / minimization
   - retention
   - DPA or self-host responsibility
   - consent/notice implications
8. Tests or config checks cover:
   - event emission boundaries
   - public/registration/parent-portal events only
   - PII guardrails where practical

### P11 acceptance — Family admin action hub
P11 is complete when all of the following are true:

1. Staff can open one Guardian/family and see the full current state across application, agreement, membership, and billing lanes on one page.
2. Staff can complete the normal workflow (approve application → send agreement → mark signed → confirm billing → push invoices) from the hub without navigating to deep admin change pages.
3. The action-needed queue shows all families with pending actions, ordered by urgency.
4. Statuses are rendered as icon + badge + next-action label, not raw model state strings.
5. Agreement void and membership discontinuation are clearly separate actions in separate lanes.
6. Billing is shown as one unified "Norēķini un rēķini" block grouped by child + season, with expandable invoice rows.
7. Admin family/member kit-size controls expose one form-size value, not separate shirt/shorts values.
8. LAN acceptance proves staff can understand a family's status and complete the normal workflow in under ~30 seconds.
9. All hub actions reuse existing service paths — no new business logic.
10. Tests cover queue ordering/filtering, hub page rendering, each hub action triggering the correct service, void-vs-discontinuation separation, billing block grouping, kit-size admin display, and permission checks.

### P12 acceptance — Parent invoice visibility ✅ COMPLETE (2026-07-13)
P12 is complete when all of the following are true:

1. Parent portal lists every invoice linked to the verified guardian's members.
2. Membership invoices show member, season, installment sequence where applicable, due date, amount, sent status, payment status, and last sync time.
3. Custom/non-membership invoice rows have a clear label and do not masquerade as membership dues.
4. Invoice Ninja payment/view links are shown only when a safe external URL or portal URL is available.
5. Authorization prevents one guardian from seeing another guardian's invoices.
6. Empty/error states are parent-friendly and Latvian.
7. Tests cover ownership, status display, empty state, and mixed paid/unpaid invoices.

### P13 acceptance — Invoice Ninja client name mapping
P13 is complete when all of the following are true:

1. MMS has a decided source of truth for parent first-name and family-name values: explicit fields or a documented derivation from the canonical full name.
2. Existing guardians are migrated/backfilled safely, or the derivation path is proven safe without migration.
3. Invoice Ninja client create/update payload sends first-name and family-name values in the fields Invoice Ninja expects.
4. Existing Guardian/ParentAccount contact-data consolidation remains intact; no duplicate email/phone source is reintroduced.
5. Admin and parent surfaces still render the canonical parent display name clearly.
6. Tests cover Latvian names, multi-token names where practical, empty/ambiguous names, and Invoice Ninja payload mapping.

### P14 acceptance — Family discount tiers ✅ COMPLETE (2026-07-15)
P14 is complete when all of the following are true:

1. All four tiers verified: 1st child 0 %, 2nd 50 %, 3rd 75 %, 4th+ 100 %.
2. Signed-time ordering + pk tie-break verified.
3. Guardian and season isolation verified.
4. P9 billing-only renewal ranks the current signed family across target-plan seasons; no current signed agreement means full-price.
5. Opt-out rank preserved (full-price, stores 0 % actual applied discount, but occupies rank).
6. Discontinuation-before-first-due exclusion verified.
7. Snapshot stability verified (old records retain stored tier).
8. Concurrency guard verified (guardian-row `select_for_update`).
9. Zero-record never produces an invoice or provider call.
10. Override/reason/locking/audit verified (reason excluded from metadata).
11. Old plan discount field (`sibling_discount_percent`) removed.
12. Full verification passes: `uv run pytest -q`, `uv run ruff check .`, `uv run mypy .`.

### P15 acceptance — Calendar-year partial billing ✅ DEV COMPLETE (2026-07-21)
P15 is complete when all of the following are true:

1. New agreements only: existing billing records and invoices untouched. ✅
2. Staff derives default first billing month from plan cutoff; may choose later — or earlier inside the season year, since 2026-12 the cutoff month is a default, not a floor. ✅
3. Partial total = annual amount × remaining billable installments ÷ total installment count (skip months excluded). ✅
4. Family discount applied after partial calculation. ✅
5. Staff override splits across remaining scheduled installments. ✅
6. No billable month remaining → staff must select active next-year plan (never silently reuse current-year price). ✅

**Delivery state:** DEV COMPLETE. Deterministic test-only clock pin applied; full suite 1956 passed; `ruff`, `mypy`, `makemigrations --check` green. Not yet LAN-signed-off.

### P16-A acceptance — Signed-agreement upload + secure serving
P16-A is complete when all of the following are true:

1. Staff can upload a signed PDF or `.edoc` file (up to config 20 MiB) attached to an Agreement.
2. Uploaded artifact fields are stored directly on `Agreement` in private storage only; no separate artifact model exists.
3. Proxy views serve artifacts from admin detail, family hub, agreement detail, and verified guardian portal — all authorization-checked.
4. Registration admin is the sole upload path; display/download routes enforce staff permission (`has_view_permission` on agreement admin) or guardian ownership.
5. One current artifact per Agreement; replacement permanently deletes the prior file only after the new upload succeeds and is audited.
6. Redacted `AuditEvent` on upload/replace — no signer data, no file bytes, no validation results in metadata.
7. Immediate publication — no verification, provider, state, or billing mutation.
8. Tests cover authorization checks on proxy views, upload/replace audit events, replacement-delete-after-success sequence.

### P16-B acceptance — eParaksts signature verification
P16-B is complete when all of the following are true:

1. Background SignAPI verification runs on artifact upload (P16-A) and on explicit staff/admin bulk action for existing artifacts.
2. Minimum persisted verification result: signer names, signing time, signature format, pass/fail.
3. Valid/invalid/unavailable status appears on staff and guardian surfaces; valid results include signer details, invalid status is user-safe, and unavailable is neutral `Status nav pieejams` with no raw error.
4. Verification does not mutate agreement state or billing.
5. Stale-validation race safety: version-token comparison discards results from artifacts older than the persisted version.
6. eParaksts test-credential validation passes before implementation; production credentials + security/data-processing terms required before production sign-off.
7. Tests cover stub/provider dispatch, error classification, version-token race safety, and guardian-safe status text.

### P17 acceptance — Configurable member export
**Status:** complete (2026-08-26).

P17 is complete when all of the following are true:

1. Staff can create, edit, and delete shared saved export templates with custom column selections.
2. All staff may include sensitive columns in templates; templates are staff-only and audited.
3. Never export values/bytes in logs or audit metadata.
4. One Member row per export; columns selected via stable allowlisted keys only (member/guardian/current-agreement/training-group).
5. Agreement status filter: selected agreement statuses as OR within each chosen set; selected groups as OR within group set; those two predicates AND when both configured; empty = unfiltered.
6. Current agreement only filter (not all historical agreements).
7. CSV/XLSX per run; XLSX default when available; CSV keeps UTF-8 BOM + semicolon + formula guard.
8. Direct download only; no stored output files.
9. P7 static CSV exports remain unchanged (additive).
10. Out of scope confirmed: no guardian-row templates, no scheduled email exports, no arbitrary formula columns, no arbitrary queries.
11. Tests cover template CRUD, column allowlist enforcement, filter combination (OR within state set; OR within group set; AND between state and group predicates), CSV/XLSX output format, formula guard, and audit event emission.

### P18 acceptance — Unfinished-application lifecycle
P18 is complete when all of the following are true:

1. Automatic workflow for draft and fix_requested only: generic no-PII reminder emails at 7 and 21 inactive days, archive at 60 inactive days.
2. Daily schedule at 09:00 Europe/Riga (django-q2 Schedule, admin-editable).
3. Follow-up anchor resets on parent save and request_fix.
4. At/in excess of 60 days: archive; no reminder sent in the same sweep.
5. Reminder recipient: verified parent-account email when present, else `claimed_email`; blank both means skip reminder (no timestamp), leave eligible for later retry; archive timing unaffected; email goes to `/register/` with standard one-time-code gate.
6. New `archived` status; retain: anchor, reminder timestamps, archive time, prior state, archive actor (null for automated).
7. Auto-archived draft/fix_requested can resume (restores prior state, resets timer); manual staff archive for draft/submitted/fix/rejected; approved cannot be archived; manually archived submitted/rejected show read-only in portal, no resume.
8. Audit reminder, archive, resume — no PII in audit metadata.
9. Out of scope confirmed: no deletion/purge, no staff reminders, no SMS/WhatsApp, no automatic reminders for submitted/rejected, no new auth links, no automatic reopening.
10. Tests cover reminder emission at 7/21 days, archive at 60 days, anchor reset on save/request_fix, reminder recipient fallback, resume, manual archive guards, and audit event emission.

### P19 acceptance — Custom invoices
P19 is complete when all of the following are true:

1. Staff can create a one-off invoice for a guardian/member with description, amount, due date, and optional event/category label.
2. Custom invoices can be pushed to Invoice Ninja without creating or mutating membership-plan billing records.
3. Custom invoices reuse existing sync-health, send, and payment-status visibility where possible.
4. Parent portal shows custom invoices alongside membership invoices with a distinct label.
5. Confirmed/sent custom invoices are not silently mutated; corrections use explicit adjustment/credit/reissue flow.
6. Audit events cover create, update-before-send, push, send, failure, and payment sync where applicable.
7. Tests cover staff creation, push payload, parent visibility, ownership, and no membership-plan pollution.

### P20 acceptance — Coaches and training groups
P20 is complete when all of the following are true:

1. Staff can create and edit coach records in admin.
2. Training groups can have one or more linked coaches.
3. Member and training-group admin views show linked coach names clearly.
4. Search/filter support helps staff find groups by coach where practical.
5. Coach data is not exposed to parents unless explicitly enabled in a later slice.
6. Coach portal, attendance, and messaging are not introduced in this milestone.
7. Tests cover coach CRUD basics, group linkage, and admin display/search behaviour.

### P21 acceptance — Calendar + WhatsApp attendance integration
P21 is complete when all of the following are true:

1. Calendar integration direction is implemented, likely via external platform such as Google Calendar.
2. Platform boundary is clean and loosely coupled to Django monolith.
3. Attendance polling flow exists through WhatsApp.
4. Event/member/guardian mapping works reliably.
5. Operational visibility exists for request/send/response state and failures.
6. Consent / messaging controls are acceptable and configurable.
7. Security / privacy posture is acceptable:
    - data sharing minimized
    - secrets/config externalized
    - audit/log posture reasonable
8. Calendar adapter and messaging adapter remain separate and replaceable.
9. Attendance responses for first slice are limited to:
    - yes
    - no
    - maybe
10. Tests cover critical mapping/failure behavior where testable.

### P22 — Daily submitted-registration digest notification
P22 delivers a daily Bcc email to configured staff summarising every submitted application that has not yet been included in a digest. The email lists child name, guardian name, Riga submission datetime, current status, and admin link per application. It omits contact data, personal IDs, addresses, documents, and review messages. The digest job uses a django-q2 daily Schedule (default 08:00 Europe/Riga, admin-editable after migration), per-row delivery flags on `RegistrationApplication`, and a singleton `RegistrationSubmissionDigestSettings` model for recipient management (superuser-only admin). At-least-once delivery semantics: send failures leave flags untouched so the next day retries.

**Delivery state:** CI exposed and P22 fixed a PostgreSQL nullable-outer-join lock regression. Full CI-equivalent local PostgreSQL verification passed 2026-07-27: `uv run pytest -q` → 1855 passed; `uv run ruff check .`, `uv run mypy .`, and `uv run python manage.py makemigrations --check` clean. GitHub CI rerun and LAN acceptance pending.

### P22 acceptance — Daily submitted-registration digest notification
P22 is complete when all of the following are true:

1. `RegistrationSubmissionDigestSettings` singleton exists after migration (pk=1).
2. A django-q2 Schedule named `registrations-submission-digest` exists, pointing to `apps.registrations.tasks.send_submitted_registration_digest`, schedule type DAILY.
3. Submitting a draft application sets `submitted_at` and clears `submission_digest_sent_at` to `NULL`.
4. Running `send_submitted_registration_digest()` with configured recipients and pending rows sends one Bcc email and stamps `submission_digest_sent_at` on all included rows plus `last_successful_at` on the singleton.
5. The email body contains only child name, guardian name, Riga datetime, status, and admin URL — no emails, phone, PID, address, docs, or review messages.
6. With no recipients configured, the job returns 0 and leaves flags unchanged.
7. With a send failure (SMTP error), the job returns 0 and leaves flags unchanged (retry next day).
8. Resubmitting a fix_requested application clears `submission_digest_sent_at` so it appears in the next digest.
9. Only superusers can access the digest settings in Django admin.
10. The recipient picker shows only active staff Users.
11. Full repository verification passes: `uv run pytest -q` (all tests), `uv run ruff check .`, `uv run mypy .`.
12. Manual LAN acceptance confirms end-to-end: configure recipients, submit application, verify staff inbox receives digest, verify flag stamping, verify re-submit re-arms flag, verify failure handling.

---

---


---

### P23 — Medical permit management
**Status:** DEV complete + LAN acceptance COMPLETE — signed off 2026-09-18. Full automated verification passed (2632 tests; ruff, mypy, makemigrations check clean).

**Why now**
- Youth-club members require a valid medical certificate to participate in training. Previously handled ad-hoc with paper or informal email exchanges.
- No structured tracking of permit validity, expiry status, or parent/staff upload workflow existed.

**Target outcome**
- A `MedicalPermit` model with `OneToOne` linkage to `RegistrationApplication` and nullable `OneToOne` linkage to `Member` (attached during approval).
- Private file storage with opaque non-PII paths (`private/medical-permits/<uuid>.<ext>`).
- Format/size validation (PDF/JPG/JPEG/PNG/HEIC; matching extension + MIME; max 25 MiB).
- Validity rule: year N upload/confirmation → valid through 30 September N+1.
- Status classification: `missing` / `current` / `expiring` (1 Aug – 30 Sep) / `expired` (1 Oct onwards).
- Three sources: `parent_upload`, `staff_upload`, `staff_confirmation`.
- Parent-facing upload, preview, and download endpoints with ownership protection.
- Staff admin actions on the registration change page and family hub (upload, confirm, clear confirmation).
- Member changelist status filters.
- Six `AuditEvent` actions with generic redacted metadata.

**Delivered**
- New `MedicalPermit` model (`apps/documents/models.py`), service layer (`apps/documents/medical_permits.py`), admin filters (`apps/documents/admin_filters.py`), migration `documents/0007`, core audit migration `core/0012`.
- Parent routes: application and member upload, private preview/download, ownership protection; first child permit after approval supported. Existing parent upload endpoints return JSON 201 with safe UI data (`filename`, `status`/`status_label`, `preview_url`/`download_url`). Async upload refinement delivered: normal upload auto-starts on file selection (no manual submit button); browser updates permit card in place without reload or OCR; portal card is a dedicated full-width row after progress bar; No-JS fallback preserved (portal standalone multipart form, workspace `<noscript>` form after wizard close, never nested).
- Registration admin change page medical permit module (upload/confirm/clear); family hub medical permit actions per child row.
- Registration and member changelist status filters (`Trūkst` / `Beidzas` / `Beidzies`).
- Six `AuditEvent.Action` choices: `MEDICAL_PERMIT_UPLOADED`, `MEDICAL_PERMIT_REPLACED`, `MEDICAL_PERMIT_CONFIRMED`, `MEDICAL_PERMIT_CONFIRMATION_CLEARED`, `MEDICAL_PERMIT_PREVIEWED`, `MEDICAL_PERMIT_DOWNLOADED`.
- Safety ordering enforced on every write: validate → write storage → persist metadata → best-effort delete old file.
- No OCR/medical extraction, no automatic expiry enforcement, no reminder emails, no permit history, no public URLs.
- Verification: `uv run pytest -q` → **2571 passed**; `uv run ruff check .` → clean; `uv run mypy .` → clean; `uv run python manage.py makemigrations --check` → no changes.
- Spec: `docs/superpowers/specs/2026-09-14-p23-medical-permit-mvp-design.md`. Plan: `docs/superpowers/plans/2026-09-14-p23-medical-permit-mvp.md`.

### P23 acceptance — Medical permit management
P23 is complete when all of the following are true:

1. `MedicalPermit` model exists with `OneToOne(application)`, nullable `OneToOne(member)`, `FileField` (private storage), `source`, `valid_until`, `confirmed_by`, `confirmed_at`.
2. Opaque storage path: `private/medical-permits/<uuid4.hex>.<ext>`; extension validated; no PII in stored name.
3. Format validation: PDF/JPG/JPEG/PNG/HEIC with matching extension + MIME type; max 25 MiB.
4. Validity rule: upload/confirmation in year N → `valid_until = 30 September N+1`.
5. Status helpers return `missing`/`current`/`expiring`/`expired` correctly per the date rules.
6. Parent upload endpoint creates permit row if missing, replaces stored file if present; ownership enforced.
7. Parent preview/download proxy enforces ownership; anonymous gets redirect to admin login; non-owner gets 404.
8. Staff registration admin change page shows status label, upload form, confirm button, clear confirmation button.
9. Staff family hub shows status per child; upload/confirm/clear actions work per child.
10. Member changelist has a `MedicalPermitStatusFilter` with `Trūkst`/`Beidzas`/`Beidzies` options.
11. Six `AuditEvent.Action` values present and emitted correctly on upload/replace/confirm/clear/preview/download.
12. Audit metadata is redacted: never includes filename, personal data, medical data, or file bytes.
13. Safety ordering verified: DB failure before storage write leaves old file/row intact; storage delete failure after DB write leaves orphan file but never contradicts persisted state.
14. `attach_application_medical_permit` is called in `approve_application` and is idempotent.
15. Full repository verification passes: `uv run pytest -q`, `uv run ruff check .`, `uv run mypy .`, `uv run python manage.py makemigrations --check`.
16. **Manual LAN acceptance COMPLETE — signed off 2026-09-18.** Portal/workspace auto-upload works after hard reload; card transitions to active state with filename and private preview/download links; no normal manual-upload submit path; portal card renders as full-width row; automated gate 2632 passed, ruff/mypy/makemigrations clean.

---

## 6. Milestone map

### M1 — Security and foundation completion
Delivered:
- background-job baseline (django-q2, delivered in P3.5)
- OCR metadata security posture (delivered in P3)
- audit event baseline (P7 Slice A, delivered 2026-06-13)

### M2 — Parent intake completion
Delivered:
- verified registration intake (P1: guardian email entry + OTP verification, chooser/dashboard)
- dual-document registration flow with OCR-backed prefill (P3)
- parent-flow UX polish: step-gated wizard, auto-save, consent gate, camera capture, mobile-first workspace, Latvian copy normalization (P4 Slices A–E)

### M3 — Approval-to-membership and agreement completion
Delivered:
- admin review consolidation into Django admin (P7 Slice C-i, 2026-06-14)
- membership creation with canonical Guardian reuse (P6 Slice A, 2026-06-10)
- agreement lifecycle: generation, amendment, discontinuation, replacement (P8, 2026-06-30)
- DocuSeal-backed e-signature (P5 Slice D, 2026-06-06)
Planned / blocked extension:
- P16-A signed-artifact upload + serve is LAN acceptance complete (signed off 2026-09-04).
- P16-B eParaksts verification is Blocked pending test credentials.

### M4 — Billing completion
- W2 native billing (local, test-only): D1–D3 partial progress merged through `3300849`; no production issuance or real delivery, accounting decisions open.
- Membership-plan lifecycle fixes (delivered 2026-09-05): default-plan atomic handover (`MembershipPlan.save` clears the prior default in one transaction; `clean()` still refuses inactive defaults), Invoice Ninja product IDs hidden from plan admin forms, individual signed-application next-season records (one DRAFT BillingRecord under the same signed agreement, distinct season + staff-chosen first billing month), staff-confirmed current-season recreate (explicit `external_invoice_confirmed_absent`; no Invoice Ninja lookup; redacted `billing_record_recreated` audit), and BillingRecord admin deletion disabled. Bulk renewal, Invoice Ninja lookup, invoice cancellation/credit, and signed-history mutation remain out of scope.
- P15 LAN signoff (calendar-year partial billing, dev complete, LAN pending)
- P19 custom one-off invoices (planned)

### M5 — Admin operations completion
- P17 configurable member export (delivered 2026-08-26)
- P18 unfinished-application lifecycle (planned)
- P20 coaches linked to training groups (planned)
- P22 daily submitted-registration digest (local Postgres green, CI rerun + LAN pending)

### M6 — Production readiness

Delivered:
- two-channel deployment pipeline (2026-05-26, CI migrated to GitHub Actions 2026-07-03): containerized stack (`Dockerfile`, `compose.yaml` — `web` + `qcluster` + `postgres` 18, non-root UID 10001, whitenoise static, `/healthz` probe, configurable host port). Branch strategy: `dev` → floating `:dev` (dev server auto-pulls); `main` → floating `:main` plus immutable `:<major>.<minor>` from the `VERSION` file (prod server auto-pulls `:main`, can pin to a `:<X.Y>` for rollback). GitHub Actions CI orchestrates lint → test → branch-specific build/push to GHCR; deployment remains manual. All host-side services run as the unprivileged `fkmms` user (UID 10001 matches in-container `app`).
- deployment runbook: `docs/deployment.md`.
- public-site analytics and registration funnel visibility (P10) — code/docs delivered; production enablement still needs provider setup + dashboard smoke.

Remaining focus:
- prod environment / second host (same image, `:prod` floating tag, separate `.env`)
- recovery/backup notes (today: ad-hoc `pg_dump`; need scheduled job + off-host shipping)
- integration configuration docs (Invoice Ninja, SMTP provider choice)
- final security checklist (CSP, rate-limit, fail2ban, audit-log review)

### Future / post-MVP
- custom one-off invoices (P19)
- coaches linked to training groups (P20)
- calendar integration (P21)
- WhatsApp attendance polling (P21)

---

## 7. Explicit non-priorities right now
- coach portal
- adult members
- attendance tracking inside this monolith
- event / competition / travel planning
- direct national FA integration
- multilingual architecture
- SPA or API-first rewrite
