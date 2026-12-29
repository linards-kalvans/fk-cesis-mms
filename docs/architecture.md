# MMS architecture

MMS is a Django monolith. It serves the Latvian parent portal, the staff Hub at `/hub/` and Django admin from one application. PostgreSQL holds application state. Django Q2 runs background work from the same application's ORM broker. SQLite is the local fallback and PostgreSQL covers locking and concurrent financial writes. [Routes](../fk_cesis_mms/urls.py) · [Settings](../fk_cesis_mms/settings.py) · [Testing](testing.md)

## Application boundaries

| Area | Responsibility |
| --- | --- |
| Identity | `apps/accounts` verifies an email and establishes a parent session. `apps/members` associates one canonical guardian with the parent account and groups that guardian’s children. Django authentication and permissions control staff access. [Accounts](../apps/accounts/models.py) · [Members](../apps/members/models.py) |
| Registration and documents | `apps/registrations` manages application drafts, submission, review and recorded approval. `apps/documents` owns identity files, OCR extractions and medical permits. The worker processes OCR, and parents can correct the extracted fields or complete them manually. [Registration services](../apps/registrations/services.py) · [Document models](../apps/documents/models.py) · [Private storage](../apps/documents/storage.py) |
| Members and agreements | Staff assign training groups and manage the member and agreement lifecycle. Local PDFs are the default for new agreements. Each existing agreement retains its selected backend. Existing-member import records a staff attestation of an external agreement and preserves the member’s billing history through later registration and signature. [Agreement services](../apps/agreements/services.py) · [Local agreement guide](local-agreement-pdfs.md) · [Member import](local-billing.md#existing-members-with-signed-external-agreements) |
| Receivables | `apps/billing` uses membership plans, per-member billing records and installments for its staff-run native workflow. Issuance saves a numbered, hashed original PDF. Corrections, email attempts, posted receipts and allocations are separate evidence. Local mode closes the legacy Invoice Ninja path. [Billing models](../apps/billing/models.py) · [Local billing](local-billing.md) |
| Presentation and audit | Hub and Django admin views enforce permissions and validate input. They use domain services for state changes and `apps/core` for audit evidence. Templates present derived state. [Staff Hub](admin-hub.md) · [Audit guide](audit-log.md) |

## Record flow

```mermaid
flowchart LR
    A[Parent account] --> G[Guardian]
    G --> R[Registration application]
    G --> M[Member]
    R -->|Staff approves| M
    G -->|Staff confirms CSV import| M
    R --> D[Private documents]
    M --> T[Training group]
    M --> E[Agreement]
    M --> X[External membership attestation]
    M --> B[Billing record and installments]
    B --> I[Issued invoice PDF]
    I --> N[Delivery evidence and corrections]
    I --> L[Payment allocation]
    P[Receipt] --> L
```

For example, the Hub batch issuance confirmation requires the staff issuance capability. It checks the signed preview selection and revalidates eligible rows before calling the shared issuance service. That service locks the relevant records, saves the number and original PDF and records audit evidence. Parent retrieval checks ownership and document integrity. [Hub routes](../apps/admin_hub/urls.py) · [Batch service](../apps/billing/native_batch.py) · [Issuance service](../apps/billing/native_issuance.py) · [Readiness evidence](w2-readiness.md)

## Runtime and operations

Web and worker use the same release and share the application database and required file storage. Identity and agreement artifacts use private storage, separate from media. Native invoice originals and related ledger evidence are stored in the database. A recovery exercise must account for the database including queued work, media, private files and the deployment configuration and keys needed to read restored evidence. The application repository builds the image. The infrastructure repository owns deployed configuration and rollout. [Runtime contract](runtime-contract.md) · [Deployment ownership](deployment.md) · [Recovery](w2-recovery.md)

## Platform direction

Keep permanent generic DEV and optional club DEV on hosts separate from PROD. FK Cēsis owns its production VPS and reserves it exclusively for FK Cēsis. Prefer service-owner infrastructure for paying clubs. [Environment and host ownership rules](decisions.md#d03-environments-and-host-ownership)

On eligible commercial hosts the [approved hosting policy](decisions.md#d03-hybrid-hosting) uses a shared VPS by default, with a dedicated VPS available for larger clubs or specific requirements. Clubs sharing a VPS each have [their own PostgreSQL container and data volume](decisions.md#d03-database-isolation). The approved W1/W4 design uses one release for multiple independent deployments. Each deployment gets a web and worker instance, database and database role, private files, host routing, credentials and separately restorable backups. FK Cēsis supplies the compatibility baseline. First prove a fictional second club on the same release. Demonstrate repeatable provisioning and denied cross-club access. Upgrade and restore the second club while preserving the first club’s state. [Configuration inventory](organisation-configuration.md) · [Platform scope](superpowers/plans/2026-12-23-documentation-and-platform-scope.md)

The [approved repository structure](decisions.md#m0-repository-structure) keeps the application in `fk-cesis-mms` and infrastructure in `fk-cesis`. The shared `vps-monitoring` service covers monitoring and backup. The [M0 architecture](superpowers/specs/2026-12-27-second-club-architecture.md) covers configuration ownership, deployment isolation and recovery options. Review the [evidence and limitations](acceptance/m0-architecture-review.md) before using current FK-specific tooling for another club. [Next steps and approvals](superpowers/plans/2026-12-27-second-club-handoff.md)
