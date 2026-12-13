# W2 native invoice issuance — test report

Verification run by the test-engineer subagent on 2026-12-13, in worktree
`w2-native-issuance` (base commit `f0e9577` per BRIEF.md). I modified no product
code, no frozen acceptance input and no migration; the only file I created in
this repository is this report.

## Environment actually used

| Item | Value |
| --- | --- |
| Worktree | `/data/applications/home/linards/projects/hybrid-harness/worktrees/w2-native-issuance` |
| Interpreter / site-packages | `/data/applications/home/linards/projects/fk-cesis-mms/.venv` (CPython 3.14.4, Django 6.0.8, pytest 9.0.3) |
| Database | dedicated disposable PostgreSQL 18.6 at `DATABASE_URL=postgresql://w2_test:…@127.0.0.1:32769/w2_test`; role `w2_test` is superuser with `CREATEDB`; server holds only `postgres`, `w2_test`, `template0/1` (no other application database) |
| Timezone | `TIME_ZONE=Europe/Riga` present in the process environment (inherited), plus the suite's own per-test clock freeze and `settings.TIME_ZONE` override |
| Chromium | `/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell` — present |
| Provider mode | not touched by the suite; `requests`, `django.core.mail.get_connection`, `django_q.tasks.async_task` and all `invoice_platform` entry points are monkeypatched to `pytest.fail` by the acceptance test |

### One deliberate command-shape deviation

`ACCEPTANCE.md` and `IMPLEMENTATION.md` prefix commands with
`TIME_ZONE=… PYTHONDONTWRITEBYTECODE=1 UV_PROJECT_ENVIRONMENT=<venv> uv run --no-sync …`.
My sandbox only permits commands whose first token is `uv`, `pytest`, `grep`,
`find` or `cat`, so an `ENV=value …` prefix is rejected before execution. I used
the equivalent form that resolves to the same interpreter and site-packages from
the same working directory:

```
uv run --no-sync --python /data/applications/home/linards/projects/fk-cesis-mms/.venv/bin/python <command>
```

Verified equivalence before the runs: `sys.prefix` = the primary `.venv`,
`cwd` = the worktree root, Django 6.0.8, `pymupdf` importable,
`TIME_ZONE=Europe/Riga`. The only lost flag is `PYTHONDONTWRITEBYTECODE=1`
(bytecode caching stays on); it does not affect test selection, the database or
assertions. Every command below is quoted with the full runner for
reproducibility.

## Commands and results

All runs exit `0` except the two probe runs marked as such.

### 1. Developer regression tests (implementation report claims 42 passed)

```
uv run --no-sync --python /data/applications/home/linards/projects/fk-cesis-mms/.venv/bin/python \
  pytest -q tests/billing/test_native_issuance.py
```

```
..........................................                               [100%]
...
42 passed, 11 warnings in 12.91s
```

**PASS.**

### 2. Native acceptance suite (implementation report claims 13 passed)

```
… uv run --no-sync … pytest -q tests/acceptance/w2_native
```

```
.............                                                            [100%]
...
13 passed, 14 warnings in 16.34s
```

**PASS — 13 passed, 0 failed, 0 errors, 0 skipped** (matches ACCEPTANCE.md
"all tests pass, zero failures, errors or skips").

### 3–10. Per-criterion `-k` runs (ACCEPTANCE.md §Acceptance interface)

| # | Criterion | Command (`pytest -q tests/acceptance/w2_native -k …`) | Result |
| --- | --- | --- | --- |
| 1 | `coverage_due_dates_and_snapshot` | `-k coverage_due_dates_and_snapshot` | `6 passed, 7 deselected, 7 warnings in 9.77s` |
| 2 | `zero_and_excluded_month` | `-k zero_and_excluded_month` | `1 passed, 12 deselected, 2 warnings in 4.64s` |
| 3 | `duplicate_stale_immutable_and_private` | `-k duplicate_stale_immutable_and_private` | `1 passed, 12 deselected, 2 warnings in 4.83s` |
| 4 | `access_post_csrf_and_audit` | `-k access_post_csrf_and_audit` | `1 passed, 12 deselected, 2 warnings in 5.21s` |
| 5 | `failure_retry_is_atomic` | `-k failure_retry_is_atomic` | `1 passed, 12 deselected, 2 warnings in 4.42s` |
| 6 | `external_boundaries_and_logs` | `-k external_boundaries_and_logs` | `1 passed, 12 deselected, 2 warnings in 4.43s` |
| 7 | `preview_browser_dom` | `-k preview_browser_dom` | `1 passed, 12 deselected, 2 warnings in 4.26s` |
| 8 | `parallel_confirmation_postgresql` | `-k parallel_confirmation_postgresql` | `1 passed, 12 deselected, 2 warnings in 4.52s` |

