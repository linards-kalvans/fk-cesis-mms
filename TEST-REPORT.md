# W2 D3 test-delivery verification report

Two rounds are recorded here, in order:

1. **Round 1** — first verification of candidate `f19297a` (kept for history;
   its "Results", digest and inspection sections follow immediately below).
2. **Round 2** — final re-verification of the recipient/origin repair at
   `17f4e2a` (latest task HEAD) and of the combined copy
   `/tmp/mms-w2-delivery.yMDzjynE/combined.Qt7rq5BA`, in the last section of this
   file. **That section is the current evidence.**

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

---

# Round 2 — final recipient/origin repair, 2026-12-13

Re-verification of the recipient-verification and origin-validation repair on the
latest committed task HEAD and on the combined copy. Round 1 evidence above was
committed by the lead at `79cc9cf`; this section is the current evidence.

## Candidate ladder and identity

From `.git/worktrees/w2-invoice-delivery/logs/HEAD`:

| Commit | Subject |
| --- | --- |
| `b574c2f` | test(billing): freeze W2 test-delivery acceptance |
| `f19297a` | feat(billing): deliver native test invoices to parents (round 1) |
| `79cc9cf` | test(billing): record independent test-delivery verification |
| `1c1c67e` | test(billing): cover verified delivery recipient and valid origin |
| `ae20746` | fix(billing): verify delivery recipient and HTTPS origin port |
| `17f4e2a` | fix(billing): reject illegal hostname characters in the delivery origin — **HEAD** |

| Item | Value |
| --- | --- |
| Worktree HEAD | `17f4e2a11e62d23a62dc1cefa9b6ad775d0343f4` |
| Combined tree | `/tmp/mms-w2-delivery.yMDzjynE/combined.Qt7rq5BA` |
| `.w2-candidate` | `17f4e2a11e62d23a62dc1cefa9b6ad775d0343f4` — **matches HEAD** |
| `.w2-overlaps` | `apps/billing/admin.py` (unchanged) |
| Environment | re-probed this round and unchanged from round 1: `W2_STRICT_ACCEPTANCE=1`, PostgreSQL `127.0.0.1:32771/w2_delivery_independent` (role `w2_test`), `Europe/Riga`, Chrome for Testing 159.0.8154.6 (rev 1255) |

## Commands and actual output

Executed separately in each directory (`workdir` set per tool call), all exit `0`.

### Frozen delivery acceptance — branch `17f4e2a`

```
uv run --no-sync pytest -q --disable-warnings -p no:cacheprovider tests/acceptance/w2_delivery
.......                                                                  [100%]
7 passed, 8 warnings in 11.71s
```

### Frozen delivery acceptance — combined `combined.Qt7rq5BA`

```
uv run --no-sync pytest -q --disable-warnings -p no:cacheprovider tests/acceptance/w2_delivery
.......                                                                  [100%]
7 passed, 8 warnings in 11.55s
```

**7 passed, 0 failed, 0 errors, 0 skipped** in both trees.

### Criterion 4 (gate, series, recipient, origin, egress) in isolation

```
# branch
…::test_gate_series_recipient_origin_and_egress      1 passed, 2 warnings in 5.07s
# combined
…::test_gate_series_recipient_origin_and_egress      1 passed, 2 warnings in 5.37s
```

### Delivery developer tests (new recipient/origin coverage) — both trees

```
uv run --no-sync pytest -q --disable-warnings -p no:cacheprovider tests/billing/test_native_delivery.py
..............................................                           [100%]
46 passed, 41 warnings in 28.26s      # branch
46 passed, 41 warnings in 27.99s      # combined
```

### Targeted proof / origin cases — branch

```
uv run --no-sync pytest -q --disable-warnings -p no:cacheprovider tests/billing/test_native_delivery.py \
  -k "recipient_requires_consumed_verification_evidence or consumed_claimed_email_magic_link_is_evidence or invalid_site_url_is_refused_before_side_effects or different_current_address_needs_its_own_proof"
.............                                                            [100%]
13 passed, 33 deselected, 14 warnings in 11.11s
```

