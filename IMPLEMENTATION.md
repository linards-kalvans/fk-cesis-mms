# W2 D5 — manual TEST reconciliation implementation

## What changed

Implemented the local TEST-only Admin Hub reconciliation workflow required by
`BRIEF.md` and `ACCEPTANCE.md`:

- **Durable ledger** (`apps/billing/models.py`, migration
  `apps/billing/migrations/0022_nativepaymentallocation_and_more.py`):
  - `NativePaymentReceipt(source, reference, amount, currency, value_date, actor)`
    with unique `(source, reference)` identity and append-only semantics.
  - `NativePaymentAllocation(receipt, document, amount, actor)`.
  - `NativePaymentAllocationReversal(allocation, actor, reason)` (one-to-one
    with the original allocation, which is retained).
  - Added the distinct permissions `billing.record_native_payment_receipt`,
    `billing.allocate_native_payment_receipt`,
    `billing.reverse_native_payment_allocation`.
- **Service boundary** (`apps/billing/native_reconciliation.py`):
  - Default-off `NATIVE_INVOICE_TEST_RECONCILIATION_ENABLED` gate, configured
    TEST series check and explicit synthetic source map check
    (`NATIVE_INVOICE_TEST_RECONCILIATION_SOURCES`).
  - Receipt recording with canonical decimal replay (`120`, `120.0`, `120.00`),
    conflict (`409`) for changed amount/currency/value date under the same
    identity, and validation for `fixture:` references, EUR currency, positive
    exact ≤2-decimal amounts and real ISO value dates.
  - Signed previews for split allocation and reversal binding actor, operation
    id, scope, canonical document-sorted selection, reason, configured scope and
    a complete financial-state fingerprint. Confirmation rechecks boundary,
    permissions, actor, operation identity, posted payload, state and caps under
    locks. Replays are refused as stale (`409`) with no additional effects.
  - Shared D4/D5 lock order in one transaction: affected `BillingRecord` rows
    ascending, then issued `NativeInvoiceDocument` rows ascending, then receipt
    rows ascending, then dependent correction/allocation/reversal rows ascending.
  - Atomic ledger + redacted audit writes via
    `append_reconciliation_audit(...)` (`native_payment_receipt_recorded`,
    `native_payment_allocated`, `native_payment_allocation_reversed`); audit
    metadata omits raw references, free-text reasons, personal data and PDFs.
  - Allocations obey both invoice outstanding (using the D4 calculation) and
    receipt remaining limits; reversals release funds without deleting the
    allocation or fabricating verified-zero evidence.
- **D4 integration** (`apps/billing/native_corrections.py`):
  - Replaced the zero-allocation hook with a durable net allocation read
    (`NativePaymentAllocation` rows with no linked reversal), so D4 credits and
    voids share the same outstanding calculation and are blocked by active
    allocations.
- **Audit actions** (`apps/core/models.py`, migration
  `apps/core/migrations/0017_alter_auditevent_action.py`): added the three D5
  audit action choices.
- **Hub surface** (`apps/admin_hub/reconciliation_views.py`,
  `apps/admin_hub/urls.py`, `templates/admin_hub/native_reconciliation.html`,
  `templates/admin_hub/base_hub.html`):
  - Dedicated staff-only page named `admin_hub:native-reconciliation`, linked
    from the Hub navigation/queue.
  - Active staff can read; record/allocate/reverse writes require their own
    distinct permissions; all writes use CSRF-protected POST forms.
  - Implements the frozen `data-d5-*` selectors, real Hub forms for record,
    allocate preview/confirm, reverse preview/confirm, receipt history with
    actor/reason and reloadable receipt GET detail.
- **Settings** (`fk_cesis_mms/settings.py`): added the default-off D5 gate and
  empty default synthetic source mapping.
- **Developer tests** (`tests/billing/test_native_reconciliation.py`): focused
  service and view tests for identity replay/conflict, validation, split
  allocation/reversal/audit rollback, D4 blocking, permissions and gate.

No provider, mail, queue, payment-status, PDF, parent-portal or document
mutation paths were added or changed.

## Files touched

