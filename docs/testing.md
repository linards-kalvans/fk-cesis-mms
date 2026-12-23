# Testing

## Commands

Use PostgreSQL 18 with a disposable database, synthetic provider settings,
`PYTHON_DOTENV_DISABLED=1` and the strict browser selector below. For fast
feedback, run an affected file or node first. Use `--reuse-db` only with
a dedicated local database and recreate it after migration changes. Use a
fresh database for migration seed checks and full runs. Reusing a database
after a transaction test can leave the seed rows absent.

```bash
uv run pytest -q --reuse-db tests/admin_hub/test_hub_queue.py
uv run pytest -q -m "not slow" -n 4 --dist load
uv run pytest -q -n 4 --dist load
uv run pytest -q -n 2 --dist load tests/acceptance/dec6_browser.py
uv run ruff check .
uv run mypy .
```

Omit `-n` and `--dist` for serial debugging. The default `uv run pytest -q`
still runs every discovered case. The DEC-6 file needs explicit selection.

## CI lanes

[CI](../.github/workflows/ci.yml) starts three jobs with separate PostgreSQL
services. Each runs four pytest-xdist workers. Core and staff use `--dist load`
to preserve pytest-django ordering on each worker. Schedule and singleton
tests need migration seed rows before transaction tests flush the database.
Acceptance uses `--dist loadfile` to keep module fixtures together.
Use `--dist load` for combined local runs that include core tests.

| Job | Included tests |
| --- | --- |
| core | All discovered tests outside the three directories below |
| staff | `tests/admin_hub` and `tests/billing` |
| acceptance | `tests/acceptance` |

Every job applies `-m "not slow"` for pull requests. Pushes to dev or main
and manual runs include slow cases. On those runs core also executes the
separate DEC-6 browser suite with two workers. The aggregate `Test` check
requires all three jobs to succeed before the existing image job can run.

pytest-django appends a worker suffix to each database name. Each worker
gets private and media directories under its own pytest temporary root.
Use a different base database name for each concurrent local invocation.
Two invocations can both use worker `gw0` and collide on the same database.
Keep independent PostgreSQL connections inside lock and race tests.

## Markers

Declared in `pyproject.toml` under `[tool.pytest.ini_options]`.

- `slow` — excluded from the PR fast lane; still runs in the full suite.
  Use for expensive tests that are valuable in the full suite but not needed
  for every PR feedback cycle.
- `admin_view` — Django admin render/action coverage. **Label only**; does
  not change selection.
- `external_contract` — adapter / provider contract coverage (Invoice
  Ninja, DocuSeal, tiny-IDP). **Label only**; does not change selection.

Only `slow` changes which tests run. `uv run pytest -q -m "not slow"` runs
every unmarked test and every test labelled only with `admin_view` /
`external_contract`.

## Rules for using `slow`

Prefer `slow` on broad admin / view / contract matrix scans, not on the
only test for a high-risk path.

Do not mark the only coverage for these paths as `slow` unless a fast
lower-level test covers the same risk:

- security permissions;
- billing money calculations;
- document access controls;
- audit writes;
- migrations;
- data-loss prevention;
- external payload builders.

Prefer one fast service / unit test plus one slow end-to-end admin / view
test over many repeated slow admin / view tests.

## Lanes (CI contract)

The contract is enforced by `tests/deployment/test_test_lanes_contract.py`:

- `pyproject.toml` documents the three markers;
- `.github/workflows/ci.yml` selects the fast lane on `pull_request`;
- `.github/workflows/ci.yml` keeps the full suite on every other event.

If you add a new marker, register it in `pyproject.toml` and update both
this file and the contract test.

## Browser coverage

The OCR failure workspace test uses Playwright to upload a synthetic image
and verify the Latvian manual-entry alert after polling. It uses the same
Chromium selector as W2. Set `W2_CHROME_HEADLESS_SHELL` to the executable
and `W2_STRICT_ACCEPTANCE=1` to fail when Chromium is missing. Without
strict mode the selector can skip browser cases if no executable is found.
Run `uv run pytest -q tests/acceptance/dec6_browser.py` separately.

## First optimization pass, 22 December 2026

Keep mutable records, clients, uploads and browser contexts fresh per test.
For staff scenarios outside authentication, use a fresh user with no usable
password and force login. Retain the required permissions and CSRF settings.
D5 receipt tests can use `d5_client` and the HTTP `record` helper. Request
`d5_one_document`, `d5_two_documents` or `d5` for one, two or three real
issued invoices. Keep real transactions for delivery, recovery, commit hooks,
live servers and races. Delivery reservation rejects an ambient transaction,
so check the refusal reason and unchanged evidence.

Compared with `499710d` on Python 3.14.4 and disposable PostgreSQL 18.6.
Each column below shows independent medians in seconds for three warm
`--reuse-db` runs of the same 109 tests, before → after. Phase totals
exclude collection and process startup. Full runs overlapped these samples
on the same host, so the results include variable contention.

