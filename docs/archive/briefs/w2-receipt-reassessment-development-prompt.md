# Verify and close gaps in automatic receipt reassessment

Execute this task on the current FK Cēsis MMS working tree. Start with a brief gap analysis and plan, then proceed through regression tests, implementation where needed, independent review, acceptance and documentation. Ask only about material business decisions, genuine blockers or actions requiring additional authorization.

## Outcome

When an authorized staff member opens or reloads **Saskaņošana** after an eligible TEST invoice is issued, an earlier unresolved payment should receive an up-to-date suggestion without another bank import, a manual refresh, a process restart or waiting for the cache to expire. Reassessment is advisory. Only an explicit authorized staff action may allocate money or remember a payer.

## Start from the actual candidate

- Read [AGENTS.md](../../../AGENTS.md), applicable directory instructions and the project MMS skills. Inspect `git status --short --branch`, untracked files, relevant staged and unstaged diffs, recent commits and existing worktrees before editing. Work on `dev`. At handoff HEAD was `c0ad6ac`, with substantial uncommitted and untracked work. Confirm the current baseline. Preserve all existing changes, fixtures, private files and other worktrees.
- Preserve the native-only provider controls, recovery hold and migration 0034, shared invoice balances, Hub invoice work and [parent overview](../../reference/w2-parent-overview.md) approved on LAN TEST on 20 December 2026. A clean checkout of HEAD alone may omit these changes.
- Read the [W2 plan and owner decisions](../../w2-native-billing-delivery-plan.md), [DEC-6 operations](../../w2-dec-6-operations.md), [reconciliation intelligence guide](../../w2-reconciliation-intelligence.md), [recovery procedure](../../w2-recovery.md) and [readiness matrix](../../w2-readiness.md). Treat the [earlier development prompt](w2-reconciliation-intelligence-development-prompt.md) as historical context.
- The plan's proposed next steps lag the implementation. Reassessment and excess detection were accepted on 18 December and the broader intelligence workflow on 19 December. Existing features include explicit refresh, payer consent, discrepancy review and a process-local receipt ID index with version checks and a five-minute fallback. Verify actual behavior before proposing changes. Do not build a parallel matcher, scheduler or worklist.

## First scenario to reproduce

1. On disposable PostgreSQL 18, configure synthetic TEST issuance, reconciliation and authorized statement evidence. Import a synthetic receipt for EUR 125 with the exact reference of a future EUR 100 invoice. At this point no matching document exists. Keep the receipt unallocated and the evidence readable. Use generated test data independent of LAN IDs and state.
2. Open `/hub/rekini/samaksa/` as an authorized staff user to warm the worklist. Record the initial classification, suggestion, review membership and ledger amounts.
3. Issue the referenced invoice through normal native issuance in another request. Reopen the ordinary list and details in the original process immediately. Do not call `refresh()`, clear caches or rebuild the fixture between observations.
4. Verify the current exact match, EUR 100 applicable, EUR 25 possible excess and correct **Jāpārbauda** membership under the accepted rules. A suggestion must never turn the receipt into an allocation, silently spend excess, or mark the invoice paid. Compare the result with **Atjaunot izvērtējumu** and the equivalent invoice-before-import case.
5. Repeat with batch issuance and an exact amount. Exercise both ordinary suggestions and review membership. A clean exact match may legitimately need no discrepancy review. Confirm unrelated receipts are unaffected.

## Trace and close only demonstrated gaps

Trace the Hub route in `apps/admin_hub/urls.py`, `reconciliation_views.py`, `receipt_list.py` and the matching templates. Follow `receipt_review.worklist`, `_version`, `_scan`, `inspect_receipt`, `refresh` and `decide` in `apps/billing/receipt_review.py`. Compare import and existing-receipt paths through `receipt_intelligence.py`, `receipt_matching.py`, `receipt_classification.py`, `payer_memory.py`, `native_statement_import.py` and `native_reconciliation.py`. Check individual and batch issuance, corrections, reversals, evidence expiry and staff permissions at their owning services.

- Distinguish stored classification, computed suggestions, queue membership and a staff decision. Preserve manual exclusions, other-income classifications, review history, existing allocations and payer consent. Follow existing decision invalidation rules when material facts change. Never silently rewrite prior decisions.
- Verify freshness after credits, allocations, partial or split payments, reversals, link revocation and relevant rule or configuration changes. Distinguish changes requiring a normal application restart from runtime evidence changes. Test warm caches and separate PostgreSQL connections where relevant. Check rollback, stale signed confirmations and repeated requests. No new automatic financial writes.
- Cover ambiguous siblings, missing or expired originals, denied evidence access and different actors. Keep bank evidence masked and audited. Preserve the separation between payer recognition and transaction identity. No sensitive identifiers, raw bank payloads, tokens or secrets in logs, reports or screenshots.
- Preserve the all-date default, sorting, filters, cross-page search, manual selection and 50-row pagination. Include a target beyond page one. Verify unchanged reads reuse the existing index and avoid unnecessary full-history scans. Report any measured limitations honestly.
- If the baseline already passes, deliver meaningful missing regression coverage and correct stale planning or operating notes. Explain what already worked. If a failure is reproduced, capture the failing test, apply the smallest domain fix and rerun it. Avoid speculative schema changes and unrelated UI or matching-policy redesign.

## Verification and delivery

Use isolated private storage, stub providers, synthetic fixtures and the locked uv environment. Check database targets without exposing secrets. Read [testing guidance](../../testing.md). Start with the focused tests and extend as needed.

```sh
uv run pytest -q tests/billing/test_receipt_intelligence.py tests/billing/test_receipt_review.py tests/billing/test_receipt_matching.py tests/billing/test_receipt_classification.py tests/billing/test_receipt_pagination.py tests/billing/test_receipt_queue.py
uv run pytest -q tests/billing/test_payer_memory.py tests/billing/test_native_reconciliation.py tests/billing/test_native_statement_import.py tests/billing/test_native_issuance.py tests/admin_hub/test_hub_native_batch.py
uv run pytest -q tests/acceptance/test_intelligence_browser.py tests/acceptance/dec6_browser.py
uv run python manage.py check
uv run ruff check .
uv run mypy .
git diff --check
```

Include any new tests explicitly. Run the full PostgreSQL suite for substantive changes per AGENTS.md. Check migration drift and disposable migration application if models change. Exercise the real Latvian Hub at desktop and phone widths with reload, allowed and denied requests, a staff confirmation and a stale retry. Compare financial records before and after read-only reassessment separately from intentional fixture writes and access auditing. Report skipped checks separately.

Obtain fresh independent security, privacy and financial integrity review of consequential changes, resolve findings and obtain recheck. Verify delegated evidence yourself. Update the affected plan and operations guide. Return a concise account of the baseline, changes, exact test outcomes, remaining risks and a synthetic owner walkthrough with expected results.

## Boundaries

Keep all work local and TEST-only. Preserve both the staff and temporary parent LAN instances. Prior walkthrough authorization is scoped to those exercises. Do not change their data or settings, expose another listener or claim owner acceptance for new behavior without authorization. Follow AGENTS.md for any newly authorized LAN preparation. No live bank access, real email, production changes, grant or retention changes, D10 automation, deployment, commits, merges or pushes. Formal F1 acceptance, accountant approval and live activation remain separate.
