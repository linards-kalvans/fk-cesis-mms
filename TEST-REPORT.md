# W2 D3 test-delivery verification report

Independent verification of the committed W2 D3 candidate against `BRIEF.md` and
`ACCEPTANCE.md`, run on 2026-12-13. Every command below was executed through the
`uv run --no-sync` entry point in this session; the environment (disposable
PostgreSQL, CI-pinned Chromium, strict mode, timezone) was supplied by the
harness, not assembled by me. I changed no product code, no migration and no
frozen acceptance input. The only file written is this report.

An earlier attempt in this session was blocked because command execution was
unavailable; that draft was not kept. All evidence below comes from the runs
recorded here.

## Candidate and identity

| Item | Value |
| --- | --- |
| Worktree | `/data/applications/home/linards/projects/hybrid-harness/worktrees/w2-invoice-delivery` |
| Branch | `hh/w2-invoice-delivery` |
| Base | `621d848801961524e8ccde48d317b5fa489ff882` |
| Candidate (`HEAD`) | `f19297ae87bb6b9331baaf9061ae4dacf59bf25d` — `feat(billing): deliver native test invoices to parents` |
| Acceptance freeze commit | `b574c2f1d36d57d74176a958019483623ba720c9` — `test(billing): freeze W2 test-delivery acceptance` |
| Combination tree | `/tmp/mms-w2-delivery.yMDzjynE/combined.B0BXSOxT` (assembled by `build-combined.sh`; `.w2-candidate` = `f19297a…`, base file = `621d848…`) |
| Overlapping owner WIP path | `apps/billing/admin.py` (from `.w2-overlaps`) |

### Environment actually used

| Item | Value (observed) |
| --- | --- |
| Strict mode | `W2_STRICT_ACCEPTANCE=1` |
| Database | `postgresql` @ `127.0.0.1:32771`, database `w2_delivery_independent`, role `w2_test` (disposable; pytest creates and drops its own `test_…` database) |
| Timezone | `Europe/Riga` |
| Chromium | `/tmp/mms-w2-dev.ZaeAMAjs/ci-browser/chromium_headless_shell-1255/chrome-headless-shell-linux64/chrome-headless-shell` → `Google Chrome for Testing 159.0.8154.6` (the CI pin: playwright 1.65.1 → revision 1255) |
| Interpreter | the project environment resolved by `uv run --no-sync` (no install, no sync) |

Criterion 6 reported `1 passed`, not `1 skipped`, and strict mode turns a
non-PostgreSQL connection into `pytest.fail`, so the concurrency test demonstrably
ran on real PostgreSQL. Criterion 2 executes the browser binary with
`check=True`, so the Chromium build above was actually launched.

## Results

All commands exit `0`.

### Branch `f19297a` — delivery suite (criterion 7, delivery slice)

```
uv run --no-sync pytest -q --disable-warnings -p no:cacheprovider tests/acceptance/w2_delivery
.......                                                                  [100%]
7 passed, 8 warnings in 11.74s
```

**PASS — 7 passed, 0 failed, 0 errors, 0 skipped.**

### Branch `f19297a` — per-criterion isolation

`ACCEPTANCE.md` §1–§6 name `-k` selections; I ran the exact node ids instead, which
is at least as strict.

| # | Command (node id) | Output | Expected |
| --- | --- | --- | --- |
| 1 | `…::test_journey_attachment_portal_and_audit` | `1 passed, 2 warnings in 5.68s` | 1 passed |
| 2 | `…::test_admin_form_browser_csrf_and_permission` | `1 passed, 2 warnings in 5.56s` | 1 passed |
| 3 | `…::test_owner_checked_on_every_request_and_hash` | `1 passed, 2 warnings in 5.28s` | 1 passed |
| 4 | `…::test_gate_series_recipient_origin_and_egress` | `1 passed, 2 warnings in 5.21s` | 1 passed |
| 5 | `…::test_failure_and_unknown_are_durable_and_not_retried` | `2 passed, 3 warnings in 6.15s` | 2 passed |
| 6 | `…::test_repeated_and_concurrent_confirmation_postgresql` | `1 passed, 2 warnings in 4.98s` | 1 passed |

### Branch `f19297a` — existing W2 acceptance kept passing (criterion 7)

