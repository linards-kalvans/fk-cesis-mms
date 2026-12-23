---
name: mms-plan
description: Investigate FK Cēsis MMS architecture or feasibility, scope a feature, assess milestone status, choose the next development task or write a fresh-session handoff.
---

# Establish what remains

Keep investigation, planning and handoff requests read-only. Start at the repository root. Read the relevant part of AGENTS.md and the requested brief. For W2, compare the stage table and owner decisions in docs/w2-native-billing-delivery-plan.md with the applicable operations guide, working tree and tests. A dated VERDICT.md can describe a different candidate. Distinguish committed, local-only, tested, owner-accepted and live behavior.

Trace one actual journey from URL through permission, service, stored evidence and visible outcome. Check other entry points such as Django admin, the Hub, a worker or the parent portal for the same operation. Return paths and specific uncovered behavior.

Choose the smallest independently demonstrable outcome. State who can do what, how to observe success, what must remain unchanged on denial or retry, and which decision would alter the design. Reuse recorded decisions. Ask only for unresolved choices that matter.

For a fresh-session prompt, include the objective, scope, exclusions, criteria, constraints, deliverables, the branch and relevant local changes, files to read, first scenario to verify, verification commands and outstanding approvals. Keep it in chat unless a file or plan update was requested. Planning alone grants no permission to implement or release.