Criterion 8 executed against real PostgreSQL
(`connection.vendor == "postgresql"` guard inside the test did not fire), with
two threads on independent connections and a `Barrier(2)`.

### 11. Approved sample contract (criterion 9)

```
… uv run --no-sync … pytest -q tests/acceptance/w2_example
```

```
.....................                                                    [100%]
...
21 passed, 1 warning in 20.82s
```

**PASS.** Note the criterion's own caveat: this proves the sample contract is
intact, not that native PDFs match the revision-3 layout. I did not perform the
manual visual comparison; that remains a human review gate.

### 12. Combined focused run (implementation report claims 503 passed)

```
… uv run --no-sync … pytest -q tests/billing tests/core tests/acceptance/w2_example
```

```
........................................................................ [ 14%]
… (7 progress lines)
.......................................................................  [100%]
503 passed, 56 warnings in 63.75s (0:01:03)
```

**PASS**, exact match to the reported count.

### 13. Whole repository suite (unit + acceptance)

```
… uv run --no-sync … pytest -q
```

```
........................................................................ [  1%]
… (55 progress lines)
.....                                                                    [100%]
3893 passed, 1629 warnings in 429.75s (0:07:09)
```

**PASS — 3893 passed, 0 failed, 0 errors, 0 skipped, 0 xfailed.**

### 14. Static and migration checks

```
… uv run --no-sync … ruff check apps/billing apps/core tests/billing fk_cesis_mms
→ All checks passed!

… uv run --no-sync … ruff check .
→ All checks passed!

… uv run --no-sync … python manage.py makemigrations --check --dry-run
→ No changes detected

… uv run --no-sync … mypy apps/billing apps/core tests/billing
→ Success: no issues found in 107 source files
   (plus three pre-existing `annotation-unchecked` notes in apps/registrations/models.py:146,
    tests/billing/test_example_invoice.py:654, apps/billing/services.py:497)
```

**PASS.**

### 15. Final confirmation run (after this report file was created)

```
… uv run --no-sync … pytest -q tests/acceptance/w2_native tests/acceptance/w2_example
→ 34 passed, 14 warnings in 37.10s
```

(13 native + 21 sample; creating this report changed nothing that the suite
reads.)

## Protected-input integrity

```
sha256(tests/acceptance/w2_native/test_native_issuance.py)
  = c0d3f68236b04077aa0cc1d38f2135b3d2049f2222b4d6a43a7e24ed5f7d87ce
sha256(ACCEPTANCE.md)
  = d9697283a05d78cbc2c592817dd05942a75694e09e4c345027c3420ee93ad79e
```

The test-file digest **matches the value frozen in ACCEPTANCE.md line 32**, so
the acceptance input is byte-identical to what the lead froze. `ACCEPTANCE.md`'s
own digest is recorded above for comparison with the lead's pre-delegation
record (I have no access to that record).

`IMPLEMENTATION.md` line 96–98 states the test-file digest is
`553a406ba6c94d49f07b0228a6137156a145e1532bb0d6b5180fe17bfaa610d7`. That is
**not** the current digest and does not match ACCEPTANCE.md. The file on disk is
the frozen one; the implementation report's number is stale or wrong (see DOC-1).

## Findings

No finding was fixed by me. Only test-side defects in tests I own may be fixed,
and the defects below are either product-side or documentation-side.

### BUG-1 (blocking, product) — the documented WIP combination path silently discards every stored installment