```
uv run --no-sync pytest -q --disable-warnings -p no:cacheprovider tests/acceptance/w2_native tests/acceptance/w2_example
....................................                                     [100%]
36 passed, 15 warnings in 42.18s
```

**PASS** — 15 native issuance + 21 approved-sample tests, zero failures or skips.
The earlier W2 directories are untouched and still green on this candidate.

### Branch `f19297a` — migration drift

```
uv run --no-sync python manage.py makemigrations --check --dry-run
No changes detected
```

**No drift.** `0018_alter_nativeinvoicedocument_options_and_more` matches the
model (attempt table, `deliver_native_invoice` permission) and
`core/0015_alter_auditevent_action` matches the two new audit action choices.

### Combined tree `combined.B0BXSOxT` — focused delivery

```
uv run --no-sync pytest -q --disable-warnings -p no:cacheprovider tests/acceptance/w2_delivery
.......                                                                  [100%]
7 passed, 8 warnings in 11.65s
```

**PASS** on the full owner-WIP combination (branch + owner `dev` WIP, with
`apps/billing/admin.py` merged).

### Combined tree — migration drift

```
uv run --no-sync python manage.py makemigrations --check --dry-run
No changes detected
```

**No drift** across the combined schema (owner `0016_billinginvoice_covered_month`
→ `0017_native_issuance` → `0018`).

Per instruction, the full combined suite was **not** rerun: the lead owns it and
is running it concurrently against a separate database. Only the frozen delivery
suite and the migration checks were executed here, sequentially, on my own
database (`w2_delivery_independent`).

## Frozen-input integrity

```
7ee57f2d985e59c7276fe49fbac496447fb0bf73d1340e5288f18427fa75e1a1  tests/acceptance/w2_delivery/test_delivery.py
a795dfe20744799899fd0b922fc2398ada1bcc36ecb27e0dfbbe76f68af3fa4d  ACCEPTANCE.md
77bddd93edcd2afd1b97943c81e0507ac5de5ad3c814280f0f00a80e399ddef3  BRIEF.md
09403125cc72235661078de287c8194fc064c302fd171f637f3dcf779c1d914e  tests/acceptance/w2_native/test_native_issuance.py
4722558e6bf48f9011b182b034429e48645fb3bc1803f78e0bcde2abcbb21428  tests/acceptance/w2_example/conftest.py
9c857f2228990fb358c69f72c3ed5b1411e926685a123b5c2f94be38fd785401  tests/acceptance/w2_example/test_example_invoice.py
```

- The delivery test digest **equals the value frozen in `ACCEPTANCE.md` line 34**
  (`7ee57f2d…`) — the acceptance input is byte-identical to what the lead froze.
- The same six digests were recomputed inside
  `/tmp/mms-w2-delivery.yMDzjynE/combined.B0BXSOxT` and are **identical
  line-for-line** to the branch values, so the assembled combination carries the
  same frozen inputs (including the unchanged `w2_example` files from the first
  W2 slice).

## Inspection supplement (ACCEPTANCE §4 non-executable items, §7 copy/scope)

Read-only inspection, not a substitute for the green runs above.

