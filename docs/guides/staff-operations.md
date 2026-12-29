# Staff operations guide

Open the Admin Hub at `/hub/` for application review and local financial operations. Django admin at `/admin/` provides member, guardian and configuration records, including **Vecāki → Ģimenes centrs** for per-family actions. Available options depend on permissions, configuration and record state. Use the existing staff approval process when access is missing. [Family centre reference](../admin-hub.md#entry-point)

## Review a registration

1. Open **Pieteikumi** and select a submitted application. Check the guardian, child and documents. Use the review checklist and permissioned document previews. Compare OCR output against the source before relying on it. Keep raw documents and identifiers out of messages, logs and screenshots.
2. Use **Pieprasīt labojumu** for corrections or **Noraidīt** for rejection. Give a clear reason. Once the application is ready, use **Apstiprināt pieteikumu** and select an available training group as appropriate.
3. For an applicant who matches an imported child, review the candidate and explicitly confirm the link at approval. Resolve an ambiguous identity or conflicting guardian before continuing. Check that the existing member and billing history remain attached. [Existing-member workflow](../local-billing.md#existing-members-with-signed-external-agreements)
4. Use **Treniņu grupa** on the family or member record for later assignments. Review and confirm medical permits separately. Record a club-held permit only through the supported confirmation action. [Audit evidence](../audit-log.md)

## Prepare and sign the agreement

1. Check the current agreement, document backend, signing path, plan and first billing month. For a local row, request preparation from the agreement view and wait for the worker. Use the displayed retry action if preparation fails. A missing or unreadable ready file requires operator investigation and verified recovery.
2. Download the prepared agreement and arrange the club's electronic or paper handover. Upload the returned signed artifact through the signed-document workflow, review it and confirm signing. Check the resulting draft billing record or the preserved billing schedule for an imported member. [Local agreement procedure](../local-agreement-pdfs.md#staff-workflow)
3. Check plan, month, amounts and discounts before confirming billing or a new season's draft. Record membership discontinuation through the family workflow and review billing corrections separately. [Local corrections](../local-billing.md#invoice-corrections)
   Use **Hub → Atlaides** to preview and confirm [individual percentage discounts and revisions](../local-billing.md#individual-discounts) for one or more members before issuance. For **Vienā maksājumā**, select the first billable month and check the whole season amount in the [issuance preview](../local-billing.md#annual-payments).

## Renew a season

See the [season renewal acceptance script](season-renewal-acceptance.md) for a synthetic walkthrough.

1. Open **Hub → Sezonas atjaunošana**. Choose the active plan and first billable month. Leave groups empty for everyone or select the groups to renew.
2. Check each amount, sibling discount, payment mode, skipped member and unsigned agreement. Confirm once. The Hub creates confirmed records. The older Django admin renewal action still creates drafts.
3. For an eligible pending agreement, an authorised staff member can enter a short reason under **Norēķini bez parakstīta līguma** and approve that record separately. Omit personal and financial identifiers. Continue following up the signature.
4. Review individual discounts before opening **Izrakstīt rēķinus**. Check the batch selection and totals independently. [Renewal rules and permissions](../local-billing.md#season-renewal)

## Import existing members and bill

| Task | Where to work | Before confirming |
| --- | --- | --- |
| Bring existing members into MMS | **Dalībnieku imports** | Confirm signed external agreements, child and guardian identity, exact invoice recipients, sibling order, plan and first month. Use the original previewed CSV when confirming. |
| Issue or deliver invoices | **Rēķini** and **Rēķinu piegāde** | Review month, number, recipient and original PDF. Check delivery history before any retry. Treat an uncertain send as a review item. |
| Import and reconcile payments | **Izraksts** and **Saskaņošana** | Review statement format, duplicate warnings, suggestions and exceptions. Confirm each allocation deliberately. Check unallocated amounts and disputes. |
| Check totals and export | **Reģistrs** | Select the intended dates and verify invoice, adjustment, receipt and allocation evidence. Keep exported files private. |

Local operation requires the local profile and grants for the particular action. Apply production and live-mail approvals through the operating procedure. TEST fixtures should use synthetic families and a private delivery sink. Pause and escalate unexpected financial or delivery evidence. [Local billing procedure](../local-billing.md), [reconciliation worklist](../w2-dec-6-operations.md), [production readiness](../w2-readiness.md)
