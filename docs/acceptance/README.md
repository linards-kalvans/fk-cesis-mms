# Acceptance and evidence

Record the build, environment, synthetic fixture, expected result, observed result and remaining gaps. Separate automated checks, browser observations, owner acceptance, deployment and live authorisation. An unverified revision stays unverified.

| Scope | Repeatable check | Evidence or gap |
| --- | --- | --- |
| Registration and approval | Follow the [parent](../guides/parent-portal.md) and [staff](../guides/staff-operations.md) workflows at desktop and phone widths. Test another guardian, expired codes and failed OCR. | [Registration tests](../../tests/registrations) and [earlier Hub results](../archive/acceptance/2026-10-23-admin-hub-review-actions.md) |
| Agreement | [Local preparation and signing](../local-agreement-pdfs.md), including a failed preparation, signed upload and denied private download | [Agreement tests](../../tests/agreements) and [archive verification](../legacy-agreement-archive.md) |
| Staff-run local billing | [Browser script](local-billing-browser.md) on a dedicated local-billing fixture with synthetic receipts | [Readiness and evidence](../w2-readiness.md) and [delivery plan](../w2-native-billing-delivery-plan.md) |
| Existing members | [Import, delivery, matching and replacement](member-import-browser.md). See the [PostgreSQL runner](../../scripts/accept_member_import.sh) and [offline kit generator](../../scripts/member_import_kit.py). | [Owner acceptance](../superpowers/plans/2026-12-23-existing-member-import.md#owner-acceptance) |
| TEST-DEV only | [Separate synthetic walkthrough](../w2-dev-browser-acceptance-prompt.md) and [statement helper](w2-statements.html) | Verify profile, approved recipients and build before any writes. |
| Platform | [Programme scenarios A01–A10](../superpowers/specs/2026-12-10-club-mms-productisation-programme-v0.2.md#5-acceptance-environments-and-scenarios) | [Two-club fixtures and checks](second-club.md) are proposed. No second-club deployment or isolation claim. |

## Platform coverage to establish

- **A01, A02 and A05** — run two distinct organisation profiles on one immutable image. Verify two children, club-specific agreements and later settings edits against the saved originals.
- **A03, A04, A07 and A10** — reuse the import and billing scripts, then exercise different fee policies, reconciliation, failure recovery and migration of the FK Cēsis fixture. Compare amounts and unchanged PDFs across retries.
- **A06 and A08** — deny foreign accounts, database roles, document paths and host routes. Reprovision, upgrade and restore the second instance on a test host. Compare the first club before and after.
- **A09** — rehearse export, decommissioning and retention on isolated test data with explicit authority for destructive steps. Verify portability and continued service for the other club.

The [M0 review evidence](m0-architecture-review.md) records the reviewed deployment, synthetic probes and unresolved operational checks. Keep that evidence separate from future A01–A10 results.

Use the [testing guide](../testing.md) for automated suites. Record approvals in the relevant evidence document and link from the [changelog](../changelog.md). Historical [acceptance reports](../archive/acceptance/) describe the versions they tested.
