---
name: mms-review
description: Independently review an MMS change for correctness, privacy, authorization, financial integrity and release risks.
---

# Review the actual candidate

Work read-only unless assigned fixes. Identify the requested baseline and candidate. Inspect staged, unstaged and relevant untracked files for working-tree reviews. For a commit review keep subsequent local edits separate. Read the criteria and inspect implementation and tests independently of the author's summary.

Follow changed data across its relevant boundaries.

- Check object ownership, staff grants, direct requests and alternate admin routes. Look for data in error pages, URLs, caches, audit payloads, task arguments and exports. Check encrypted original expiry and masking where applicable.
- Recompute affected totals, rounding and allocations against issued snapshots and corrections. Trace a duplicate request, concurrent change or interrupted job. Look for stale previews, incorrect lock order, partial writes, missing reversals or accidental retries after an ambiguous provider outcome.
- Check feature defaults, migration behavior on populated tables, mixed old and new records, and any path that could enable real delivery or broaden access.
- Verify that tests would detect the failure. Run targeted isolated checks when useful and permitted and record what was actually executed.

Report concrete findings in order of impact with file and line, triggering conditions, observed or inferred consequence and a suggested regression test. Distinguish blockers from optional improvements. If clear, name what was inspected and remaining gaps. Recheck fixes against the original scenario.