13 = 10 malformed-`SITE_URL` parameters + 1 missing/unconsumed-proof case + 1
consumed-magic-link case + 1 address-change case.

### Migration drift — both trees

```
uv run --no-sync python manage.py makemigrations --check --dry-run
No changes detected      # branch
No changes detected      # combined
```

The repair reads existing `EmailVerificationCode` / `MagicLinkToken` rows only, so
it adds no model field and no migration; `billing/0018` remains the head of the
billing migrations.

## Named cases

| Case | Behaviour | Evidence |
| --- | --- | --- |
| **Consumed proof accepted** | `recipient_verified()` (`apps/billing/native_delivery.py:163-189`) accepts a consumed `EmailVerificationCode` (`used_at__isnull=False`) matching the current address, or a consumed account-bound claimed-email `MagicLinkToken` matching the same address. The frozen fixture now performs a real `issue_one_time_code` → `verify_one_time_code` for `synthetic@example.invalid` before delivering (`test_delivery.py:51-60`). | Frozen suite 7 passed (criterion 1 delivers and asserts exactly one message to that address); dev `test_consumed_claimed_email_magic_link_is_evidence` green; 13-case targeted run green. |
| **Missing proof refused** | `recipient_unverified` (422) is raised before the intent row exists. Frozen criterion 4 sets `unverified@example.invalid` (no supporting evidence) and asserts a 4xx plus **no attempt** and **sink not called** (`test_delivery.py:198-203`). Dev additionally refuses a deleted proof, an issued-but-unconsumed code, an account-issued consumed token, a claimed-but-unconsumed token, and a changed address without its own proof (`test_native_delivery.py:372-435`), each asserting `mail.outbox == []`. | criterion 4 `1 passed` in both trees; `test_recipient_requires_consumed_verification_evidence`, `test_different_current_address_needs_its_own_proof` green. |
| **Malformed origin refused** | `site_origin()` (`native_delivery.py:220-259`) runs a full `https` `URLValidator` first (illegal hostname characters, blank port, credentials forms), then rejects nonnumeric/out-of-range ports via `parsed.port`, trailing `:`, whitespace in the host and any path/query/fragment, and rebuilds the origin from the validated host + port (bracketing IPv6). Frozen criterion 4 uses `https://club.example.invalid:abc` and `:65536` and asserts refusal, no attempt, sink not called (`test_delivery.py:192-197`). Dev covers 10 malformed forms including `https://bad|host`, `https://host:`, `:0`, http, a path, and an empty value (`test_native_delivery.py:319-341`). | criterion 4 `1 passed` in both trees; 13-case targeted run green. |
| **Valid origins still work** | `https://localhost` and `https://[::1]:8443` normalise unchanged; a valid `:8443` port is preserved in the single link. | `test_site_origin_keeps_localhost_and_valid_ipv6`, `test_valid_https_port_is_kept_in_the_only_link` green. |

## No external messages

- `settings.EMAIL_BACKEND` is deliberately set to the SMTP backend in the fixture, and criterion 4 monkeypatches `django.core.mail.backends.smtp.EmailBackend.send_messages`, `requests.sessions.Session.request` and `socket.socket.connect` to `pytest.fail` — the suite is green, so none was reached.
- The sink remains the hardwired `locmem` backend; the journey asserts exactly one message, addressed only to `synthetic@example.invalid`, with the canonical PDF and exactly one `https` `SITE_URL` link.
- Every refusal case asserts `mail.outbox == []` (developer tests) or that the sink mock was not called (frozen criterion 4), so refused proofs and origins produce no message at all.

## No acceptance drift

