# Local native billing

On an existing configured MMS installation set one environment variable and restart the web and worker processes with matching settings.

```dotenv
LOCAL_BILLING_ENABLED=true
```

The default is off. This setting selects native monthly invoices, the guardian portal, reconciliation, the register and private CSV export. Staff retain their existing permissions. By itself it grants no permissions and sends no email. The switch does not issue invoices automatically. Legacy Invoice Ninja credentials, live provider mode, Invoice Ninja autosend, TEST configuration files, TEST mail directories and DEV SMTP opt-in conflict with local billing. Use a separate database for DEV. The older TEST profile remains available with local billing off.

## Before the first real invoice

- Verify the existing club details and Swedbank account against current club records. The same account is used for payment instructions and FiDAViSta 1.01 imports. No external bank connection is made.
- Confirm the invoice format, tax treatment, numbering and cutover with the accountant. Local PDFs omit the provisional TEST VAT text and the child's personal code. A new series starts at 0001. The default is FKC. Set NATIVE_INVOICE_SERIES before first use if a different unused series is required. Keep it stable. Changing it hides previous invoices from the portal and blocks a complete register.
- Keep a private, stable DJANGO_SECRET_KEY. Back it up separately from the database. It protects encrypted originals and derives separate transaction and payer identifiers. Before any key rotation, pause financial writes and plan a verified data migration. A replacement key alone breaks decryption and import continuity. Restore the original key with its database in an isolated environment, verify a retained original byte for byte and replay a known file without a second receipt before resuming. Follow the [recovery procedure](w2-recovery.md).
- Verify restricted staff roles, overlapping exports and [original retention operations](w2-dec-6-operations.md) before live use. The existing six-month expiry still applies. Review [invoice corrections](#invoice-corrections) and agree on any separate accounting documents, refund procedures and guardian communication before live use.

## Operation

Issue a confirmed monthly charge individually or in a batch. Verify the PDF and number before proceeding with further charges. The authorized guardian can see an issued invoice immediately, without a delivery attempt. Existing TEST evidence never satisfies a local confirmation. A record with foreign invoice evidence or a TEST cancellation requires review. Do not delete evidence to unblock issuance.

Preview and confirm a Swedbank FiDAViSta file. Review any suspected duplicates before confirmation. Use short non-sensitive references for manual entries. A matching bank amount and date require staff to confirm that the manual payment is distinct. Suggestions never allocate money on their own. Verify the receipt, allocation and remaining balance in the register and portal. A link between local and foreign evidence holds operations and balance reporting for investigation, including historical links with reversals.

Explicit W2_OPERATIONS_READY=false or W2_ISSUANCE_ENABLED=false overrides the corresponding default. Remove obsolete false overrides from copied TEST settings when enabling. For an emergency stop use W2_FINANCIAL_PAUSED=true and restart all processes. Recovery holds still apply. Switching profiles is not a rollback and does not undo issued invoices, receipts or allocations.

## Invoice corrections

Apply migration `billing.0038_local_invoice_corrections` with `uv run python manage.py migrate` before updating web and worker processes. Local billing uses the configured local series and the separate `billing.correct_local_invoice` staff permission. The migration grants no access. The TEST correction permission cannot authorize local corrections. The financial pause and recovery hold still apply.

Open **Maksājumi** in the family's Hub record and check the season. Renewals for the same member may appear in a separate section. For a manually entered member without a registration application, open **Ģimenes centrs** and find the member's billing record. The family route also requires the existing guardian change permission.

Check the original, allocations, bank receipts, unallocated transfers and any payments outside MMS. If payment status is uncertain, resolve it first. To correct an issued invoice, confirm that no payment was received. Enter a reason without personal or bank details, review the preview and confirm once. A changed balance, allocation history, exact receipt reference or delivery status can require a new preview.

- **Korekcija → Kredīts** reduces an unpaid balance by a positive amount up to the outstanding total. For example, credit €20 on €80 to leave €60 due.
- **Korekcija → Anulēšana** cancels the full positive balance. Any previous correction or delivery attempt prevents voiding.
- **Pārtraukšanas korekcija** follows recorded membership discontinuation. Once the effective date is reached, select only months after the termination month. Check the preview for full credits on previously uncorrected unpaid invoices and cancellation of selected unissued installments. The agreement and member must agree on the discontinuation. Unselected months stay unchanged. A blocked item stops the entire selection.

Active allocations, including future-dated reservations, block credit and void. Pending delivery blocks both actions. A credit or void prevents a new email of the original. Check the resulting balance in the register and parent portal. The original PDF and number stay unchanged. These actions record linked adjustments. They do not generate a separate numbered credit-note PDF, issue a replacement invoice, send a notice or refund money.

## Invoice email

Local invoice email is off by default. Activation requires separate approval. Apply billing migration 0037 and review staff access first. The TEST sender and recovery permissions do not authorize local email or recovery. No grants are assigned by the migration.

1. For manual delivery, set `W2_DELIVERY_ENABLED=true` with local billing on. Use `DJANGO_DEBUG=false`, an HTTPS `SITE_URL` origin, `EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend`, the authorized SMTP relay and exactly one of TLS or SSL. Set `INVOICE_FROM_EMAIL` or verify the fallback `DEFAULT_FROM_EMAIL`. Leave TEST configuration, mail directory and `W2_DEV_SMTP_VERIFIED_FROM` unset. Restart web and worker processes with matching settings.
2. Authorized active staff with `billing.email_local_invoice` can preview and confirm a single invoice or a batch in **Rēķinu piegāde**. The original PDF and authenticated portal link go to the active guardian's verified current address. Verification has no DEV date cutoff. Check recipient, series, PDF and any previous delivery outside MMS before enabling the schedule.
3. For automatic delivery, set `LOCAL_INVOICE_AUTO_ENABLED=true` and `LOCAL_INVOICE_AUTO_USER_ID` to the numeric ID of an authorized staff account with that local email grant. Keep production workers asynchronous. With `TIME_ZONE=Europe/Riga`, run `uv run python manage.py schedule_local_invoice_delivery` once and keep `qcluster` running. The command schedules the next 09:00 Riga run without sending. The scheduler may catch up after downtime.
4. **The first run includes the entire unsent backlog** in the configured local series, including zero-value and paid invoices. There is no issue-date cutoff. No invoices are issued by this job. Credited invoices, voided invoices and all prior attempts are excluded. Rows without verified recipients or intact PDFs stay unsent and are checked again on later runs. Review them in **Bez piegādes mēģinājuma**. SMTP acceptance does not prove inbox arrival.
5. Check **Jāpārbauda** for ambiguous or failed attempts. Staff with `billing.recover_local_invoice_delivery` can review and close eligible attempts without resending. No automatic retry follows an existing reservation. To pause automation, disable `LOCAL_INVOICE_AUTO_ENABLED` and restart workers. To stop manual delivery too, disable `W2_DELIVERY_ENABLED` and restart all processes. A registered schedule remains in the database. Review queued work before re-enabling or restoring a backup.

## Browser acceptance

Use the [local billing browser handoff](acceptance/local-billing-browser.md) on an isolated DEV database with the matching private synthetic XML kit.
