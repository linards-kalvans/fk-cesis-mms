# Operator guide

## Choose the installation and workflow

Identify the instance, immutable image, web and worker configuration, database and private storage before any change. An image published by CI gives no evidence that a specific host runs it. The [deployment owner](deployment.md) manages hosts, secrets and rollout under the [runtime contract](runtime-contract.md).

| Situation | Procedure |
| --- | --- |
| Staff-run local billing | Start with [local billing](local-billing.md). Verify approved configuration, roles, invoice series and cutover before issuance. Delivery has its own switch and permissions. Review unsent backlog before scheduling. |
| Controlled rehearsal | Use [TEST-DEV integration](w2-dev-integration.md), [fixture setup](reference/w2-dev-synthetic.md) and [role separation](reference/w2-dev-roles.md) on dedicated synthetic infrastructure. Check historical migration lists against the current graph. Keep this data separate from local billing. |
| Launch assessment | Review [accountant questions](w2-accounting-alignment.md), [readiness](w2-readiness.md) and [legacy provider controls](w2-legacy-fence.md). Record the approvals for the actual target and scope. |
| Worker or document failure | Check the worker shares the web process's release, queue, storage and required keys. Check the job outcome before retrying. Follow [agreement recovery](local-agreement-pdfs.md) or [manual registration fallback](guides/parent-portal.md). |
| Financial incident | Follow [recovery](w2-recovery.md). Stop affected operations, preserve evidence and distinguish uncertain external delivery from a verified refusal. Reconcile issued numbers, balances and delivery history before reopening. [Rehearsal evidence](archive/evidence/w2-d9-rehearsal.md) is environment-specific. |

## Security and privacy

- Keep personal, identity, medical and banking data in the authorised systems. Use invented data for development and acceptance. Keep exports, screenshots, logs and support tickets free of raw identities, addresses, tokens and financial originals.
- Restrict document access to the owning guardian or appropriately authorised staff. Keep private storage out of public media. Protect OCR encryption keys and stored results. Consult the [audit guide](audit-log.md) when investigating access. Review actual evidence for each action.
- Keep analytics opt-in and verify both browser and server configuration against the [privacy contract](analytics.md). Review access and retention for [statement originals](w2-dec-6-operations.md#retention-and-recovery) separately from application audit retention.
- Preserve the database, private files and recovery keys together under restricted custody. Test restoration in isolation, including document access and financial reconciliation. Confirm schema compatibility before rolling back an image.

## Provider boundaries

The default agreement backend for new records is local. For legacy reads follow the [archive](legacy-agreement-archive.md) and [offline guide](docuseal-offline-mode.md). [Shadow PDFs](reference/agreement-pdf-shadow.md) are comparison artifacts. [Invoice Ninja catch-up](billing-past-due-catch-up.md) applies only to the legacy path. No instruction here enables a live provider or retires stored records.
