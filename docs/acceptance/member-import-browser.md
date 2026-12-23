# Existing member import · Browser acceptance

Test the feature introduced in dev commit `afe9fef`. Record the installed revision beside **Versija** in the Hub. A Git push alone does not confirm deployment.

## Before starting

Use a disposable DEV instance with local billing, empty synthetic data, local agreements, and a private SMTP capture inbox with external forwarding disabled. Confirm that login codes, invoices and notifications all stay inside the capture service, including worker mail. Disable scheduled delivery for this exercise. Stop before writes if isolation is uncertain, real families are visible or production providers are enabled. Never use a real payment, signature, personal code, identity document or bank file.

Use separate browser profiles for authorized staff, restricted staff without import permission, guardian A and guardian B. The authorized operator needs `members.import_external_members` plus the usual billing, delivery, reconciliation and registration permissions for the steps performed. Record any missing permission as blocked. Do not grant access during the walkthrough.

Use 1440 × 900 and 390 × 844. Repeat the import on a fresh isolated fixture for the second width, or check the preview on both and confirm only once. Never reset a shared ledger. Keep all downloads private.

## Synthetic data

From the checkout run `uv run --no-sync python scripts/member_import_kit.py /tmp/member-import.zip` and extract the ZIP privately. The generator is offline and refuses to overwrite an existing archive. Keep one kit for all retries. It contains two fictional guardians, two siblings A1 and A2 and one unrelated child B3. The same child codes recur across kits to test replay. Start each independent run on a clean fixture.

For hand-built variations use the downloaded UTF-8 header, semicolon or comma separators and text cells for identifiers. Use an impossible date prefix such as 991399 and five distinct test digits per child. Try both hyphenated and unhyphenated forms. Invent names with Latvian characters. Reuse an identical guardian name and mailbox for siblings. Keep optional phones blank or use a fictional non-dialable label within 20 characters. Use only a synthetic active group or leave the group blank. The kit uses reserved example.org addresses for a closed mail capture service. Never route them to public SMTP. The .invalid suffix exercises a different delivery restriction in local mode.

Use an active EUR plan for 2026/2027 with €480 annual fee, 10 installments, September start and excluded months 7 and 12. Select September 2026 as the first billing month. Use a fixture clock in September 2026 or later. Expect three charges per child through November. The first monthly amounts are €48, €24 and €48, totaling €120. Scheduled amounts total €360. Initial issued balance and historical debt are zero.

## Run in order

1. **Access and template.** Restricted staff must see no import action and be denied both `/hub/dalibnieki/imports/` and its `veidne/` download. Authorized staff open **Dalībnieku imports**, download the template and compare the six columns to file 03. Record opening member, schedule, invoice and mail counts.
2. **Validation.** Preview files 01 and 02 separately. Expect malformed email and duplicate normalized child code respectively. Neither creates any member or schedule. Check for masked codes and no raw identifiers in error messages.
3. **Preview integrity.** Preview 03. Verify groups, recipients, sibling positions, 50% for A2 and the €120 total. Confirm with 04 instead. Expect refusal and unchanged counts. Repeat with one attestation omitted. Optionally retry after 15 minutes or from another staff session. Each requires a fresh valid preview.
4. **Commit once.** Preview 03 again. Confirm the three attestations and reselect 03 unchanged. Reload. Expect three active members, two guardians, external agreement status and three confirmed schedules. No issued PDF, email or historic debt. Replaying 03 must create nothing. File 05 should flag a conflicting guardian. Preview 06 for the same family and expect a third sibling at 75% off (€12). Do not confirm 06.
5. **Issue before registration.** Issue A2 and B3 for September through ordinary local billing. Verify exactly two numbers and €72 outstanding. Repeat preview and ensure neither charge can be duplicated. Download both PDFs and verify amounts, month and recipient. No child personal code appears. Save A2's original privately.
6. **Delivery and isolation.** Before either guardian logs in, deliver A2 and B3 through **Rēķinu piegāde** to the isolated capture service. Verify exactly one correct PDF per mailbox, an email verification link and no duplicate on retry. Try a direct parent PDF URL while signed out. Expect no bytes. Verify each guardian by OTP in the corresponding separate session. Verify own invoice visibility without submitting a registration. Try the other family's direct URL and expect denial in both directions. Compare downloaded bytes to the originals.
7. **Payment and profile.** In the isolated ledger record a synthetic €5 manual receipt with a unique test reference and allocate it once to A2. Expect €19 remaining on A2 and €67 across issued invoices. On the phone select **Papildināt dalībnieka informāciju** for A2, reload and resume the same draft. Use fictional form data and clearly marked synthetic documents only. Submit through the normal workflow.
8. **Approval and signature.** Staff must explicitly confirm the child match. Verify that approval creates a new MMS agreement for A2 while keeping three members. Preview October for A2 while signature is pending and expect €24. Complete the local signing workflow with a synthetic test PDF. Verify the external agreement is replaced only upon signature. Recheck the €19 balance, payment allocation, €24 October installment, sibling position and unchanged original PDF. No duplicate schedule, invoice or catch-up charge.
9. **Public registration.** In a separate fixture try ordinary registration with A1's normalized code under B. No private match information should appear to B and staff approval must block the conflict. Under A, submit the same child through ordinary registration and verify explicit staff confirmation reuses A1. Check direct approval paths through both the Hub and Django admin.

## Evidence and repeatable checks

Record revision, viewport, case number, PASS / FAIL / BLOCKED, expected and actual counts, amounts and any failed step. Use family labels only. Exclude codes, mailboxes, tokens, private URLs, screenshots containing identifiers and PDFs. Stop on a privacy leak, unexpected delivery or financial discrepancy. Preserve the failing state privately. Passing this walkthrough does not authorize deployment or live billing.

From a trusted checkout with the locked uv environment, Docker, OpenSSL, Playwright and Chromium installed, run `scripts/accept_member_import.sh`. It starts a fresh PostgreSQL 18 container on loopback, uses synthetic fixtures and mocked mail, requires both browser widths and rejects skipped tests. It removes its temporary storage and database on exit. This automated run is independent of the deployed walkthrough.