| Item | Result |
| --- | --- |
| Default state | `NATIVE_INVOICE_TEST_DELIVERY_ENABLED` parses env with default `"false"` (`fk_cesis_mms/settings.py:255-258`); `.env.example:20` ships `false`; `delivery_enabled()` fails closed and the view raises `Http404` before any read or write. |
| Sink call sites | Exactly one: `native_delivery.py:379` inside `deliver()`. `send_test_message` (`:241-254`) instantiates `django.core.mail.backends.locmem.EmailBackend` directly and ignores `EMAIL_BACKEND`; returns `1`/`0`/raises. |
| Network fallback | No `requests`, `httpx`, `urlopen`, `smtplib` or `get_connection` (mail) reference in `native_delivery.py`; the only `get_connection` is Django's DB connection in the ambient-transaction guard (`:316`). Gate test monkeypatches SMTP backend, `requests` and `socket.connect` to `pytest.fail` and passed. |
| Automatic retry | None. No queue/scheduler/celery import; `deliver()` returns early when the reservation is not newly created, and `failed`/`unknown` are terminal (`_settle`). |
| Durable intent before the sink | `reserve_intent()` refuses an enclosing transaction, commits the `pending` attempt **and** its redacted `native_invoice_delivery` audit in one `atomic(durable=True)` block, then the sink runs outside the transaction and without locks. Criterion 5's sink asserts the attempt row already exists when it is invoked. |
| Recipient derivation | `recipient_for()` reads `document.billing_record.member.guardian.parent_account`, requires an active account and an address under `.invalid`; the POST body is never read, so the forged `recipient`/`origin`/`url` fields in criterion 4 are inert (asserted). |
| Invalid `SITE_URL` | `site_origin()` requires a bare `https` origin (no credentials, query, fragment or path) and is called for every link; failure raises `DeliveryRejected` before the intent exists. |
| Unverified/inactive parents | `ParentAccount` has no separate verification flag — accounts are only created after email-code verification — so the closed surface is: no linked account, inactive account, or a non-`.invalid` address. All three refuse before side effects (criterion 4 covers inactive/non-synthetic inspection paths; criterion 3 covers live reassignment and tamper). |
| Distinct capability | `billing.deliver_native_invoice` is checked in the view *and* re-checked inside `deliver()`; ordinary `view_nativeinvoicedocument` is insufficient (criterion 2 denies with a valid CSRF token and creates no attempt). |
| Admin link gating | `templates/admin/billing/billingrecord/change_form.html:13` renders the per-invoice link only when `native_delivery_allowed` (gate **and** delivery capability), set in `apps/billing/admin.py:217-222`. |
| Portal copy | `templates/registrations/parent_portal.html:189` — “Šis ir vietējs sintētisks testa rēķins. Maksājuma statuss nav pārbaudīts.” No payment, paid/overdue or dunning inference in that block; the delivery page repeats “nav apstiprinājums par reālu piegādi”. |
| Audit redaction | `native_invoice_delivery` metadata = `series`, `number`, `covered_month`, `outcome`; `native_invoice_access` uses `actor_label="parent-account:<pk>"` and the same three fields. Criterion 1 asserts the recipient address, both synthetic names and the SITE_URL origin appear in neither the audit rows nor captured logs. |
| Scope of the change | The candidate's changed-path list (`.w2-task-paths`, produced from `git diff --name-only base..candidate`) is 20 files: delivery product code, its two migrations, three templates, two settings/example lines, the frozen test, the developer test, and the four task documents. No `apps/integrations`, `invoice_platform`, invoice/payment service or provider path is touched, so provider behaviour and payment records are structurally unaffected; criterion 1 additionally asserts the record/invoice snapshot is unchanged after delivery. |

## Findings

No blocking, major or minor defect was found by the executed gates. The delivery
suite, the existing W2 acceptance suites and both migration checks are green, and
the frozen inputs are intact in both trees.

Carry-over review observations (static, low, not contradicted by the runs, no
action taken here):

1. `reserve_intent()`'s `except IntegrityError` handler assumes the violation is
   the one-to-one document constraint and then calls
   `NativeInvoiceDeliveryAttempt.objects.get(document_id=…)`. A violation from the
   in-block audit insert would surface as `DoesNotExist` instead of a controlled
   `DeliveryRejected`. The concurrency test exercises only the intended race.
2. `_fresh_document()` does not catch `DoesNotExist`, so a document deleted between
   URL resolution and reservation would be a 500 rather than a 404.
3. `record_audit_event` logs `exc_info=True` when the audit write fails. Audit
   *rows* are redacted as required; a failing insert can still print DB exception
   context into logs. Synthetic data only.
4. `reserve_intent()` refuses an ambient transaction. Correct today (no
   `ATOMIC_REQUESTS` in settings) and required by the durability contract, but it
   becomes a hard 409 for every delivery if request-level atomicity is ever enabled.

## Limits of this report

- Passing tests are not accountant approval of real delivery, production
  activation, deployment, provider or SMTP authorization. `accepted` here means
  “accepted by the local in-memory sink”, never delivery to a person.
- Browser coverage is the criterion's own `chrome-headless-shell --dump-dom`; no
  interactive/click-through session, no physical mobile, no non-Chromium browser.
- The full combined suite was deliberately not rerun (lead-owned, concurrent,
  separate database). Only the frozen delivery suite plus the two migration checks
  were executed on the combination.
- `git` command execution is unavailable in this session, so working-tree
  cleanliness and `git diff` comparison against `HEAD` were not executed; no
  product, migration, acceptance or configuration file was modified, and this
  report is the only file written. The previous native-issuance test report
  remains available at `621d848`.
