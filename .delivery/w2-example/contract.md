# W2 synthetic invoice example — contract revision 1

Approved by user on 2026-12-11. Produce an offline PDF example for accountant review; it is not an issued invoice, production billing feature, legal sign-off or approval of F0 amendments.

Use exclusively fictional parties, ID-shaped fixture, seller and bank. Fixed Europe/Riga 2026-12-20 clock; coverage January 2027, issue 2026-12-20, due 2027-01-10, EUR 50. Clearly mark synthetic/non-issued, non-legal number and unapproved VAT wording. Include synthetic guardian name, child name and ID, seller, service, coverage, amount and due date; omit guardian ID. Use actual project PDF rendering pattern. No database financial mutations, delivery, outbound network, provider calls, production credentials or real data.

Acceptance owner writes deterministic tests and fixture under `tests/acceptance/w2_example/` and a runner if needed there; protect and freeze the whole directory and this contract plus the acceptance index before implementation. Baseline tests must be observed failing for missing implementation, not for missing infrastructure. Evaluator independently runs acceptance and reviews PDF text, sandbox/side effects and redaction. Code review and mechanical gate remain mandatory for verification. Accounting legal/tax/number decisions and all live issuance are outside the slice.
