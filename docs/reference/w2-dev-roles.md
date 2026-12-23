# W2 TEST-DEV staff and fixtures

Use separate named synthetic accounts on the dedicated native-only TEST-DEV instance with synthetic data. Create staff accounts using the existing authenticated Django admin user workflow. Give each a synthetic address such as `issuer@mms.invalid`, set active and staff, and leave superuser unchecked. Staff status provides access to the ordinary Hub workflow as well as eligibility for these billing grants. Review each account's existing grants and groups. Use separate accounts to demonstrate denied and authorized paths.

Preview the exact direct permissions before applying them. The command accepts an exact username and one or more codenames from the table. Confirm the selected account belongs to the synthetic rehearsal and repeat the same command with `--apply`.

```bash
uv run python manage.py provision_w2_dev_staff w2-test-issuer issue_native_invoice
uv run python manage.py provision_w2_dev_staff w2-test-issuer issue_native_invoice --apply
```

Re-running the apply command adds only missing grants. The command keeps group membership, existing grants, account status and passwords unchanged. Use Django admin to review or remove a direct grant. Migration 0027 creates the empty **TEST Bank Importers** group with the two statement import grants. The command assigns those grants directly and leaves group membership unchanged.

Every codename in the table has the `billing.` namespace in Django. Pass the codename without the namespace to the command. Staff checks require both active and staff status. Feature switches, source scope, object ownership, protected evidence and operating controls still apply.

| Surface | Required grants and checks |
| --- | --- |
| Rēķini and Testa rēķinu partija | `issue_native_invoice` opens the native invoice list and authorizes issuance. Single and batch issuance also require a valid TEST series. |
| Corrections and synthetic evidence | `correct_native_invoice` is separate from issuance. While corrections are enabled this grant permits reading any TEST-series invoice original, including one without verified zero evidence. |
| Testa rēķinu piegāde | `deliver_native_invoice` opens individual and batch send. Use the batch overview for delivery-only staff. The full invoice panel under a member's application also requires the issuance permission. `recover_native_invoice_delivery` is separate and opens scoped individual recovery for eligible attempts. Closing an ambiguous attempt needs recovery. Retrying a proven rejection requires both recovery and delivery. |
| Saskaņošana | `view_nativepaymentreceipt` is read-only. Each of `record_native_payment_receipt`, `allocate_native_payment_receipt` and `reverse_native_payment_allocation` also grants read access and authorizes its own action. |
| Reģistrs | `view_native_financial_register` opens the register. `export_native_financial_register` independently authorizes the CSV endpoint. Both grants are needed to see the export link on the register page. |
| Izraksts | Import, retained originals and quarantine decisions require both `import_native_statement` and `retain_native_statement`. The two grants open the import surface together. Receipt-linking and manual receipt decisions also require `record_native_payment_receipt`. |
| Statement read and bank details | `view_native_statement_import` opens the read surface, including its scoped quarantine history. `view_native_statement_bank_details` permits account detail disclosure on the statement surface. Both permissions independently open the statement page. |
| Parent portal | Use verified guardian ownership. Delivery, reconciliation and parent balances must be enabled for balance access. Use a second verified family to test direct URLs for the first family's documents. |

Use the [synthetic family and ledger recipe](w2-dev-synthetic.md) for setup, source-bound evidence and expected register movements.
