# W2 D6 local TEST financial register and exports

Use committed baseline `ae668e0`, the owner-accepted D5 LAN build. Read `docs/w2-native-billing-delivery-plan.md` (D6 and DEC-6), `docs/w2-invoice-ninja-removal-f0.md` (FIN-09 and FIN-10), `docs/w2-native-corrections-design.md`, and the D5 `VERDICT.md` and `TEST-REPORT.md`.

## Authorized local scope

Draft acceptance criteria and targeted tests for a local, synthetic EUR register and export in the Admin Hub. Use the existing D4 and D5 durable evidence and TEST boundaries. Follow the project harness with acceptance design first and an isolated PostgreSQL and headless-browser check. The owner approved the four local TEST reporting decisions on 2026-12-15. The frozen ACCEPTANCE.md defines the approved local implementation and verification scope. Live DEC-6 accountant sign-off remains open. Preserve the D5 evidence from baseline ae668e0. Use the existing D4 and D5 financial evidence for the register and make no financial mutations through it.

Use the FIN-10 synthetic scenario as a baseline. Staff record €120, allocate €100 and retain €20 unallocated. Independently reconcile the report and export against ledger evidence. Include proposed cases for historical cutoffs, corrections and linked reversals, consistent UI and export totals, and quarantined amounts outside ledger totals using synthetic evidence. Identify how to demonstrate quarantine separation given that D7 statement import is a later slice. Cover server-side staff authorization, audited downloads, redaction of bank and personal data, and private response handling. Keep the report read-only with respect to financial evidence.

## DEC-6 decisions to surface for review

Propose the minimum export format and columns, reporting-period and as-of semantics (including the relevant date or timestamp for each evidence type), quarantine presentation and totals, and report and export capability assignments. Make assumptions explicit. Live reporting and accountant acceptance require the accountant's approval. Statement parsing and matching, real bank data, production actions and legacy provider changes are outside the local brief.
