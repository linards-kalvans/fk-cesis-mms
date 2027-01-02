# Delivery history

Selected milestones from the May MVP to the current Club MMS baseline. Each entry describes its recorded delivery or acceptance scope. The historical milestone record contains earlier plans, detailed test evidence and superseded priorities. [Historical milestones](archive/milestones-2026-12-23.md) · [Current roadmap](roadmap.md)

## December 2026
- **29 December · [Season renewal and unsigned billing](guides/season-renewal-acceptance.md#results-on-29-december-2026).** The owner reported acceptance tests passed for `8f705cb`. QA exercised financial writes on disposable DEV only. Shared DEV checks were read-only.

- **29 December · [January application tasks accepted](acceptance/january-invoicing.md#owner-sign-off-on-29-december-2026).** The owner signed off DEV build `7edb8fb` based on the agreement walkthrough and independent automated evidence. Manual issuance was unavailable before the 2027 opening year.

- **28 December · [January application candidate](w2-readiness.md#january-application-candidate).** Child ID on new local invoice PDFs, versioned current-month agreement terms, leading payment references and opt-in yearly numbering. Production approval remains open.

- **28 December · M0 architecture approved.** The owner approved D01, D03 and D07 with [separate DEV and PROD hosts and exclusive FK Cēsis production hosting](decisions.md#d03-environments-and-host-ownership). [Approval scope](decisions.md#m0-architecture-approval) · [Pending placement and recovery checks](acceptance/second-club.md#a08-lifecycle-drill)

- **23 December · Individual discounts (local development).** The Hub supports monthly percentage discounts for selected members. Apply billing migration `0041_local_discount` and core migration `0025_local_discount` and refresh static assets with the application update. The percentage-only update passed 26 PostgreSQL 18 tests including Chromium at 390 and 1440 px. An earlier 159-test rerun covered all six failures from the original full run (5,150 passed). Independent recheck found no remaining blocker. Owner acceptance, deployment and live approval remain separate. [Staff workflow](local-billing.md#individual-discounts) · [Regression tests](../tests/billing/test_local_discounts.py) · [Browser coverage](../tests/acceptance/test_local_discounts_browser.py)
- **23 December · Existing-member onboarding.** Staff can import members with existing external agreements, bill them and later confirm registration matches without restarting the financial schedule. The owner reported acceptance passed. The report did not identify a deployed revision or individual results. The feature landed in `afe9fef` and GitHub CI and image publication passed after follow-up fixes at `d7f5764`. [Owner acceptance](superpowers/plans/2026-12-23-existing-member-import.md#owner-acceptance) · [Staff workflow](local-billing.md#existing-members-with-signed-external-agreements) · [GitHub CI evidence](https://github.com/linards-kalvans/fk-cesis-mms/actions/runs/51322497885)
- **23 December · Local delivery accepted.** The owner approved the delivery workflow in acceptance testing. Individual and batch email are implemented, plus optional scheduled delivery of previously issued invoices. Live sending and D10 remain separately gated. Local corrections were implemented, with their own operational review. [Delivery acceptance](w2-readiness.md#invoice-delivery-acceptance) · [Local corrections](local-billing.md#invoice-corrections)
- **18–22 December · Staff-run native billing baseline.** The owner accepted scoped TEST walks for the reconciliation worklist, batch issuance, payer review, parent balances, direct confirmation and financial integrity. Local operations include bank import, private exports, linked corrections and manual staff controls. Recovery and cycle rehearsals produced isolated engineering evidence. The later DEV local billing result was conditional. Formal readiness and launch use the W2 evidence and approval record. [Native billing decision and evidence record](w2-native-billing-delivery-plan.md) · [Readiness and scoped acceptance](w2-readiness.md) · [Recovery](w2-recovery.md)
- **8 December · Analytics consent.** Parent-shell opt-in controls were added. Provider setup and dashboard smoke testing remain separate before production enablement. [Analytics guide](analytics.md)

## November 2026

- **Local agreement PDFs and preservation.** WeasyPrint agreement work added generated PDFs, paper and approved signed-artifact paths, plus a separate legacy archive and DocuSeal offline controls. Local generation is the current default for new agreements. Evidence for earlier archive and offline rehearsals describes their individual scope. [Local PDFs](local-agreement-pdfs.md) · [Legacy agreement archive](legacy-agreement-archive.md) · [DocuSeal offline mode](docuseal-offline-mode.md)

## August–October 2026

- **Membership and staff operations.** Configurable member exports and Hub review improvements extended registration triage and family work. Secure signed-agreement upload and the medical-permit workflow passed their scoped LAN acceptance. [Staff guide](admin-hub.md) · [Historical milestones](archive/milestones-2026-12-23.md)

## June–July 2026

- **Agreements, fee rules and family operations.** Approval-to-agreement, agreement lifecycle, plan selection and first billing month, sibling discounts and calendar-year partial billing established the membership and billing defaults. The original Invoice Ninja path and its parent invoice visibility preceded the native billing programme. [Historical milestones](archive/milestones-2026-12-23.md) · [Local billing](local-billing.md)

## May 2026

- **MVP foundation.** The initial FK Cēsis scope established Latvian parent registration, verified guardian access, staff review, membership and training groups. May increments delivered form and mobile UX, private document handling and background OCR with correction. [May product specification](archive/specs/2026-05-08-fk-cesis-mms-product-spec.md) · [Historical milestones](archive/milestones-2026-12-23.md)