```
1ba16152dcd01fe2bc2da3296492b287076b7f640092b76cebc8de5c3b9f1f9f  tests/acceptance/w2_delivery/test_delivery.py   == ACCEPTANCE.md:34
a814a79e61d01ab29b826af96baece1c37251c30d7d7bb9210dd2e0a12068148  ACCEPTANCE.md
77bddd93edcd2afd1b97943c81e0507ac5de5ad3c814280f0f00a80e399ddef3  BRIEF.md  (unchanged since round 1)
b9ba43a68be5d7fff489d9566629f822cbca9ca190eb06ca5333957fb456004c  apps/billing/native_delivery.py
feb5628e4772157b95b29ec30aabb2b025668e4a794e69c661ae2901af2b0dd3  tests/billing/test_native_delivery.py
```

The same five digests were recomputed in `combined.Qt7rq5BA` and are identical
line-for-line, so branch and combination carry the same frozen test, contract and
repair.

The contract **was re-frozen deliberately** by the lead at `1c1c67e`: the frozen
test digest moved `7ee57f2d…` → `1ba16152…` and `ACCEPTANCE.md` moved `a795dfe2…`
→ `a814a79e…`, with `ACCEPTANCE.md:34` itself now recording `1ba16152…`. The file
on disk matches the value frozen in the current contract, so this is an authorised
re-freeze, not drift. `BRIEF.md` and both earlier W2 acceptance inputs are
byte-identical to round 1 (`09403125…`, `4722558e…`, `9c857f22…`); those suites
were not rerun this round, per instruction not to repeat broad runs.

Change scope is unchanged in kind: `.w2-task-paths` lists 21 paths (the 20 D3
files plus this report), no `apps/accounts`, no `apps/integrations`, no invoice or
payment path, and no provider or SMTP code.

## Findings after the repair

No blocking, major or minor defect found. The repair closes the recipient-proof
and origin-hole the earlier review implied, and it does so without schema change,
without new network surface, and with refusals that precede every side effect
(asserted by "no attempt created" plus "sink not called").

Carry-over observations from round 1, still open and still outside the repair:

1. `reserve_intent()`'s `except IntegrityError` handler still assumes the
   one-to-one document constraint and then calls `.get(document_id=…)`; a
   violation from the in-block audit insert would surface as `DoesNotExist`.
2. `_fresh_document()` still does not catch `DoesNotExist` (500 instead of 404).
3. `record_audit_event` still logs `exc_info=True` on audit-write failure.
4. `reserve_intent()` still refuses an ambient transaction — correct today (no
   `ATOMIC_REQUESTS`), but request-level atomicity would turn every delivery into
   a 409.

Design note (not a defect): verification evidence is bound to the **address**, not
the account — `EmailVerificationCode` has no account FK and `ParentAccount.email`
is unique, which is why `recipient_verified()` scopes by `email__iexact` and
documents that a different current address needs its own proof. That matches the
tested "address change needs new proof" behaviour.

## Limits of round 2

- Only `tests/acceptance/w2_delivery` and `tests/billing/test_native_delivery.py`
  were run, plus the two migration checks. The broad suite, `w2_native` and
  `w2_example` were **not** rerun this round (lead owns the broad rerun); their
  inputs are digest-verified unchanged.
- Browser evidence is still the criterion's own `chrome-headless-shell`
  invocation; no interactive session, physical mobile or non-Chromium browser.
- `git` remains unavailable, so working-tree cleanliness is unverified; no product,
  migration, acceptance or configuration file was edited and this report is the
  only file touched.

## Lead final combined regression, 2026-12-14

The complete suite ran against product commit `17f4e2a` combined with the
64 pending `dev` paths, using disposable PostgreSQL 18 and Chrome Headless
Shell 159.0.8154.6 in strict acceptance mode. The test process exited 0 with
zero failures or skips.

```text
pytest -q --disable-warnings -p no:cacheprovider
4083 passed, 1714 warnings in 479.91s (0:07:59)
```

Ruff and the migration drift check also passed on this combined tree.
The resumed Terra session confirmed the saved D3 acceptance verdict.