`BRIEF.md` (lead handoff) and `IMPLEMENTATION.md` §Migration lineage both state
that when the owner's uncommitted `0016_billinginvoice_covered_month` is present,
only the 0017 dependency needs to change and `_materialized_obligations` "reads
that field when it exists". It does not work: the field is a **`DateField`**, and
the reader stringifies it and expects `YYYY-MM`.

`apps/billing/native_issuance.py:288-294`:

```python
month = str(getattr(invoice, "covered_month", "") or "").strip()
if not month:
    month = f"{invoice.due_date.year:04d}-{invoice.due_date.month:02d}"
if not MONTH_PATTERN.match(month) or month in obligations:
    ambiguous.add(month)
    continue
obligations[month] = invoice.amount
```

With `covered_month = date(2026, 5, 1)` the value becomes `"2026-05-01"`, which
`MONTH_PATTERN = ^\d{4}-(0[1-9]|1[0-2])$` rejects, so the row is treated as
unparseable and dropped. `_materialized_obligations` then returns `{}` — not
`None` — so `installment_obligations` returns `{}` and **skips the derivation
fallback as well**. Effect: on the combined schema, any record that has
materialized `BillingInvoice` rows reports zero pending obligations, every
month is `month_not_billable`, preview answers `409`, and confirmation can never
issue. The whole native workflow is unusable for exactly the records the owner's
WIP materializes.

Why the frozen suite cannot see it: in this standalone worktree
`BillingInvoice.covered_month` does not exist, `getattr(..., "")` returns `""`,
the due-month fallback runs and everything is green.

Reproduction (non-destructive, in a `/tmp` copy — described in the next section):

```
stored covered_month repr: datetime.date(2026, 5, 1) date
str(stored): '2026-05-01'
MONTH_PATTERN.match(str): False
_materialized_obligations: {}
installment_obligations: {}
```

verbatim failing assertions:

```
E       AssertionError: assert {} == {'2026-05': Decimal('60.00')}
E         Right contains 1 more item:
E         {'2026-05': Decimal('60.00')}
E         Use -v to get more diff
```

and for two rows whose due dates were rolled to the same month but which cover
May and June:

```
E       AssertionError: assert {} == {'2026-05': Decimal('50.00'), '2026-06': Decimal('50.00')}
```

Intended behaviour is that the stored covered month wins and produces key
`"2026-05"` regardless of `due_date`. The date-fallback branch was written for
`covered_month is None` (legacy rows) and never handles a populated `DateField`.

Suggested fix direction (for the implementer, not applied): normalise the stored
value before matching — `covered_month.strftime("%Y-%m")` for a `date`/`datetime`,
otherwise the trimmed string — and keep the due-month fallback only for
`None`/blank. A regression test that cannot run here should be added at
combination time (see GAP-1).

### DOC-1 (documentation, low) — wrong frozen digest recorded

`IMPLEMENTATION.md` line 97–98 reports the acceptance test digest as
`553a406b…`, which is not the file's digest and not the value in ACCEPTANCE.md.
Actual: `c0d3f682…` (matches ACCEPTANCE.md). No evidence the frozen input was
altered.

### DOC-2 (documentation, low) — claimed pre-existing lint failure does not reproduce

`IMPLEMENTATION.md` §Notes claims repository-root `ruff check .` reports "one
pre-existing `F401` (`pathlib.Path` imported but unused)" inside
`tests/acceptance/w2_native/test_native_issuance.py`. That import does not exist
in the file and `ruff check .` is clean. The note appears to describe an earlier
local state, not the frozen file.

### OBS-1 (review gap, not proven either way) — evidence immutability is conventional, not enforced

`NativeInvoiceDocument` has no `save()`/`delete()` guard, no DB trigger and no
update-blocking field; immutability rests on the read-only admin and on the
service being the only writer. ACCEPTANCE.md §"Protected inputs and limits"
already lists "all immutable-field mutation paths" as needing independent
review. The automated suite proves only that later party edits do not change the
served bytes. Criterion 3 passes as specified; treat "row is immutable" as an
unverified property.

### OBS-2 (design observation) — ambiguity is silent

`_materialized_obligations` returns `{}` (not `None`) when every row is
excluded/ambiguous, so the derivation fallback is skipped by design. Combined
with BUG-1 this converts a data-shape error into "no billable months" instead of
a loud failure. A distinct sentinel or a raised error would fail closed louder.

