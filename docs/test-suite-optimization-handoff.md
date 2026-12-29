# FK Cēsis MMS test suite optimization | Fresh agent handoff

## Assignment

Start on `dev`. Review the current suite against the evidence below and propose the smallest test-only improvements that reduce repeated setup while retaining the same behavioral guarantees. If the owner has authorized implementation, apply and measure the changes in independent steps. Otherwise return the ranked plan and evidence. This handoff grants no permission to change CI, application behavior, production settings, provider access, deployment or Git history.

Read [AGENTS.md](../AGENTS.md), [testing](testing.md), [CI](../.github/workflows/ci.yml), [shared fixtures](../tests/conftest.py) and the domain fixtures. Follow the project skills. Inspect branch, recent commits, diffs and untracked files before editing. The review baseline was `499710d` on 22 December 2026. Preserve unrelated work, including any local ZIP, bundle and .cc-connect directory. Check for newer fixes before using the counts below.

## What was measured

The full PostgreSQL 18 run passed 4,984 tests in 21m 38s locally. Ten separate DEC-6 browser tests also passed. On GitHub, [December 9](https://github.com/linards-kalvans/fk-cesis-mms/actions/runs/48245022527) had 3,716 tests in 5m 05s. Two December 21 test runs had 4,966 tests in [16m 44s](https://github.com/linards-kalvans/fk-cesis-mms/actions/runs/50867296047) and [22m 56s](https://github.com/linards-kalvans/fk-cesis-mms/actions/runs/50834608753). The SMTP change added 18 cases. Compare repeated runs on the same host before estimating CI impact.

A read-only review used temporary in-process overrides on isolated PostgreSQL 18. No optimization was committed. Both versions passed the same selected cases.

| Sample | Baseline | Experiment | Change |
|---|---:|---:|---:|
| 23 reconciliation and import cases, warm database | 58.73 s | 15.27 s | −74% |
| 10 billing reassignment cases | 3.31 s | 1.11 s | −66% |

The 23-case baseline spent 41.42 s in setup, 12.29 s in calls and 4.48 s in teardown. Within these phases, 69 PDF renders took 30.09 s, 23 password hashes took 4.06 s and 23 flushes took 4.45 s. The trial combined a dummy PDF, passwordless forced staff login and rollback-based database isolation. This measures opportunity only. Do not copy the global overrides or use dummy bytes where PDF validity matters. The reassignment trial isolated staff login setup. Twelve password hash operations cost 2.10 s. These samples do not predict a whole-suite percentage.

## First actions and review priorities

1. **Correct OCR test isolation first.** In [the fallback tests](../tests/registrations/test_parent_ocr_prefill_flow.py#L186) two tests patch a registration alias while the [worker](../apps/integrations/tasks.py#L103) calls `apps.integrations.tasks.safe_extract_document_data`. With a synthetic provider URL and all HTTP intercepted, the four tests passed despite two attempted HTTP requests. The display test also passed with enqueue disabled because the child's name contains “Fallback” in the page heading. Install a fail-on-network guard before reproducing. Stub the actual worker boundary, assert the failed document state and test the specific failed-status UI rendered by [async_upload.js](../static/js/async_upload.js#L360). Make sure the assertion fails when fallback rendering is removed. Keep a separate edit-after-failure test.
2. **Remove unnecessary password work.** [The shared staff client](../tests/conftest.py#L145) is requested by 281 cases. It creates a password then checks it again. [W2 issuance setup](../tests/acceptance/w2_native/test_native_issuance.py#L85) hashes a password before force-login. For non-auth tests use a fresh user with an unusable password and `force_login`. Preserve the exact role, grants, CSRF checks and negative cases. Check users of the old credentials. Keep genuine login, OTP, password and session tests unchanged.
3. **Split the [D5 fixture](../tests/acceptance/w2_reconciliation/conftest.py#L75).** Collection found 139 dependent cases. Three HTTP issuance journeys each imply 417 renders if every setup completes. Start with the 11 invalid receipt cases and the replay case in [test_entry.py](../tests/acceptance/w2_reconciliation/test_entry.py#L133), plus five [malformed imports](../tests/acceptance/w2_statement_import/test_statement_import.py#L162). Provide access-only, receipt-only and explicit one/multiple document factories. Use real issuance when the test depends on signed previews, immutable bytes, multiple balances or cross-feature integration. Keep the [complete lifecycle](../tests/acceptance/w2_dev/test_lifecycle.py) intact.
4. **Share immutable outputs.** Twenty [sample invoice tests](../tests/acceptance/w2_example/test_example_invoice.py#L159) render both entry points each time. Share immutable bytes and parsed text per module as in [the billing example](../tests/billing/test_example_invoice.py#L173). Keep separate guarded renders for determinism, both entry points, no network, no writes and log privacy. Avoid broadening function-scoped monkeypatch, caplog or writable temporary paths. Share one read-only subprocess snapshot per identical environment in [settings tests](../tests/test_settings_env.py#L269). Keep distinct environments isolated.
5. **Narrow database transactions individually.** Collection found 538 cases with transaction markers, transactional fixtures or live servers. A static review estimated up to 255 candidates for rollback isolation. Recount before changing any marker. Begin with [read scope](../tests/acceptance/w2_reconciliation/test_read_scope.py), entry validation and malformed imports. Keep separate PostgreSQL connections and real commits for lock races, live servers, commit hooks, snapshot isolation, migrations, delivery and recovery. [Delivery reservation](../apps/billing/native_delivery.py#L595) rejects an ambient transaction with HTTP 409. A generic 409 assertion can pass for the wrong reason. Assert the intended refusal and unchanged evidence. [The ledger parent test](../tests/acceptance/w2_reconciliation/test_ledger.py#L353) performs a real delivery.
6. **Reduce application and file setup.** Hub and registration submission fixtures have 401 and 261 collected consumers. The [11 Hub field tests](../tests/admin_hub/test_hub_fields.py) only need field values but [their fixture](../tests/admin_hub/conftest.py#L124) creates three files and submits a registration. Use minimal models for presentation tests. Share immutable image bytes and builders across domains. Retain fresh files, clients, users and records for each mutable scenario. Keep storage private and disposable. For browser tests measure process startup before sharing a browser and always isolate contexts, cookies and downloads.

## Measurement and acceptance

Use Python 3.14+, locked uv dependencies, isolated PostgreSQL 18, disposable private and media roots and synthetic settings. Disable project dotenv loading, block outbound providers and never attach a worker to a shared queue. Verify the database target without printing secrets. Use the CI Chromium selector. Run the following from the repository root after isolation is established.

```sh
uv run pytest --collect-only -q
uv run pytest -q --reuse-db --durations=0 \
  tests/acceptance/w2_reconciliation/test_read_scope.py \
  tests/acceptance/w2_reconciliation/test_entry.py::test_missing_csrf \
  tests/acceptance/w2_statement_import/test_statement_import.py::test_rejected_input_has_no_financial_writes
uv run pytest -q --reuse-db --durations=0 tests/billing/test_billing_record_reassignment.py
uv run pytest -q tests/registrations/test_parent_ocr_prefill_flow.py::TestManualFallbackOnOcrFailure
uv run pytest -q -m "not slow" --durations=30
uv run pytest -q --durations=50
uv run pytest -q tests/acceptance/dec6_browser.py
uv run ruff check .
uv run mypy .
git diff --check
```

Record cold startup separately. Compare the median of at least three warm runs of each affected sample, then compare full runs under matching conditions. Report setup, call and teardown costs, test count, skipped tests and changed assertions. Check that representative tests also pass alone and in a different order. Preserve the existing CI lane contract. Do not obtain speedups by skipping, deleting or reclassifying tests, relaxing permissions or masking provider calls.

Have an independent reviewer check coverage and isolation before calling a change ready. Return the scoped diff, measurements, risks, remaining bottlenecks and a recommendation on whether CI parallelization is still worthwhile. The earlier 8–12 minute local and 6–10 minute GitHub test targets are aspirations, not acceptance thresholds.
