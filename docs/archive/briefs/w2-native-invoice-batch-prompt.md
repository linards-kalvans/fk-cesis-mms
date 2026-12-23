# Development prompt: W2 native TEST batch issuance in Admin Hub

Implement the next W2 D2 increment on top of current local `dev`. The owner signed off the single-invoice TEST workflow and two UI fixes on 2026-12-14. The accepted code and verdict are in `730f05c`. See the [W2 plan](../../w2-native-billing-delivery-plan.md) and [accountant decisions](../../w2-accounting-alignment.md). Invoice Ninja was never used in production. W2 requires no provider data migration.

## Deliverable

Give authorized staff a batch action in the Admin Hub. For the first version, let staff pick **one covered month** and explicitly select the eligible billing records to include. Preview the selected records, child names, amounts, due dates and totals before confirmation. Identify records that are already issued or cannot be issued and explain why. Use the existing single-invoice eligibility, covered-month, and amount rules and immutable PDF issuance service. Keep the individual Hub flow available.

Confirmation must revalidate the preview and issue at most one TEST invoice per eligible record and covered month, with the existing permission, CSRF, audit, numbering and PDF protections. Show a result for each row so staff can recognize issued, already issued, and skipped or failed rows and safely retry. Use the existing issue and delivery gates and keep configuration in Django settings and environment variables. Batch confirmation does not send anything. Existing single-invoice synthetic delivery remains a separate staff action.

## Acceptance to design before implementation

- Start in the Hub with real headless Chromium and disposable PostgreSQL 18. Exercise the batch preview, confirmation and result view. Use a fixed Riga clock and synthetic records.
- Preview a January 2027 batch for two explicitly selected eligible records of €100 and €50. Preview writes nothing. Confirm once and verify two immutable TEST PDFs totalling €150. An unselected eligible record, a draft or inactive case, and installments in later months remain unissued.
- Replay confirmation, run a concurrent attempt on one of the same obligations through the individual path, and verify one document and number per obligation. Existing PDFs and numbers are reused on replay. Cover a stale selected row and an issuance failure, with clear per-row results and safe recovery on retry.
- Deny confirmation without the existing issue permission or valid CSRF, and when the valid TEST series is disabled. Preview and confirmation perform no delivery, provider calls, or change to payment status. Preserve existing individual issuance, synthetic delivery and owner-only portal access.
- Keep the implementation focused: no new scheduler, batch sending, legal numbering, real mail, payment reconciliation, Invoice Ninja removal or provider migration. Production access, activation and deployment are outside this task.

Follow `AGENTS.md`: use one harness worktree from committed local `dev`, freeze `ACCEPTANCE.md` and the executable browser and service tests before implementation, preserve unrelated local work, and obtain independent review and a passing `VERDICT.md` before local integration. Report exact test evidence and the commit. This is a TEST-only increment of FIN-01, with live billing policy and release decisions still open.