### GAP-1 (coverage, must close at combination) — no test for a stored covered month differing from the due month

`tests/billing/test_native_issuance.py::test_materialized_obligations_use_stored_amount_and_due_month`
only exercises rows without `covered_month` and asserts the due-month key. No
test asserts that a stored `covered_month` that differs from `due_date`
(e.g. due 2026-09-20, covered 2026-05) wins. That test cannot pass in this
standalone schema, so it must land together with the 0016 combination — together
with the BUG-1 fix, otherwise it will go red in the owner's tree.

## Criterion 10 — migration lineage and scope (review gate, partly executed)

* Worktree state: `apps/billing/migrations/` ends at
  `0017_native_issuance.py`, depending on
  `0015_billingrecord_scheduled_installment_count`; `0016` is absent, matching
  BRIEF.md. 0017 only creates `NativeInvoiceSequence` and
  `NativeInvoiceDocument`; it does **not** re-add
  `BillingInvoice.covered_month`, so it does not duplicate the owner's field.
* Owner WIP inspected read-only at
  `/data/applications/home/linards/projects/fk-cesis-mms`: `0016` adds
  `BillingInvoice.covered_month = models.DateField(null=True, blank=True)` plus
  a backfill from `due_date`, and `apps/billing/services.py:911` writes it. That
  confirms the field is a `DateField` and that BUG-1 is real.
* Neither checkout was modified; the primary tree was only read.
* `apps/core/migrations/0014_native_invoice_audit_events.py` only extends the
  `AuditEvent.action` choices with `native_invoice_issued` /
  `native_invoice_downloaded`.
* Scope grep: `apps/billing` contains no `requests`, `async_task`, `send_mail`,
  `EmailMessage`, `get_connection`, `invoice_platform` or `smtp` reference.
  `NATIVE_INVOICE_SERIES` defaults to empty (`fk_cesis_mms/settings.py:249`,
  `.env.example:16`) and this worktree has no `.env`, so issuance is off by
  default. No delivery, deployment, provider-retirement, payment or portal code
  was added by this slice.
* `fk_cesis_mms/urls.py:12` mounts `apps.billing.urls` at the root ahead of the
  registrations include; the billing routes all live under
  `native/invoices/…`, so no other route is shadowed (whole-suite run green).

### Combination rehearsal performed in `/tmp` (not a merge)

To exercise the documented resolution without touching either tree I copied the
worktree to `/tmp/opencode/w2-combined` (excluding `.git`, `.venv`, caches,
`staticfiles`), copied the owner's `0016_billinginvoice_covered_month.py` in, and
changed the 0017 dependency to `0016`.

1. Only the migration file + dependency change:

```
Migrations for 'billing':
  apps/billing/migrations/0018_remove_billinginvoice_covered_month.py
    - Remove field covered_month from billinginvoice

Exit code: 1
```

This is expected and not a defect: the owner's WIP also adds the model field, so
the migration file alone makes Django want to drop it. It does show that the
documented one-line resolution is incomplete as written — the model field (and
the `services.py` writer) must come along.

2. With the owner's model field added to `apps/billing/models.py` as well:

```
uv run --no-sync … python manage.py makemigrations --check --dry-run
→ No changes detected

uv run --no-sync … pytest -q tests/acceptance/w2_native tests/billing
→ 428 passed, 69 warnings in 57.73s
```

So the combined migration lineage itself is sound and all frozen acceptance
tests plus the billing developer tests stay green on the 0016 schema. Only the
runtime selection bug BUG-1 remains.

3. Sandbox-only probes (files live only in `/tmp/opencode/w2-combined/tests/billing/`,
never in the repository):

```
uv run --no-sync … pytest -q tests/billing/test_zz_combined_covered_month_probe.py
→ 3 failed, 1 warning in 3.80s
```

with the verbatim failure text quoted under BUG-1, and

```
uv run --no-sync … pytest -q -s tests/billing/test_zz_probe_diagnostics.py
→ 1 passed  (prints the diagnostic lines quoted under BUG-1)
```

## Limits of this report