| Sample | Cases | Setup | Call | Teardown | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| Read scope, missing CSRF, malformed imports | 23 | 53.13 → 18.19 | 18.93 → 13.84 | 8.69 → 0.07 | 81.79 → 32.11 |
| Invalid receipts and replay | 12 | 25.19 → 0.15 | 1.22 → 0.89 | 4.12 → 0.02 | 30.53 → 1.05 |
| Billing reassignment | 10 | 2.64 → 0.14 | 0.32 → 0.16 | 0.03 → 0.02 | 2.96 → 0.31 |
| Hub fields | 11 | 0.45 → 0.20 | 0.01 → 0.01 | 0.02 → 0.02 | 0.48 → 0.22 |
| Settings environments | 32 | 0.05 → 4.05 | 22.99 → 8.86 | 0.01 → 0.01 | 23.05 → 12.82 |
| Example invoice acceptance | 21 | 25.65 → 4.91 | 0.01 → 0.17 | 0.02 → 0.01 | 25.68 → 5.12 |
| Combined | 109 | 107.71 → 27.76 | 44.58 → 23.89 | 12.92 → 0.15 | 165.21 → 51.82 |

The initial cold database run of the 11 Hub fields tests took 5.43 s.
The combined warm pytest median including startup was 166.25 → 52.57 s.
Settings subprocess work moved partly into module fixture setup. Only
immutable snapshots and parsed PDF results are shared. Fresh guarded renders
still exercise both entry points, file and network restrictions and logging.

Both cold full runs passed 4,984 tests with zero skips. Pytest elapsed
time fell from 1,454.44 s to 1,180.48 s (18.8%). Setup fell from 704.97 s
to 455.30 s, calls from 547.35 s to 524.69 s and teardown from 195.07 s
to 183.75 s. Transaction or live-server cases fell from 538 to 496.
The fast lane passed 4,666 cases in 1,063.10 s with 318 deselected.
All ten separate DEC-6 browser cases passed. The 109-case sample also
passed in a different order. These local runs used separate source copies
and databases on one host. Their overlapping workloads varied, so repeat
on CI before forecasting savings.

The largest remaining modules were reconciliation ledger (60 s), statement
import (53 s) and intelligence browser tests (51 s). Median Chromium launch
alone took 0.046 s in three launches with Playwright running. Keep browsers
isolated.

## Parallel execution and fixture changes

The second pass reduces invoice counts in register, statement and ledger
tests. Read and POST scope tests reuse real PDF bytes only for equal frozen
invoice inputs within one module. They still issue fresh records through
HTTP. Delivery, correction, and concurrency cases retain real rendering
where evidence is under test. The browser review and reassessment scenarios
use smaller pages to put the target beyond page one. The separate DEC-6
journey verifies the standard 50-row page.

### Second-pass measurements

The local replay used Python 3.14.4, PostgreSQL 18.6, strict Chromium,
synthetic settings and separate source copies and database names. Each
group used the shell commands from the workflow. The jobs overlapped
with other checks to varying degrees. These are pytest times, excluding
GitHub provisioning and dependency installation.

| Full group | Cases passed | Seconds |
| --- | ---: | ---: |
| core | 3,137 | 66.64 |
| staff | 1,550 | 136.82 |
| acceptance | 298 | 167.54 |
| DEC-6, after core | 10 | 35.72 |

The three discovery groups partition 4,985 cases, including one new CI
contract test. The PR selection partitions 4,667. Independent collection
checks found no overlapping or missing cases in either selection. Stable
parameter IDs keep generated PDF bytes and signed consent values out of
test names and make worker collections reproducible.

A cold 283-case sample took 56.75, 51.04 and 49.18 seconds with two, four
and eight workers respectively. Four keeps database and memory use below
the eight-worker trial for a small difference on that sample. Worker counts
should be rechecked on the actual runners. The local PostgreSQL container
used tmpfs. With ten transactional delivery refusals, three alternating warm
runs gave a median 4.86 s on tmpfs and 5.57 s on ordinary Docker storage.
CI retains standard PostgreSQL storage.

A 17-case instrumented sample of register, ledger, reassessment and billing
reassignment tests reduced SQL executions from 10,803 to 5,202 and rendered
seven PDFs instead of thirteen. The six guardian consolidation tests fell
from 32.80 s to 7.72–8.90 s on a warm database by migrating once per module
fixture instance and rolling back each test's rows. The migration fixture
restores the latest schema in its teardown.

The separate PR replay passed 2,851 core cases in 50.92 s, 1,518 staff
cases in 92.98 s and 298 acceptance cases in 123.42 s. No tests were
skipped. GitHub-hosted elapsed time and total runner minutes remain
unmeasured. Three jobs use more concurrent runner capacity.

A single fresh local `uv run pytest -q -n 4 --dist load --durations=25`
passed all 4,985 discovered tests with zero skips in 300.29 s. The previous
serial run took 1,180.48 s under different load and storage conditions.
This comparison combines fixture, scheduling and environment changes.
The largest remaining case was the Hub catch-up batch at 18.35 s.
