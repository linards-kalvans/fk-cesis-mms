# W2 D4 final acceptance verdict

Candidate: `f6847510726ae19bb6fd454ef80e8634a70db118` (HEAD verified).

Executed sequentially in this worktree against disposable database `d4_final_accept` on PostgreSQL 18.6, with Python 3.14, `W2_STRICT_ACCEPTANCE=1` and `W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell`. The predecessor test report is not evidence for this verdict. All data is synthetic; this verdict does not approve live policy or deployment.

Each command exited 0 with zero skips. Warning details are omitted below; pytest reported WeasyPrint HarfBuzz deprecation and missing staticfiles-directory warnings.

## 1. Credit, replay, immutable original, deletion and redacted audit — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections/test_corrections.py::test_credit_immutable_replay_and_audit
1 passed, 2 warnings in 7.27s
exit status: 0
```

## 2. Evidence and amount boundaries — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections -k 'unverified_payment_evidence or insufficient_credit or synthetic_evidence or credit_amount_invalid or exact_full_credit or stale_evidence'
9 passed, 51 deselected, 10 warnings in 14.46s
exit status: 0
```

## 3. Hub preview in Chromium — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections -k browser_preview
1 passed, 59 deselected, 3 warnings in 5.94s
exit status: 0
```

## 4. Permission, CSRF, reason and TEST gate — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections -k permission_csrf_gate
1 passed, 59 deselected, 2 warnings in 5.42s
exit status: 0
```

## 5. Atomicity and stale preview/selection — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections -k 'confirm_rollback or termination_rejects_stale or forged_cross_record_selection'
3 passed, 57 deselected, 4 warnings in 6.81s
exit status: 0
```

## 6. Void policy — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections -k 'void_'
8 passed, 52 deselected, 9 warnings in 13.50s
exit status: 0
```

## 7. Concurrent credits — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections -k concurrent_credits
1 passed, 59 deselected, 2 warnings in 5.31s
exit status: 0
```

## 8. Competing allocation — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections -k credit_races_allocation
1 passed, 59 deselected, 2 warnings in 5.17s
exit status: 0
```

## 9. FIN-02 A and B — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections -k fin02
3 passed, 57 deselected, 3 warnings in 6.36s
exit status: 0
```

## 10. Derived schedule and legacy boundary — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections/test_native_boundaries.py -k 'derived or termination_selection or legacy_discontinuation'
10 passed, 6 deselected, 11 warnings in 11.73s
exit status: 0
```

## 11. Delivery versus void and actor binding — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections/test_native_boundaries.py -k 'void_delivery or actor_bound or correction_permission'
4 passed, 12 deselected, 5 warnings in 8.88s
exit status: 0
```

## 12. Regression and database gate — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections tests/acceptance/w2_native tests/acceptance/w2_hub tests/acceptance/w2_batch tests/acceptance/w2_delivery tests/acceptance/w2_portal_polish tests/acceptance/w2_recovery
106 passed, 99 warnings in 120.74s (0:02:00)
exit status: 0
```

## Supplemental security boundary — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections/test_security_boundary.py
16 passed, 16 warnings in 19.14s
exit status: 0
```

## Supplemental lifecycle race — PASS

```text
$ uv run --python 3.14 pytest -q tests/acceptance/w2_corrections/test_lifecycle_race.py
2 passed, 3 warnings in 8.30s
exit status: 0
```

OVERALL: PASS
