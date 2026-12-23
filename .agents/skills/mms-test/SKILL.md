---
name: mms-test
description: Reproduce an MMS defect or design and write Django regression, permission, transaction and acceptance tests for a defined behavior.
---

# Make the failure observable

Use the repository root and read tests/conftest.py plus the nearest domain tests. Prefer existing synthetic scenarios and fixtures. The autouse agreement fixture pins DocuSeal, so explicitly select local mode when testing local PDFs. Check docs/testing.md before choosing markers. Keep provider calls fake and private storage isolated.

Turn each agreed outcome into an observable assertion before implementation. Keep criteria stable and explain fixture corrections separately. For reproduction advice alone, give steps without editing.

Select the relevant boundaries.

- For parent access, try the owner, a different verified guardian and an anonymous visitor. Exercise the direct URL as well as visible links.
- For staff actions, separate view, export and mutation rights. Submit valid CSRF when testing authorization so middleware cannot hide an endpoint defect.
- For jobs, distinguish enqueue after commit, job outcome and retry. Synchronous pytest execution can hide transaction ordering.
- For money, assert stored amounts, linked evidence and unchanged balances after duplicate or stale confirmation. Use fixed Europe/Riga dates around month boundaries. Exercise concurrent writers on PostgreSQL with transaction tests and distinct connections.
- For files, read the response body and check format and expected records. Include a sensitive synthetic sentinel to detect unintended disclosure.

Run the smallest relevant node with `uv run pytest -q` and record the reason it fails. Distinguish a missing dependency or faulty fixture from the reported defect. For a test-only assignment return the reproducer, assertions and command to the implementer. After a fix rerun the same case and neighboring regressions.
