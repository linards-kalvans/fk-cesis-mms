# Club MMS documentation

**Planning review · 27 December 2026.** The application supports FK Cēsis membership and staff-run native billing. The next design task is organisation configuration and provisioning for a second club. [Start with the product overview](product.md).

## Use the application

| I want to… | Start here |
| --- | --- |
| Register a child, correct a form or see invoices | [Parent portal](guides/parent-portal.md) · [Address entry](guides/address-autocomplete.md) · [Agreement preview](guides/registration-agreement-preview.md) |
| Review an application, group or medical permit | [Staff operations](guides/staff-operations.md) · [Admin Hub and family centre](admin-hub.md) |
| Import existing members | [CSV workflow](local-billing.md#existing-members-with-signed-external-agreements) · [Acceptance record](superpowers/plans/2026-12-23-existing-member-import.md#owner-acceptance) |
| Prepare and sign an agreement | [Local PDFs](local-agreement-pdfs.md) · [Older agreements](legacy-agreement-archive.md) |
| Preserve agreements and retire DocuSeal | [Production migration runbook](docuseal-production-retirement.md) |
| Issue, deliver or correct invoices | [Local billing](local-billing.md) · [Correction details](reference/w2-native-corrections-design.md) · [TEST parent balances](reference/w2-parent-overview.md) |
| Reconcile receipts and review exceptions | [Staff workflow](w2-dec-6-operations.md#staff-workflow) · [Matching and payer consent](w2-reconciliation-intelligence.md) |

## Understand and change MMS

| Question | Authoritative reference |
| --- | --- |
| What does the application do and which rules govern it? | [Product](product.md) · [Business rules](business-rules.md) |
| How do records, services and workers fit together? | [Architecture](architecture.md) · [Runtime contract](runtime-contract.md) |
| Why was a choice made? | [Decision register](decisions.md) · [Detailed W2 decisions](w2-native-billing-delivery-plan.md) |
| What is next? | [Second-club handoff](superpowers/plans/2026-12-27-second-club-handoff.md) · [Roadmap](roadmap.md) · [Transition scope](superpowers/plans/2026-12-23-documentation-and-platform-scope.md) · [Programme proposal](superpowers/specs/2026-12-10-club-mms-productisation-programme-v0.2.md) |
| What did M0 find? | [Review evidence](acceptance/m0-architecture-review.md) · [Architecture proposal](superpowers/specs/2026-12-27-second-club-architecture.md) · [Organisation inventory](organisation-configuration.md) · [Two-club scenarios](acceptance/second-club.md) |
| What shipped or passed acceptance? | [Changelog](changelog.md) · [Acceptance matrix](acceptance/README.md) · [Historical evidence](archive/README.md) |
| How do I develop and verify a change? | [Setup](../README.md) · [Project instructions](../AGENTS.md) · [Testing](testing.md) · [Local container smoke test](local-docker-smoke.md) |

## Operate and release

- [Operator guide](operations.md) covers environments, safety, recovery and integrations. See [deployment ownership](deployment.md), [audit log](audit-log.md) and [analytics consent](analytics.md).
- [W2 readiness](w2-readiness.md) tracks remaining financial approvals. [Accountant questions](w2-accounting-alignment.md) and [recovery](w2-recovery.md) have separate owners. A delivered workflow or published image alone establishes neither deployment nor live authority.
- Use the [archive index](archive/README.md) to interpret dated reports. The [runtime image review](archive/evidence/runtime-image-security-2026-11-03.md), [OCR validation](p3_tiny_idp_validation.md) and [legacy credit validation](archive/evidence/p8_invoice_ninja_credit_validation.md) are historical evidence.

## Maintain the documentation

Update the page that owns the fact. Link to it from other guides. Put proposed behaviour and unresolved decisions in the roadmap or an active plan. Record a decision with rationale, owner, date and source. Preserve signed-off evidence with its tested scope and revision. Summarise delivery in the changelog and archive superseded plans after reviewing unresolved items. When moving a page, check links, script inputs and documentation contract tests.
