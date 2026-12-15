# W2 D6 independent final acceptance verdict

Candidate: `7e8cf09b6dc639cde80b6632b85907f311749c06` (verified HEAD). This D6 verdict supersedes the D5 root verdict preserved at `ae668e0:VERDICT.md`; `TEST-REPORT.md` is unchanged from `ae668e0`. The existing `D6-TEST-REPORT.md` records an earlier agent’s shell denial, not this run.

Executed from the repository root using the supplied disposable loopback PostgreSQL 18.6 environment file, `W2_STRICT_ACCEPTANCE=1`, and `W2_CHROME_HEADLESS_SHELL=/home/linards/.cache/ms-playwright/chromium_headless_shell-1254/chrome-headless-shell-linux64/chrome-headless-shell`. Criterion 1 independently passed the PostgreSQL environment check. Each command below exited 0; none had failures, errors or skips. Deselections in the targeted `-k` checks are expected. Exact captured output, including warning details, is in `/tmp/d6-accept-output.txt`. Warnings include the missing local `staticfiles/` directory and WeasyPrint HarfBuzz-Subset deprecation.

## 1. PostgreSQL 18 environment — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py::test_environment`

`EXIT 0`; `1 passed, 1 warning in 4.69s`.

## 2. FIN-10 independent reconciliation and read-only evidence — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py::test_baseline_reconciles_export_and_read_only`

`EXIT 0`; `1 passed, 2 warnings in 3.18s`.

## 3. Historical linked reversal — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py::test_historical_reversal_and_period`

`EXIT 0`; `1 passed, 2 warnings in 3.33s`.

## 4. Credit and void preserve original evidence — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py -k 'credit_affects or void_is_linked'`

`EXIT 0`; `2 passed, 18 deselected, 3 warnings in 5.31s`.

## 5. Riga boundaries and exact as-of — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py -k 'late_receipt or riga_event'`

`EXIT 0`; `2 passed, 18 deselected, 3 warnings in 5.11s`.

## 6. Synthetic quarantine separation — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py::test_quarantine_is_separate_synthetic_evidence`

`EXIT 0`; `1 passed, 2 warnings in 3.10s`.

## 7. Authorization and private export — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py::test_authorization_and_private_download`

`EXIT 0`; `1 passed, 2 warnings in 3.11s`.

## 8. Feature gate and report cache — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py::test_feature_gate_and_report_cache`

`EXIT 0`; `1 passed, 2 warnings in 2.92s`.

## 9. Audit failure prevents export — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py::test_audit_failure_never_releases_export`

`EXIT 0`; `1 passed, 2 warnings in 3.04s`.

## 10. Opening and closing reconciliation — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py::test_opening_and_closing_reconcile_from_export`

`EXIT 0`; `1 passed, 2 warnings in 3.32s`.

## 11. Consistent concurrent snapshot — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py::test_snapshot_remains_consistent_when_receipt_commits_mid_report`

`EXIT 0`; `1 passed, 2 warnings in 2.91s`.

## 12. Invalid bounds fail closed — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py::test_invalid_ranges_fail_closed`

`EXIT 0`; `1 passed, 2 warnings in 3.09s`.

## 13. Authenticated real headless Chromium — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py::test_browser_displays_actual_register`

`EXIT 0`; `1 passed, 3 warnings in 3.66s`.

## 14. D5 regression and preserved evidence — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_reconciliation`

`EXIT 0`; `86 passed, 85 warnings in 208.34s (0:03:28)`.

## 15a. Whole D6 acceptance suite — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register`

`EXIT 0`; `20 passed, 20 warnings in 43.54s`.

## 15b. D6 acceptance Ruff — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env ruff check tests/acceptance/w2_register`

`EXIT 0`; `All checks passed!`.

## 16. Audit identity and request redaction — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py::test_export_audit_excludes_actor_and_request_details`

`EXIT 0`; `2 passed, 3 warnings in 4.96s`.

## 17. Explicit start versus Riga as-of — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py::test_explicit_start_checked_against_riga_as_of`

`EXIT 0`; `2 passed, 3 warnings in 4.99s`.

## 18. Omitted date defaults — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/acceptance/w2_register/test_register.py::test_omitted_dates_default_from_riga_as_of`

`EXIT 0`; `1 passed, 2 warnings in 3.02s`.

## year1. Additional gate: omitted start year-1 underflow — PASS

`uv run --env-file /tmp/mms-w2-d6-accept-_f1e35d1.env --python 3.14 pytest -q tests/billing/test_native_financial_register.py::test_derived_start_at_date_min_fails_closed_without_overflow tests/billing/test_native_financial_register.py::test_derived_date_min_cutoff_is_refused_by_both_endpoints_without_audit`

`EXIT 0`; `2 passed, 2 warnings in 0.94s`.

The year-1 regression verifies that a derived `date.min` start fails closed without overflow on both endpoints and without an export audit, while a representable opening boundary remains valid.

This verdict covers the frozen local synthetic TEST acceptance and the additional regression only. Live DEC-6 accountant sign-off remains open. The separately run full repository suite is not claimed here.

OVERALL: PASS