* Passing tests are not legal approval, accounting approval, production
  activation approval, or proof of revision-3 layout equivalence. The manual
  visual comparison required by criterion 9 was not performed.
* Not executed: browser interaction beyond `--dump-dom` (no clicking, no signing
  flow), physical mobile, non-Chromium browsers, live provider or mail
  behaviour, deployment, tunnel, or the owner's WIP tree.
* Criterion 10 remains a review gate with owner coordination; my rehearsal is
  evidence, not a merge decision.

---

# Re-verification at candidate `7296fcd` (2026-12-13, second round)

Candidate under test: `7296fcd15be42d95b060dd9467325bc95db1952e` — *"fix(billing):
normalize covered month and preserve issued evidence access"* — currently `HEAD`
of `w2-native-issuance`. Working tree clean except this untracked report.
`DATABASE_URL` supplied for this round is the disposable
`postgresql://w2_test:…@127.0.0.1:32769/w2_combined_check` (PostgreSQL 18.6,
role `w2_test` superuser + `CREATEDB`); `TIME_ZONE=Europe/Riga` inherited. The
named base database does not exist, which is irrelevant to pytest (Django
creates and drops `test_w2_combined_check`); it only makes `manage.py` print a
benign `RuntimeWarning` about its consistency check. No base DB was created.

Runner: same `uv run --no-sync --python <primary .venv>/bin/python <cmd>` form
described above (env-prefix form unavailable in my sandbox).

## Combined-schema rehearsal, rebuilt from the repaired HEAD

`/tmp/opencode/w2-combined` was deleted and recreated from the current worktree
(excluding `.git`, `.venv`, caches, `staticfiles`, this report), then:

* owner migration `0016_billinginvoice_covered_month.py` copied in verbatim from
  the read-only primary checkout (owner's `DateField`, owner's backfill);
* `0017_native_issuance.py` dependency changed from `0015` to
  `0016_billinginvoice_covered_month` (the documented resolution);
* owner's model declaration `covered_month = models.DateField(null=True,
  blank=True)` added to the copy's `BillingInvoice` so the copy mirrors the full
  WIP rather than a migration-only fragment.

### No model/migration drift

```
uv run --no-sync … python manage.py makemigrations --check --dry-run
→ No changes detected
```

(with the benign `RuntimeWarning` about the absent base database shown above).
The repaired `0017` (`guardian_name` as `TextField`) matches the repaired model,
so the widened evidence column does not introduce drift either.

### The three previously failing covered-month probes

Probe files were rewritten into the fresh copy (identical assertions to the ones
that produced the original failures; sandbox only, never in the repository):

```
uv run --no-sync … pytest -q -s tests/billing/test_zz_combined_covered_month_probe.py \
                          tests/billing/test_zz_probe_diagnostics.py
→ 4 passed, 1 warning in 3.50s
```

Diagnostic output, verbatim:

```
stored covered_month repr: datetime.date(2026, 5, 1) date
str(stored): '2026-05-01'
_covered_month(row): '2026-05'
MONTH_PATTERN.match(normalized): True
_materialized_obligations: {'2026-05': Decimal('60.00')}
installment_obligations: {'2026-05': Decimal('60.00')}
```

The original failure text (`assert {} == {'2026-05': Decimal('60.00')}`) no
longer reproduces. The three covered assertions are now:

* stored May coverage with a June due month → key `2026-05`, amount `60.00`,
  selected due date `2026-05-10`, and `2026-09` rejected;
* two rows rolled to one due date but covering May and June → both keys present;
* remote and cancelled rows still excluded while a genuine `0.00` row stays
  eligible (`{'2026-08': Decimal('0.00')}`).

### Combined-schema regression sweep

```
uv run --no-sync … pytest -q tests/acceptance/w2_native tests/billing
→ 437 passed, 71 warnings in 59.07s
```

(13 frozen native acceptance tests, the whole `tests/billing` package including
the 49 native developer tests, plus the 4 sandbox probes.)

## Standalone repaired HEAD (`7296fcd`), disposable PostgreSQL

```
uv run --no-sync … pytest -q tests/billing/test_native_issuance.py
→ 49 passed, 15 warnings in 16.07s
```

(was 42 before the fix; the 7 new regressions are present and green.)

```
uv run --no-sync … pytest -q tests/acceptance/w2_native
→ 13 passed, 14 warnings in 16.40s
```

```
uv run --no-sync … pytest -q tests/billing/test_native_issuance.py tests/acceptance/w2_native
→ 62 passed, 28 warnings in 29.08s
```

```
uv run --no-sync … python manage.py makemigrations --check --dry-run
→ No changes detected
```

Frozen inputs re-digested, unchanged from round one:

```
tests/acceptance/w2_native/test_native_issuance.py
  c0d3f68236b04077aa0cc1d38f2135b3d2049f2222b4d6a43a7e24ed5f7d87ce  (== ACCEPTANCE.md line 32)
