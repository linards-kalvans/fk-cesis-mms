# Local native billing

On an existing configured MMS installation set one environment variable and restart the web and worker processes with matching settings.

```dotenv
LOCAL_BILLING_ENABLED=true
```

The default is off. This setting selects native monthly invoices, the guardian portal, reconciliation, the register and private CSV export. Staff retain their existing permissions. It grants no permissions and sends no email. The switch does not issue invoices automatically. Legacy Invoice Ninja credentials, live provider mode, autosend, TEST configuration files, TEST mail directories and DEV SMTP opt-in conflict with local billing. Use a separate database for DEV. The older TEST profile remains available with local billing off.

## Before the first real invoice

- Verify the existing club details and Swedbank account against current club records. The same account is used for payment instructions and FiDAViSta 1.01 imports. No external bank connection is made.
- Confirm the invoice format, tax treatment, numbering and cutover with the accountant. Local PDFs omit the provisional TEST VAT text and the child's personal code. A new series starts at 0001. The default is FKC. Set NATIVE_INVOICE_SERIES before first use if a different unused series is required. Keep it stable. Changing it hides previous invoices from the portal and blocks a complete register.
- Keep a private, stable DJANGO_SECRET_KEY. Back it up separately from the database. It protects encrypted originals and derives separate transaction and payer identifiers. Before any key rotation, pause financial writes and plan a verified data migration. A replacement key alone breaks decryption and import continuity. Restore the original key with its database in an isolated environment, verify a retained original byte for byte and replay a known file without a second receipt before resuming. Follow the [recovery procedure](w2-recovery.md).
- Verify restricted staff roles, overlapping exports and [original retention operations](w2-dec-6-operations.md) before live use. The existing six-month expiry still applies. Synthetic credit, void and cancellation evidence is unavailable in local mode. Real invoice corrections require a separately agreed procedure.

## Operation

Issue a confirmed monthly charge individually or in a batch. Verify the PDF and number before proceeding with further charges. The authorized guardian can see an issued invoice immediately, without a delivery attempt. Existing TEST evidence never satisfies a local confirmation. A record with foreign invoice evidence or a TEST cancellation requires review. Do not delete evidence to unblock issuance.

Preview and confirm a Swedbank FiDAViSta file. Review any suspected duplicates before confirmation. Use short non-sensitive references for manual entries. A matching bank amount and date require staff to confirm that the manual payment is distinct. Suggestions never allocate money on their own. Verify the receipt, allocation and remaining balance in the register and portal. A link between local and foreign evidence holds operations and balance reporting for investigation, including historical links with reversals.

Explicit W2_OPERATIONS_READY=false or W2_ISSUANCE_ENABLED=false overrides the corresponding default. Remove obsolete false overrides from copied TEST settings when enabling. For an emergency stop use W2_FINANCIAL_PAUSED=true and restart all processes. Recovery holds still apply. Switching profiles is not a rollback and does not undo issued invoices, receipts or allocations.

## Browser acceptance

Use the [local billing browser handoff](acceptance/local-billing-browser.md) on an isolated DEV database with the matching private synthetic XML kit.
