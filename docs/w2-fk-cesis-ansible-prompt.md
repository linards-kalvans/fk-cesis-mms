# Prepare FK Cēsis Ansible for MMS native billing

Work in `linards-kalvans/fk-cesis`, which owns the deployed runtime. Read its instructions, inspect the branch and existing work, and preserve unrelated changes. Prepare and test an idempotent Ansible change for DEV and production. Keep this task local. Do not deploy, push, modify live inventories on hosts, rotate secrets, retire services, send mail or run financial operations.

## Objective

Move MMS web and qcluster together from the Invoice Ninja configuration to W2 native billing. The owner wants staff to issue invoices in MMS. Preserve the application's intentional activation defaults. Make the intended state explicit in Ansible so an operator can distinguish staging, staff issuance, manual email and scheduled email.

Check the candidate MMS revision against `fk_cesis_mms/settings.py`, `apps/billing/native_issuance.py`, `docs/runtime-contract.md`, `docs/local-billing.md`, `docs/w2-legacy-fence.md` and `docs/w2-recovery.md` in sibling project `linards-kalvans/fk-cesis-mms`. Use the actual release revision for verification.

## Agree and track numbering first

1. Follow the [28 December numbering decision](w2-readiness.md#release-evidence-rechecked-on-27-december-2026) for the 1 January 2027 cutover. The production series is `FKC-2027` and the expected first number is `FKC-2027-0001`. Check for conflicts with external numbering and any previous MMS activity without printing private records. The application fallback `FKC` is not the selected series.
2. Record the approved series, expected opening number, cutover and decision reference in version-controlled environment inventory or its adjacent runbook. Set `NATIVE_INVOICE_SERIES=FKC-2027` and `NATIVE_INVOICE_ANNUAL_ROLLOVER=true` on both production services with the reviewed rollover build. Leave the opening series fixed in later years. Use the same Europe/Riga timezone. Use a distinct DEV series and separate database. Validate 1–32 uppercase ASCII letters, digits or internal hyphens, with alphanumeric ends. Reject `TEST` and `TEST-*` for local billing.
3. PostgreSQL owns the live sequence. MMS allocates under lock per series, starting at 1 with at least four digits. Ansible must never seed, increment, reset or overwrite that counter. If an opening number other than 0001 is required for a fresh series, stop activation and flag the need for a separately reviewed MMS change. Do not substitute Invoice Ninja's prefix.
4. Add a read-only preflight against existing native documents and sequence state when schema is available. Report missing schema as pending until migrations finish. Detect series drift, a missing or lagging sequence with issued rows and unexpected opening state. Check the opening number only before first use. Never reset annually or silently switch series. Changing it hides prior portal invoices and can block issuance and register access. Test a normal rerun after issuance.

## Runtime changes

- Start in `ansible/roles/football_club_stack/templates/env.j2` and `docker-compose.yml.j2`. Trace defaults, group vars, Vault assertions, deployment listener, health checks, checkpoint and rollback tasks. Map inventory through the rendered environment to **both** containers. Adding host variables alone is insufficient.
- For native mode set `LOCAL_BILLING_ENABLED=true`, `W2_NATIVE_ONLY=true`, `INVOICE_PROVIDER_MODE=stub`, `BILLING_AUTOSEND_ENABLED=false`. Clear Invoice Ninja URL and key and remove their mandatory Vault requirement in this mode. Omit `W2_TEST_CONFIG_FILE` entirely, TEST mail paths and DEV SMTP opt-in. Preserve unrelated integrations, parent login email, OCR, signing, routing and shared services.
- For a staged rollout explicitly set `W2_OPERATIONS_READY=false`, `W2_ISSUANCE_ENABLED=false`, `W2_DELIVERY_ENABLED=false` and `LOCAL_INVOICE_AUTO_ENABLED=false`. Member imports and planning remain available. Expose `W2_FINANCIAL_PAUSED` and `W2_RECOVERY_REQUIRED` independently. Never clear a recovery hold during deployment.
- Document the approved staff issuance profile with operations and issuance true. Manual delivery additionally requires delivery enabled. Scheduled delivery requires a separately approved staff ID in `LOCAL_INVOICE_AUTO_USER_ID`, the auto switch, asynchronous qcluster and one registration via `python manage.py schedule_local_invoice_delivery`. This job sends previously issued invoices only. Do not register it on every deploy.
- Verify HTTPS `SITE_URL`, debug off, Zoho SMTP backend, relay, Vault credentials, exactly one of TLS/SSL, and the sender address on both processes. Check `INVOICE_FROM_EMAIL` or the default sender. Preserve the approved imported-member email policy. Include a way for an authorised operator to pipe a private Zoho Delivery Logs CSV to `python manage.py reconcile_zoho_delivery` via stdin when included in the release. Never copy logs into Git or Ansible output.
- Keep the existing Django secret stable across processes and redeployments. Coordinate database, private files and matching key recovery with `vps-monitoring`. Confirm backup coverage without duplicating that project's jobs. Keep secrets out of rendered diffs, logs and reports.
- Inventory old workers, queued tasks and schedules including `billing-payment-sync` and `billing-send-due-invoices`. Document coordinated drain, legacy egress blocking, migration once with writers stopped, matching pinned web and worker images, static collection, health checks and restart. Identify remaining consumers before proposing legacy service removal. Preserve historical volumes and backups.

## Evidence to return

Run the repository's syntax, lint, isolated template and Compose validation with synthetic secrets. Check both rendered services for each profile, rejected mixed settings, invalid numbering, repeated runs, and unchanged unrelated services. Include a DEV rehearsal plan and emergency stop procedure. A rollback must preserve issued numbers, receipts, pending mail and holds. Never replay a queue or switch financial providers as a rollback.

Return changed files, a redacted profile matrix, numbering decision and outstanding questions, test commands and results, migration order and rollback limitations. Separate local checks from DEV verification and production authorisation.