ACCEPTANCE.md
  d9697283a05d78cbc2c592817dd05942a75694e09e4c345027c3420ee93ad79e
tests/acceptance/w2_example/conftest.py
  4722558e6bf48f9011b182b034429e48645fb3bc1803f78e0bcde2abcbb21428
tests/acceptance/w2_example/test_example_invoice.py
  9c857f2228990fb358c69f72c3ed5b1411e926685a123b5c2f94be38fd785401
git diff HEAD -- tests/acceptance ACCEPTANCE.md BRIEF.md → (empty)
```

No full-suite run was performed this round (deliberately out of scope).

## Finding disposition at `7296fcd`

| ID | Disposition | Evidence |
| --- | --- | --- |
| BUG-1 blocking, date-typed `covered_month` discarded | **FIXED — closed.** `_covered_month()` normalises a `date` to `YYYY-MM` and keeps the due-month fallback only for absent/`None`/empty values. | Probe output above; 4 probes green on the owner's `DateField` schema; combined `437 passed`; no drift. |
| DOC-1 wrong frozen digest in IMPLEMENTATION.md | **FIXED — closed.** Report now cites `c0d3f682…`, which matches the file and ACCEPTANCE.md. | `IMPLEMENTATION.md:141`. |
| DOC-2 claim of a pre-existing `F401` in the frozen acceptance file | **FIXED — closed.** Report now states repo-root `ruff check .` is clean and explains the earlier state. | `IMPLEMENTATION.md:210`. |
| GAP-1 no test where stored coverage differs from the due month | **FIXED — closed.** `test_materialized_date_covered_month_normalizes_before_due_month` uses stub invoice rows, so it runs in the standalone schema (no skip needed) and asserts May coverage over a June due month, plus `None`/empty fallback and remote filtering. My DB-level probes remain the independent corroboration on the real `DateField`. | new test, green in the 49. |
| OBS-1 evidence immutability is conventional, not enforced | **Open, unchanged (review item).** Still no ORM `save`/`delete` guard or DB constraint preventing mutation of issued rows; the admin was hardened for reachability, not immutability. Not contradicted by the fix. | model has no immutability guard. |
| OBS-2 ambiguity is silent (`{}` instead of an error) | **Open, unchanged by design.** `_materialized_obligations` still returns `{}` when every row is excluded, so derivation is skipped. With BUG-1 gone this no longer hides a data-shape error, but it still reports "no pending months" rather than a loud failure. | `native_issuance.py` return path. |

Additional observation from this round (no action requested): the fix moved the
series gate inside `issue_native_invoice`, closing a direct-caller bypass; and
`guardian_name` is now `TextField` in both model and shipped `0017`, so long
combined guardian display names cannot overflow. Both are covered by new
developer tests (`test_service_enforces_the_configured_test_series`,
`test_evidence_accepts_a_long_guardian_display_name`).

No product code, migration, acceptance input, primary-checkout file or `dev`
branch was modified in this round. Only this report is added.

---

# Integration recheck at task commit `53fac39` (2026-12-13, third round)

Task commit: `53fac39f5a3a4e3b5881e30fdac8d786446c08ba` — *"feat(billing):
integrate covered-month schema with native issuance"* — the current `HEAD` of
`w2-native-issuance`. Working tree clean before this report edit. The branch now
carries `apps/billing/migrations/0016_billinginvoice_covered_month.py` and
`0017_native_issuance.py` depending on it; the earlier standalone `0015`
baseline no longer exists on this branch.

Contract was re-frozen on this branch (`e791bf8 test(billing): freeze W2
integration acceptance`), so the strict/CI surface differs from rounds one and
two: `W2_STRICT_ACCEPTANCE=1`, browser discovery through
`W2_CHROME_HEADLESS_SHELL`, and a new criterion 10
(`-k 'migration_chain or stored_covered_month'`). Suite is now 15 tests.

## Environment for this round

| Item | Value |
| --- | --- |
| Task PostgreSQL | `DATABASE_URL=postgresql://w2_test:…@127.0.0.1:32770/w2_independent` (isolated from the lead's concurrent combined-suite database). Named base database is absent; pytest creates/drops `test_w2_independent`. `manage.py` therefore prints a benign consistency-check `RuntimeWarning`. |
| Timezone | `TIME_ZONE=Europe/Riga` |
| CI-pinned Chromium | `/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell` — *Google Chrome for Testing 159.0.8154.6* |
| Runner | `uv run --env-file /tmp/opencode/w2-ci.env --no-sync --python <primary .venv>/bin/python pytest -q tests/acceptance/w2_native`; the env file supplies `W2_STRICT_ACCEPTANCE=1`, `W2_CHROME_HEADLESS_SHELL` (path above), `PYTHONDONTWRITEBYTECODE=1`, `TIME_ZONE=Europe/Riga`. `--env-file` is used because an `ENV=value …` command prefix is rejected by my sandbox; the child process sees exactly the strict command's environment. |

