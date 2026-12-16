# W2 D7 local TEST statement import — acceptance verdict

Candidate: `5776b8c8ade8f5c8765c9c33fa537744155f7358`. D6 baseline: `0a9c29f`. Frozen contract: `ACCEPTANCE.md`. Synthetic fixtures only; dedicated disposable PostgreSQL 18.6 and strict headless Chromium, configured through `/tmp/mms-w2-d7-accept-9hb1qdyv.env`.

D6 verdict evidence is preserved in Git at `0a9c29f:VERDICT.md`; `D6-TEST-REPORT.md` remains unchanged. Criterion 29 was run before writing this verdict. Full command output: `tasks/w2-d7-statement-import/logs/accept-followup-5776b8c-results.log` in the hybrid harness. Pytest reported WeasyPrint deprecation and missing staticfiles-directory warnings; no failures, errors or skips.

1. **PASS — PostgreSQL version**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py::test_environment`
   - Exit 0; 1 passed, 1 warning in 4.52s.

2. **PASS — Preview is financially read-only; confirmed €20 is unallocated; replay preserves the same receipt and audit evidence**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py::test_preview_confirm_replay`
   - Exit 0; 1 passed, 2 warnings in 3.02s.

3. **PASS — Manual/import overlap in both orders preserves the original D5 receipt**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py::test_manual_import_both_orders`
   - Exit 0; 1 passed, 2 warnings in 3.09s.

4. **PASS — A changed receipt makes a prior preview stale; tampering is refused**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py -k 'stale_and_manual_overlap or tampered_confirmation'`
   - Exit 0; 2 passed, 28 deselected, 3 warnings in 5.06s.

5. **PASS — Conflict €10 and missing-ID €5 are durable and visible, separate from €29 accepted/unallocated in D6**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py::test_quarantine_register`
   - Exit 0; 1 passed, 2 warnings in 2.99s.

6. **PASS — Missing/mismatched IDs, conflicting duplicates and nonnumeric amount do not create receipts and have actionable quarantine**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py::test_required_identity_conflicts_and_malformed_amount`
   - Exit 0; 1 passed, 2 warnings in 3.03s.

7. **PASS — Wrong namespace/account, malformed/unsafe XML and non-booked status fail without financial writes; mixed accounts fail atomically**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py -k 'rejected_input or mixed_account'`
   - Exit 0; 6 passed, 24 deselected, 7 warnings in 13.20s.

8. **PASS — An ordinary booked debit is ignored when accompanied by a credit and does not enter quarantine**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py::test_irrelevant_booked_debit_is_ignored`
   - Exit 0; 1 passed, 2 warnings in 2.90s.

9. **PASS — Exact matching, paid-invoice exclusion and multiple structured-reference ambiguity do not allocate**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py -k 'exact_reference or fully_paid or ambiguous_multiple'`
   - Exit 0; 3 passed, 27 deselected, 4 warnings in 7.55s.

10. **PASS — FIN-10 import €120, explicit D5 allocation €100, unallocated €20 and separate €5 quarantine reconcile to D6 export; reversal restores €120 unallocated with linked evidence**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py::test_import_allocation_reversal_and_d6_export`
   - Exit 0; 1 passed, 2 warnings in 3.30s.

11. **PASS — Concurrent import/import and manual/import use two PostgreSQL sessions and preserve one receipt**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py -k 'concurrent_confirmations or concurrent_manual'`
   - Exit 0; 2 passed, 28 deselected, 3 warnings in 5.17s.

12. **PASS — Two D5 allocations on an imported receipt contend on the existing PostgreSQL lock, and only one €70 allocation wins**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py::test_imported_receipt_uses_shared_allocation_locks`
   - Exit 0; 1 passed, 2 warnings in 3.54s.

13. **PASS — Failure writing the confirmation audit rolls back the receipt and durable quarantine; a successful retry of the same mixed batch proves both would have been recorded**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py::test_confirm_audit_failure_rolls_back`
   - Exit 0; 1 passed, 2 warnings in 3.01s.

14. **PASS — Gate and permission separation, including synthetic account disclosure only to bank-details staff with no-store**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py -k 'access_and_gate or separate_statement_permissions'`
   - Exit 0; 2 passed, 28 deselected, 3 warnings in 5.21s.