- `apps/billing/models.py`
- `apps/billing/native_reconciliation.py` (new)
- `apps/billing/native_corrections.py`
- `apps/billing/migrations/0022_nativepaymentallocation_and_more.py` (new)
- `apps/core/models.py`
- `apps/core/migrations/0017_alter_auditevent_action.py` (new)
- `apps/admin_hub/reconciliation_views.py` (new)
- `apps/admin_hub/urls.py`
- `templates/admin_hub/native_reconciliation.html` (new)
- `templates/admin_hub/base_hub.html`
- `fk_cesis_mms/settings.py`
- `tests/billing/test_native_reconciliation.py` (new)
- `tests/acceptance/w2_reconciliation/test_races.py` (acceptance-designer
  cookie-copy correction present in the worktree; included in this commit)
- `IMPLEMENTATION.md` (new)

Product code did not modify `tests/acceptance/`. The uncommitted
acceptance-designer correction in `test_races.py` replaces
`other.cookies.update(cookies)` with per-cookie assignment so the frozen race
helper works under Python 3.14, and is committed as present in the worktree.

## Commands to run unit tests

```bash
uv run --python 3.14 pytest -q tests/billing/test_native_reconciliation.py tests/billing/test_native_corrections.py
```

Broader affected unit suites run:

```bash
uv run --python 3.14 pytest -q tests/billing tests/admin_hub
```

Results:
- New + D4 focused unit tests: **24 passed**.
- `tests/billing tests/admin_hub`: **1027 passed**.
- `uv run --python 3.14 ruff check .`: **All checks passed!**
- `uv run --python 3.14 python manage.py makemigrations --check --dry-run`: **No changes detected**.

## Commands to run acceptance tests

From the repository root with Python 3.14 via `uv` and an isolated disposable
PostgreSQL 18 `DATABASE_URL`:

```bash
export DATABASE_URL='postgres://postgres:postgres@<local-pg-host>:<port>/postgres'
export W2_STRICT_ACCEPTANCE=1
export W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell

uv run --python 3.14 pytest --collect-only -q tests/acceptance/w2_reconciliation
uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation
uv run --python 3.14 pytest -q tests/acceptance
```

## Race-helper cookie-copy correction

The original frozen `tests/acceptance/w2_reconciliation/test_races.py` used
`other.cookies.update(cookies)` with `dict[str, str]` values on an
`http.cookies.SimpleCookie`; under Python 3.14 that stores plain strings instead
of `Morsel` objects and fails before reaching Django. The acceptance-designer
correction (present uncommitted in this worktree) assigns each cookie
individually:

```python
for key, value in cookies.items():
    other.cookies[key] = value
```

With that correction all **50** D5 acceptance tests pass, including all **5**
race tests, and the full `tests/acceptance` suite passes **177 passed, 0
skipped** (using isolated disposable PostgreSQL 18.6 and headless Chromium). No
product-side workaround is used.

## Security read-scope fix (follow-up to `1eefe8e`)

Addressed both blocking findings from independent security review:

- **Read authorization:** `apps.billing.native_reconciliation` now accepts
  `billing.view_nativepaymentreceipt` (the built-in view permission) or any one
  of the three D5 write permissions for active staff reads. Inactive staff,
  nonstaff users, and staff with only unrelated or issuance permissions are
  refused with a no-data 404. `apps/admin_hub/templatetags/hub_tags.py` and
  `templates/admin_hub/base_hub.html` gate the Hub navigation link with the same
  capability plus an open valid TEST boundary, evaluated per request.
- **Gate and scope on GET:** list and direct detail refuse access (no-store
  404) unless the D5 gate, valid configured TEST series and valid configured
  source map are all active. Receipt list/detail are filtered to currently
  configured sources on each GET; a removed source disappears from the list and
  is not readable by direct `?receipt=` URL.
- **TEST/provider document visibility:** invoice rows and history are filtered
  through the same eligibility scope (TEST series, configured series, currency,
  confirmed record, no provider/legacy marker or ambiguous provider state, no
  terminal void) before any `native_corrections.outstanding(...)` balance read
  or template exposure. Allocations/reversals linked to out-of-scope documents
  are removed from receipt history.
- Read-only view permission renders no `data-d5-form` write forms; distinct
  write permissions and all existing write/audit/lock/D4 semantics are
  preserved. No frozen input or Python shim was added.

### Follow-up files touched