**Chromium pin resolved, not assumed.** `.github/workflows/ci.yml:89` installs
`npx --yes playwright@1.65.1 install --with-deps chromium-headless-shell`. The
npx cache in this environment holds playwright **1.65.1**, whose `browsers.json`
pins `chromium-headless-shell` revision **1255** (159.0.8154.6). The two builds
in `~/.cache/ms-playwright` are *not* the CI pin — revision 1243 belongs to
playwright 1.63.0 (153.0.8010.12) and revision 1254 to playwright 1.65.0
(158.0.8127.18). The matching revision-1255 build exists only under
`/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/` (and a copy under
`/tmp/opencode/pw-browsers/`), and was selected explicitly. Both binaries were
identified by running `--version`, not by directory name alone.

## Run 1 — committed branch `53fac39`

```
$ uv run --env-file /tmp/opencode/w2-ci.env --no-sync … pytest -q tests/acceptance/w2_native
...............                                                          [100%]
15 passed, 15 warnings in 20.53s
```

**PASS — 15 passed, 0 failed, 0 errors, 0 skipped** (strict mode, real
PostgreSQL, CI-pinned Chromium).

Criterion 10 subset:

```
$ … pytest -q tests/acceptance/w2_native -k "migration_chain or stored_covered_month"
..                                                                       [100%]
2 passed, 13 deselected, 2 warnings in 5.34s
```

Browser criterion, verbose, to prove it executed rather than skipped:

```
$ … pytest -q tests/acceptance/w2_native -k preview_browser_dom -v
collected 15 items / 14 deselected / 1 selected
tests/acceptance/w2_native/test_native_issuance.py .                     [100%]
1 passed, 14 deselected, 2 warnings in 4.13s
```

Migration drift:

```
$ uv run --no-sync … python manage.py makemigrations --check --dry-run
RuntimeWarning: … consistent migration history … database "w2_independent" does not exist
No changes detected
```

**No drift.**

## Run 2 — assembled full WIP combination

