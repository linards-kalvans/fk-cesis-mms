# Admin Hub and family centre

## Entry point

Use **Admin Hub** at `/hub/` for the club-wide queue, application review, agreements, imports and financial operations. The **family centre** in Django admin groups records for one guardian. Select **Vecāki → Ģimenes centrs** or open `/admin/members/guardian/family-hub/` to see families needing attention. Use **Nākamā darbība** to locate the next task. The [staff guide](guides/staff-operations.md) describes the normal sequence.

| Task | Starting point | Check before continuing |
| --- | --- | --- |
| Review an application | `/hub/pieteikumi/` | Search by child or guardian name using the stored Latvian spelling. Check the right child and the current submission. Use the private preview or the authorised download if the browser cannot display a file. |
| Resolve corrections | Application history | A staff resolution returns the application to review. It does not show that the guardian resubmitted or that mail was delivered. Reject only a submitted application. |
| Confirm an imported child | Shared approval screen from the Hub or family centre | Explicitly confirm the existing record. Resolve ownership conflicts before approval. Do not create a second member to bypass a conflict. |
| Maintain membership | Family centre and member record | Check the active training group, permit status and child. An approved application, active membership and signed agreement have distinct states. |
| Prepare an agreement | Agreement page | Verify the selected backend, signing path, plan and first month. Use [local PDF instructions](local-agreement-pdfs.md) for a local record. For older records preserve the existing backend and consult [offline access](docuseal-offline-mode.md). |
| Manage billing | Family billing record, then `/hub/rekini/` and `/hub/registrs/` | Check the configured profile. A confirmed schedule is separate from an issued PDF. Follow [local operations](local-billing.md) for issuance, delivery and reconciliation. |

## Void agreement vs discontinue membership

**Anulēt līguma dokumentu** voids the agreement document. Membership and invoices remain in place. Keep the document history and use the permitted regeneration action if a replacement is necessary.

**Pārtraukt dalību un norēķinus** records the end of participation. Review the effective date, reason and explicit invoice selection. Leaving all invoices unselected changes no invoices. Resolve native adjustments through the [correction procedure](local-billing.md#invoice-corrections). Inspect payment evidence before deciding whether an adjustment is appropriate. Never infer a refund from discontinuation.

## Permissions and history

Access depends on the staff role, permission for the operation and current record state. Use the [audit log](audit-log.md) and the original agreement, delivery or allocation record to investigate outcomes. A queued job alone does not establish completion. The [old family guide](archive/family-hub-p11.md) describes historical provider actions and should only be used to interpret earlier records.