- `apps/billing/native_reconciliation.py`
- `apps/admin_hub/reconciliation_views.py`
- `apps/admin_hub/templatetags/hub_tags.py`
- `templates/admin_hub/base_hub.html`
- `tests/billing/test_native_reconciliation.py`
- `IMPLEMENTATION.md`

### Exact follow-up verification results

Run with Python 3.14 via `uv`, an isolated disposable PostgreSQL 18.6
`DATABASE_URL`, `W2_STRICT_ACCEPTANCE=1` and the headless Chromium shell:

```bash
uv run --python 3.14 pytest -q tests/billing/test_native_reconciliation.py tests/billing/test_native_corrections.py
# 25 passed

uv run --python 3.14 pytest --collect-only -q tests/acceptance/w2_reconciliation
# 65 tests collected

uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_read_scope.py
# 15 passed

uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_entry.py \
  -k 'default_off or distinct_permissions or missing_csrf or boundary_rechecked'
# 9 passed

uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_ledger.py -k revoking
# 2 passed

uv run --python 3.14 pytest -q tests/acceptance
# 192 passed, 0 skipped

uv run --python 3.14 ruff check .
# All checks passed!

uv run --python 3.14 python manage.py makemigrations --check --dry-run
# No changes detected
```

## Minor review fixes (bounded primary keys and hidden active allocations)

Addressed the two approved minor review findings without changing frozen
acceptance inputs or ledger accounting:

- **Bounded primary-key parsing on view paths:**
  - Exposed `apps.billing.native_reconciliation.parse_primary_key(...)` from the
    existing bounded ASCII-digit parser (`1..2**63-1`).
  - GET `?receipt=` now uses it and returns a controlled `400`/`404` response
    for non-ASCII digits, non-positive values, malformed values and oversized
    integers instead of calling unbounded `int(...)`/`.isdigit()`.
  - POST preview/confirmation receipt selection is checked with the same parser,
    and the `confirm_allocate` response fallback no longer performs an unbounded
    `int(request.POST["receipt"])` conversion.
- **Hidden active allocation refusal:**
  - `apps/admin_hub/reconciliation_views.py` checks whether any active
    (non-reversed) allocation on a receipt references a document outside the
    current authorized TEST read scope (configured series, TEST series, currency,
    confirmed record, no provider/legacy/ambiguous marker or terminal void).
  - Receipt detail and POST preview/confirmation response paths return a
    controlled no-store `404` before rendering remainder/history or computing
    visible balances when such a hidden active allocation exists.
  - Reversed hidden allocations are ignored for this refusal, so receipts with
    only reversed hidden allocations retain their useful visible detail.
  - `receipt_remaining(...)`, write validation under the shared locks, and the
    durable ledger are untouched: hidden amounts are never subtracted or
    filtered from accounting sums.
- Added focused product-side unit regressions for non-ASCII/oversized receipt
  IDs, hidden active allocation refusal across GET/POST preview/confirmation
  paths, unchanged ledger sums, and reversed hidden allocation detail.

### Exact verification for minor review fixes

Unique disposable PostgreSQL 18.6 instance (`DATABASE_URL` on `127.0.0.1:32794`)
and headless Chromium shell:

```bash
uv run --python 3.14 pytest -q tests/billing/test_native_reconciliation.py tests/billing/test_native_corrections.py
# 34 passed

uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_read_scope.py
# 15 passed

uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation
# 65 passed

uv run --python 3.14 pytest -q tests/acceptance
# 192 passed, 0 skipped

uv run --python 3.14 ruff check .
# All checks passed!

uv run --python 3.14 python manage.py makemigrations --check --dry-run
# No changes detected
```

## Criterion 12 POST scope gate

Addressed the supplemental POST-scope finding without changing frozen inputs,
ledger accounting or in-scope business refusals:

- **One generic refusal:** `apps.billing.native_reconciliation` now exposes
  `GENERIC_NOT_FOUND_CODE = "not_found"`, and POST scope failures return the
  same no-store `404` body `not_found`.
- **View-level scope precheck:** `apps/admin_hub/reconciliation_views.py`
  resolves the posted receipt, every allocation target document and the
  reversal allocation before calling the service. Missing receipts, documents
  or allocations, removed-source receipts, missing/different-series/non-TEST/
  provider-marked/ambiguous documents and foreign allocations all return the
  identical generic response. The precheck runs only after active-staff read
  access, the open gate and the intent's distinct write permission, so
  permission/gate/CSRF behavior is preserved.
