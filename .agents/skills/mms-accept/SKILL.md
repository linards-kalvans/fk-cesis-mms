---
name: mms-accept
description: Verify an integrated MMS change, run browser acceptance or prepare and record an owner LAN walkthrough with synthetic data.
---

# Verify the delivered journey

Identify the exact build and any local changes. Read the relevant plan, AGENTS.md verification table and docs/testing.md from the repository root. Map each criterion to a command or an observable user action. Before database checks, verify isolated PostgreSQL, storage and synthetic delivery settings without printing secrets. Avoid connecting a worker to a shared queue.

Run relevant PostgreSQL checks and inspect skips. Look for acceptance files outside pytest discovery. When verifying DEC-6 browser behavior, explicitly run `uv run pytest -q tests/acceptance/dec6_browser.py` with Python Playwright and Chromium available. Check `browser_path()` in `tests/acceptance/w2_native/test_native_issuance.py` for executable selection. A Django client check alone leaves browser behavior unverified.

Use desktop and phone widths, for example 1440 and 390 pixels. Follow actual Latvian navigation, check selected menus and action visibility, submit, reload and verify persistence. Try denied direct requests and invalid submissions and verify no unintended writes. For worklists, put the target beyond page one and combine search, filtering and pagination. For downloads, inspect bytes and contents. For asynchronous actions, verify the final state seen by the user.

For an authorized LAN walkthrough, prepare the isolated TEST instance within the authorized network scope, check reachability as far as the environment permits and give the owner the URL, synthetic starting state, short steps and expected results. Keep credentials private. Record pass, failure or unverified status per criterion, including environment limits. Record owner sign-off only for the scope explicitly accepted. Keep live approval separate.
