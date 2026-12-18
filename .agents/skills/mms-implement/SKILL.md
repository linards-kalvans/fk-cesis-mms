---
name: mms-implement
description: Implement a scoped FK Cēsis MMS Django feature or bug fix across services, migrations, background tasks or Latvian UI.
---

# Change the owning domain

Read AGENTS.md at the repository root. Start from the agreed scenario and its regression or acceptance test. Inspect callers and existing changes in the files you own. Coordinate ownership of shared settings, URLs, migrations and templates before parallel edits.

- Follow the route into the domain service. Reuse the mutation path across Hub and admin. Derive action eligibility on the server and check it again on POST. Keep Latvian labels and errors consistent with neighboring screens.
- For a schema change, inspect migration leaves including untracked files. Check existing rows and defaults, plan backfills and test upgrades on a disposable database. Do not edit an already applied migration to conceal drift.
- For financial writes, follow existing lock order, re-read state at confirmation and commit audit evidence with the change. Preserve historical snapshots. Separate matching suggestions from allocation and verified refusal from uncertain delivery.
- For queued work, inspect transaction commit timing and replay safety. Preserve configured provider and TEST boundaries. Keep sensitive content out of task arguments where a record identifier suffices.

Keep unrelated refactors out of the diff. Run the reproducer and related suites. Inspect the final diff for new settings, permissions, migrations and operator steps. Return changed paths, test evidence and residual risks so the lead can integrate and request independent review.
