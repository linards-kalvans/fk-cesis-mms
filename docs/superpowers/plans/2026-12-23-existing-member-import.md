# Existing member import and onboarding

Approved scope on 23 December 2026. Development on dev. Live mail, deployment, historical debt, external provider calls and automatic issuance are excluded.

## Delivery steps and acceptance

1. Staff with explicit import permission in local billing upload UTF-8 CSV with member_name, member_personal_id, guardian_name, guardian_email and optional guardian_phone and training_group. Support commas and semicolons. Select an active plan, start month and optional fallback group. Preview masked identities, conflicts, family position and projected charges. Staff confirm existing signed agreements, recipients and sibling order. No fabricated signing dates or documents.
2. On confirmation recheck permission, source, terms, identity and conflicts atomically. Reuse matching canonical guardians. No overwrite of conflicting identities, duplicate children, partial batches, historic balances, mail or issuance. Record staff, time, external agreement origin and billing record. Existing eligible siblings precede new siblings in file order.
3. Issue and send through ordinary local actions immediately. Only the exact confirmed imported address qualifies for the unverified delivery exception. Preserve TEST restrictions and ordinary portal authentication. Verify email to access own invoices without registration.
4. Offer profile completion in the portal and detect public registration matches by normalized child ID at staff approval. Require confirmation and block ambiguous or different guardians. Reuse the member and create a new MMS agreement. Continue external billing until signature. On signature preserve the schedule, discounts, invoice and payment history and mark the external agreement replaced.
5. Check migrations, PostgreSQL races, permissions, synthetic delivery, portal isolation, independent review, desktop and phone acceptance. Record evidence and gaps below.

## Progress

- Steps 1–2 implemented in the [Hub](../../../apps/admin_hub/member_import_views.py) and [import service](../../../apps/members/external_import.py). Staff reselect the same file within 15 minutes. A signed digest binds the file, operator and reviewed data. The importer keeps no original file. Each admission stores the staff attestation separately from authentication evidence.
- Step 3 implemented through [local delivery](../../../apps/billing/native_delivery.py). Confirmed recipients can receive a PDF before verification. Imported billing is excluded from legacy push and payment sync. No settings or staff grants have been enabled.
- Step 4 implemented through [guardian onboarding](../../../apps/registrations/imported_members.py) and [billing continuity](../../../apps/billing/external_members.py). Public and portal applications share approval checks. The external agreement is effective while the new agreement awaits signature. Later annual renewal uses the same staff action and requires confirmation of its draft. Frozen imported schedules cannot be repriced via draft overrides.
- Step 5 independent review identified and rechecked Family Hub confirmation, matching an existing public draft, visible sibling order, changes of email and guardian, frozen installments across plan edits, prior-season eligibility, renewal overrides and provider isolation. No automatic transfer to another guardian is provided.

## Verification

- Applied members 0013, registrations 0015 and billing 0039 on disposable PostgreSQL 18. Rehearsed the upgrade with pre-existing synthetic guardian, member, approved application and billing record. The original amount and links were unchanged and no old record acquired an import attestation.
- Tested simultaneous duplicate confirmations, import competing with staff approval, and renewal racing a signature using independent PostgreSQL connections. Tested an allocated payment on a discounted invoice through registration and signature. The original PDF, balance and discount were preserved.
- Chromium exercised CSV template download, preview, confirmation and reload, plus guardian OTP, access to the actual invoice bytes and profile completion startup at 1440 and 390 pixels. Synthetic data only. See [local billing operations](../../local-billing.md#existing-members-with-signed-external-agreements).
- Owner walkthrough, live mail, deployment, actual imports and permission changes remain outside this development check.

## Final development result on 23 December 2026

Independent review and recheck found no remaining blockers. The final uncommitted candidate on dev passed `uv run --no-sync pytest -q -n 4 --dist load` on isolated PostgreSQL 18 with 5,120 passed in 340.19 seconds. The run reported 2,213 warnings including missing collected static directories in the test environment. Both browser widths ran. The earlier overlapping development runs encountered pending migration and intermediate implementation failures, plus an unrelated legacy archive fixture producing unequal PDF lengths. All six affected cases passed together on rerun and the clean full run passed.

Django system checks, migration drift check, Ruff, mypy and `git diff --check` passed. No live operations, LAN acceptance, commit or deployment were performed.

## Owner acceptance

**23 December 2026 — Passed.** The owner reported that acceptance tests passed for existing-member import and onboarding. The tested deployment revision and individual case results were not specified.

The feature landed in `afe9fef`. After the browser test placement and static collection fixes, [GitHub CI passed on `d7f5764`](https://github.com/linards-kalvans/fk-cesis-mms/actions/runs/51322497885), including image publication. This is separate from the owner’s acceptance and does not establish deployment or authorize live imports, invoicing or email.