15. **PASS — Size limit, CSRF, ignored unique raw marker absent from configured temporary-upload, private and media files, newly created billing evidence and the current session, plus redacted audit/log/token**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py::test_upload_size_csrf_and_retention`
   - Exit 0; 1 passed, 2 warnings in 3.13s.

16. **PASS — Real Chromium dumps the authenticated preview and its confirmation form**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py::test_browser_preview`
   - Exit 0; 1 passed, 2 warnings in 3.40s.

17. **PASS — Existing D5/D6 semantics**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_reconciliation tests/acceptance/w2_register`
   - Exit 0; 106 passed, 104 warnings in 259.95s (0:04:19).

18. **PASS — Whole D7 suite**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import`
   - Exit 0; 38 passed, 38 warnings in 81.28s (0:01:21).
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 ruff check tests/acceptance/w2_statement_import`
   - Exit 0; All checks passed!

19. **PASS — Quarantine honors recording as-of, an expired preview is refused, and a reversal is never a receipt**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py -k 'quarantine_respects or expired_confirmation or reversal_entry'`
   - Exit 0; 3 passed, 27 deselected, 4 warnings in 7.11s.

20. **PASS — A booked credit with multiple transaction details is durably quarantined outside financial totals**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_statement_import.py::test_multiple_transaction_details_quarantined`
   - Exit 0; 1 passed, 2 warnings in 3.15s.

21. **PASS — Upload authorization and size limits apply before multipart parsing; an authorized upload never uses the temporary-file handler even with global memory spooling enabled; missing CSRF fails for both preview and confirm**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_security_supplement.py::test_upload_boundary_precedes_parsing_and_never_spools`
   - Exit 0; 1 passed, 2 warnings in 3.17s.

22. **PASS — An unsafe purported bank identifier is absent from importer preview, decoded signed token, new quarantine and audit evidence, and importer/viewer quarantine pages**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_security_supplement.py::test_unsafe_identifier_never_disclosed_or_persisted`
   - Exit 0; 1 passed, 2 warnings in 3.06s.

23. **PASS — Hub navigation exposes the import link to each authorized D7 role only while the gate is open**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_security_supplement.py::test_hub_navigation_requires_d7_role_and_open_gate`
   - Exit 0; 1 passed, 2 warnings in 3.19s.

24. **PASS — Supplemental security suite**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_security_supplement.py`
   - Exit 0; 8 passed, 9 warnings in 18.33s.

25. **PASS — Fresh preview and confirmation of an identical file preserve exactly two distinct missing-ID quarantine rows and their D6 count and total; implementation must enforce the deterministic evidence key with a database uniqueness constraint**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_security_supplement.py::test_fresh_replay_preserves_distinct_missing_id_quarantines`
   - Exit 0; 1 passed, 2 warnings in 3.10s.

26. **PASS — A present invalid value date is quarantined with an actionable date reason instead of falling back to the valid booking date**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_security_supplement.py::test_present_invalid_value_date_is_quarantined`
   - Exit 0; 1 passed, 2 warnings in 3.20s.

27. **PASS — With DEBUG enabled, a context failure after successful statement parsing returns a generic private no-store 500 without raw XML or exception markers in the response or logs, and makes no financial writes**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_security_supplement.py::test_debug_downstream_preview_exception_is_private`
   - Exit 0; 1 passed, 2 warnings in 3.00s.

28. **PASS — Equal `fixture:`-prefixed configured and alternate fictional account-like identifiers are quarantined under safe display identities, never shown or persisted as bank details, and never become receipts**
   - Command: `uv run --env-file /tmp/mms-w2-d7-accept-9hb1qdyv.env --python 3.14 pytest -q tests/acceptance/w2_statement_import/test_security_supplement.py::test_fixture_prefixed_bank_identifier_is_quarantined_privately`
   - Exit 0; 2 passed, 3 warnings in 5.38s.

29. **PASS — D6 evidence identity**
   - Command: `git hash-object VERDICT.md D6-TEST-REPORT.md`
   - Exit 0; two expected hashes, in order: `26284a486502b1c5174f1012ccd241887de5d741`, `75ade1e35151d5f3b5cc75fedb15fb11b15c45a4`.

Local TEST acceptance only. An approved representative club export remains a pre-live compatibility gate; live DEC-6 policy, actual data, activation and deployment are outside this verdict.

OVERALL: PASS