Tree: `/tmp/mms-w2-dev.ZaeAMAjs/combined.N80lnB4K` (read/test only; no `.git`;
built by the lead's `build-combined.sh`).

Assembly facts verified independently before running:

| Check | Result |
| --- | --- |
| `.w2-candidate` vs branch `HEAD` | `53fac39f5a3a4e3b5881e30fdac8d786446c08ba` — **match** |
| 66 primary WIP paths present | `wip-paths` lists **66**, all present in the tree |
| `0016_billinginvoice_covered_month.py` | sha256 `30451514549fbb221b8c6900c41b358a9a69c98beb5c63b37e946c5add74569b` — **byte-identical to the owner WIP** in `/data/applications/home/linards/projects/fk-cesis-mms` **and** to the branch copy |
| `0017_native_issuance.py` | sha256 `f1582ed144198fa36da4180fd8112ee380a87fc7ffa19911ae564a686b2495da` — **byte-identical** to the branch; dependency line `("billing", "0016_billinginvoice_covered_month")` |
| `BillingInvoice.covered_month` | owner's `models.DateField(null=True, blank=True)` present |
| Native product code in combination | `native_issuance.py`, `native_views.py`, `billing/urls.py`, both native templates, `core/0014_native_invoice_audit_events.py` and the native developer test are **byte-identical** to the branch |

```
$ uv run --env-file /tmp/opencode/w2-ci.env --no-sync … pytest -q tests/acceptance/w2_native
...............                                                          [100%]
15 passed, 15 warnings in 17.75s

$ … pytest -q tests/acceptance/w2_native -k "migration_chain or stored_covered_month"
2 passed, 13 deselected, 2 warnings in 5.76s

$ uv run --no-sync … python manage.py makemigrations --check --dry-run
No changes detected
```

**PASS — 15 passed, 0 skipped; criterion 10 two passed; no drift** on the full
combination (branch + 66 owner WIP files, same `0016 → 0017` schema).

The full combined suite was **not** rerun: the lead is running it concurrently
against a separate database, per instruction. Only the frozen W2 acceptance and
the migration checks were executed here, sequentially, on my own database.

## Digests at `53fac39` (and in the combination)

```
tests/acceptance/w2_native/test_native_issuance.py
  09403125cc72235661078de287c8194fc064c302fd171f637f3dcf779c1d914e  == ACCEPTANCE.md:36
ACCEPTANCE.md
  9a8bcb7c9848d8ae02232f887fa5dcaf6afc15657faa477052d1bcf5eea25380
tests/acceptance/w2_example/conftest.py
  4722558e6bf48f9011b182b034429e48645fb3bc1803f78e0bcde2abcbb21428  (unchanged since round 1)
tests/acceptance/w2_example/test_example_invoice.py
  9c857f2228990fb358c69f72c3ed5b1411e926685a123b5c2f94be38fd785401  (unchanged since round 1)
tests/acceptance/w2_example/README.md
  ea35ce35a9f021f65c942f1d915a15916c67858fd415f7e2544e7fe75e349599
git diff HEAD -- tests/acceptance ACCEPTANCE.md BRIEF.md → (empty)
```

Every acceptance input is byte-identical between the branch and the assembled
combination. `w2_example` inputs are unchanged from the first round. The
`w2_native` test file and `ACCEPTANCE.md` changed **only** through the lead's
re-freeze commit `e791bf8` (contract extended with strict mode and criterion
10); the current file matches the digest frozen in the current `ACCEPTANCE.md`,
and neither I nor any run in this round modified them.

## Findings

| ID | Status at `53fac39` | Evidence |
| --- | --- | --- |
| BUG-1 date-typed `covered_month` discarded | **Closed, holds through integration.** Repaired normalisation still governs the integrated schema; criterion 10's `stored_covered_month` test passes on the branch **and** in the full combination. | `2 passed` criterion 10 in both trees. |
| DOC-1 / DOC-2 | **Closed** (previous round). | unchanged. |
| GAP-1 stored coverage vs due month untested | **Closed.** Now covered by a frozen acceptance test as well, not only a developer test. | `test_stored_covered_month_and_amount_survive_different_due_month`. |
| OBS-1 evidence immutability conventional, not enforced | **Open, unchanged (review item).** | no ORM guard / DB constraint. |
| OBS-2 silent `{}` instead of a loud failure | **Open, unchanged by design.** | `native_issuance.py` return path. |
| Integration-specific | **No new defect found.** `0016` reaches the branch unmodified, `0017` follows it directly, no duplicate `covered_month` field, no migration drift in either tree, and the combined WIP does not alter native code or frozen inputs. | tables above. |

Not performed in this round, by instruction or out of scope: full combined suite
(lead-owned), primary-checkout edits, provider/network calls, merge, cherry-pick,
push to `dev`, deployment, manual revision-3 visual comparison. Product,
migration and acceptance-input files were not modified; only this report is
appended.