- **Split ordering:** all selected document targets are scoped before amount
  validation, so a hidden line in a split produces the generic 404 instead of an
  in-scope amount-limit error.
- **Service preview/confirm scope:** allocation and reversal previews now map
  missing/hidden receipts, documents and allocations to the same generic
  refusal before token/payload/prior-reversal or amount errors. Confirmations
  revalidate every target under the existing shared locks before state checks,
  ledger insertions or audit writes; out-of-scope changes produce no evidence
  and no audit.
- **Preserved behavior:** in-scope overage returns `409 insufficient_outstanding`,
  repeated in-scope reversal returns `409 allocation_already_reversed`,
  successful allocation/reversal, distinct permissions, CSRF, actor binding,
  idempotency, ledger balances and D4 boundaries are unchanged.
- Added a focused unit regression asserting byte-identical generic 404s and no
  ledger/audit effects across missing receipt/document/allocation cases.

### Exact verification for Criterion 12

Unique disposable PostgreSQL 18.6 instance (`DATABASE_URL` on
`127.0.0.1:32796`) and real headless Chromium:

```bash
uv run --python 3.14 pytest -q tests/billing/test_native_reconciliation.py tests/billing/test_native_corrections.py
# 35 passed

uv run --python 3.14 pytest --collect-only -q tests/acceptance/w2_reconciliation
# 79 tests collected

uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_post_scope.py
# 14 passed

uv run --python 3.14 pytest -q tests/acceptance
# 206 passed, 0 skipped

uv run --python 3.14 ruff check .
# All checks passed!

uv run --python 3.14 python manage.py makemigrations --check --dry-run
# No changes detected
```

## Criterion 13 receipt-wide scope under confirmation locks

Addressed the receipt-wide locked-scope finding on the confirmations:

- **Pre-lock discovery:** both `confirm_allocation` and `confirm_reversal` now
  discover all active `NativePaymentAllocation` document and `BillingRecord`
  parents for the receipt, plus the requested allocation/reversal targets,
  before acquiring any row lock.
- **Established lock hierarchy:** confirmations acquire affected
  `BillingRecord` rows ascending, then `NativeInvoiceDocument` rows ascending,
  then linked materialized `BillingInvoice` rows ascending (to protect provider
  eligibility reads that provider jobs update directly), then the receipt row,
  then dependent correction/allocation/reversal rows ascending.
- **Fresh active set under lock:** after locking the receipt, both
  confirmations re-lock dependent rows and derive the active receipt allocation
  set again from fresh locked evidence. If that set contains a parent outside
  the already locked record/document set, the transaction refuses with the
  documented stale `409 stale_receipt_scope` response and no side effects
  (no evidence or audit).
- **Locked scope revalidation:** every current active invoice document and
  every selected target is rechecked for configured TEST series, source,
  provider/legacy/ambiguity state and eligibility using the held locked
  records/documents before fingerprints, balances or writes. Scope failures
  return the same generic `404 not_found`; original receipts, allocations,
  reversals and audit rows are preserved.
- D4, D5 race/POST/read scope behavior, permissions, CSRF, actor binding,
  replay/idempotency and ledger sums remain unchanged.

### Exact verification for Criterion 13

Clean disposable PostgreSQL 18.6 instance (`DATABASE_URL` on
`127.0.0.1:32798`, removed after the run) and real headless Chromium:

```bash
uv run --python 3.14 pytest -q tests/billing/test_native_reconciliation.py tests/billing/test_native_corrections.py
# 35 passed

uv run --python 3.14 pytest --collect-only -q tests/acceptance/w2_reconciliation
# 86 tests collected

uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_locked_scope.py
# 7 passed

uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_races.py
# 5 passed

uv run --python 3.14 pytest -q tests/acceptance/w2_reconciliation/test_post_scope.py
# 14 passed

uv run --python 3.14 pytest -q tests/acceptance
# 213 passed, 0 skipped

uv run --python 3.14 ruff check .
# All checks passed!

uv run --python 3.14 python manage.py makemigrations --check --dry-run
# No changes detected
```
