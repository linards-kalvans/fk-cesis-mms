# W2 example acceptance mapping — contract revision 3

Run: `PYTHONDONTWRITEBYTECODE=1 uv run pytest -q tests/acceptance/w2_example`.

If `uv run` resolves a fresh interpreter that cannot install the pinned wheels
(observed in this worktree on Python 3.15, where `psycopg-binary` has no cp315
wheel), reuse the repository environment instead:
`UV_PROJECT_ENVIRONMENT=<repo>/.venv uv run --no-sync pytest -q tests/acceptance/w2_example`.

The boundary under test is `apps.billing.example_invoice`:
`render_example_invoice(approved_snapshot())` and `render_approved_example()`
both return PDF bytes for the single approved example. This is an acceptance
interface proposal over an offline module, not an existing application API.
Tests never pass invented seller, party or amount values: they use the module's
own `approved_snapshot()`, so a revision-3 field-shape change cannot masquerade
as a content failure.

Revision 3 supersedes revision 2's date, period and VAT presentation and locks
the user-supplied v3 visual reference (club logo and the header/meta/line-item/
totals/payment structure). The locked reference PDF, its HTML source and its
archives are not stored in this repository and are never read at test time; only
the literals in `REFERENCE` are contractual.

## Criterion-to-test mapping

| Contract criterion | Test |
| --- | --- |
| EXAMPLE-01 offline PDF, both public entry points, deterministic fixed clock | `test_renders_offline_pdf_bytes`, `test_snapshot_boundary_and_no_argument_entry_point_agree` |
| EXAMPLE-02 real club seller block, no fictional seller/bank, canonical provenance | `test_seller_header_shows_the_real_club_identity`, `test_no_fictional_seller_or_bank_remains`, `test_club_requisites_match_the_canonical_agreement_template` |
| EXAMPLE-03 fictional guardian/child, parent ID redacted, approved identities only, no reference recipient e-mail | `test_guardian_and_child_are_fictional_and_parent_id_is_redacted`, `test_only_approved_identities_and_accounts_appear` |
| EXAMPLE-04 numeric 20.12.2026 / 10.01.2027, exact `Periods:` line with a non-issued status, January 2027 only, EUR 50.00 | `test_dates_are_numeric_and_due_on_the_tenth`, `test_periods_line_names_january_2027_and_no_other_2027_month`, `test_amount_is_fifty_euro` |
| EXAMPLE-05 locked reference structure: logo as the only image, labelled issuer block, meta block, line table with placeholder code, totals, bank box, payment reference | `test_reference_header_and_meta_block_are_reproduced`, `test_reference_line_item_table_and_notes_are_reproduced`, `test_reference_totals_and_bank_transfer_block_are_reproduced`, `test_payment_reference_names_the_placeholder_number`, `test_club_logo_is_embedded_from_the_approved_asset` |
| EXAMPLE-06 sample marking, non-legal placeholder number, exact PVN line with an unapproved statement, negated legal wording | `test_number_is_a_non_legal_placeholder`, `test_vat_line_is_exact_and_explicitly_unapproved`, `test_every_page_marks_the_document_as_a_non_issued_sample`, `test_imported_legal_validity_wording_is_not_left_unqualified` |
| EXAMPLE-07 no live effects, no persistent artifact, no identifier in logs | every check renders through the guarded `rendered` fixture; `test_render_writes_no_document_artifact`, `test_personal_identifiers_are_not_logged` |

## Locked literals and their codepoints

`REFERENCE` in `conftest.py` holds the only literals revision 3 pins exactly:

- `Periods: 2027-01 (01.01.2027–31.01.2027)` — U+2013 EN DASH in the range;
- `PVN likme: —; PVN summa: 0,00 €` — U+2014 EM DASH as the rate, U+20AC EURO
  SIGN in the Latvian comma amount.

Comparisons compact whitespace (`_compact`), so line wrapping in the PDF cannot
produce a false failure, but a changed dash, label or amount does.

## Verified club details and identity allowlist

`CLUB` in `conftest.py` carries the club's real public requisites. Name,
registration number, street, municipality, postcode, bank, SWIFT/BIC, IBAN and
e-mail are cross-checked at test time against
`templates/agreements/pdf/v1_2026_11.html`
(`test_club_requisites_match_the_canonical_agreement_template`). Web and phone
are verified against the user-supplied Invoice Ninja sample, which is not stored
in this repository and is not read at test time, so the suite stays
reproducible. Everything outside `CLUB` is synthetic.

No real personal name, personal ID, e-mail or customer identifier is stored in
this package, and none is retained as a negative marker. Negative controls are
synthetic sentinels only (the guardian personal-ID sentinel is the example).
`test_only_approved_identities_and_accounts_appear` enforces the allowlist: the
only e-mail permitted is the club e-mail, the only personal-ID-shaped token is
the approved child ID, and no officer or signatory identity may appear. The
locked reference's synthetic recipient e-mail is deliberately not reproduced.

## Sandbox and redaction guards

- pytest-django denies database access (no `django_db` marker anywhere).
- Socket connect/connect_ex, `requests`, Django mail, django-q and every
  Invoice Ninja boundary function fail the test if touched.
- Python `open`, `io.open` and `os.open` writes must stay inside the isolated
  temporary directory; `TMPDIR` and `tempfile.tempdir` point there.
- Logs are captured at DEBUG during the render; child and guardian personal IDs
  must not appear.
- No database, production, customer or personal data is read. The approved
  public club requisites are the only real-world values involved.
- Text and embedded-image inspection use PyMuPDF, as in
  `tests/agreements/test_local_pdf_rendering.py`. The logo is identified by the
  approved asset's own PNG dimensions (read from the in-repo file, never from
  the reference archive), so the check does not embed or copy the image.
- Under the guarded `rendered` fixture, `rendered.images` exposes the embedded
  image sizes on every page; exactly one image is expected and its aspect ratio
  must match the approved asset within 1%.

Limits: the guard covers Python-level opens only. Native-library writes,
subprocess writes, filesystem mutation that never opens a path, and logging
that bypasses Python logging are not intercepted. Independent sandbox and log
review remains necessary. A passing suite is not accountant, legal or tax
approval, and it proves nothing about live issuance.

## Baseline classification (revision 3 tests, revision 2 implementation)

Recorded by the acceptance owner on 2026-12-12 against an unmodified revision-2
candidate (`8b08bef`) in a throwaway copy of the candidate tree:

- PASS (15): offline PDF, entry-point agreement, club identity, fictional seller
  removal, canonical provenance, fictional persons, redaction, identity
  allowlist, amount, totals and bank box, payment reference, placeholder number,
  per-page marking, negated legal wording, no artifact, no logged identifier.
- EXPECTED BEHAVIORAL FAILURE (6), all plain `AssertionError` on rendered
  content — not errors, not collection failures, not skips:
  `test_dates_are_numeric_and_due_on_the_tenth` (long-form dates still used),
  `test_periods_line_names_january_2027_and_no_other_2027_month` (retired
  coverage wording), `test_reference_header_and_meta_block_are_reproduced`
  (labelled issuer block absent), `test_reference_line_item_table_and_notes_are_reproduced`
  (placeholder line code absent), `test_club_logo_is_embedded_from_the_approved_asset`
  (no embedded image), `test_vat_line_is_exact_and_explicitly_unapproved`
  (dash/zero PVN line absent).
- INFRASTRUCTURE BLOCKERS: none. Observed result `15 passed, 6 failed, 0
  errors, 0 skipped` in 11.06 s.

Satisfiability was checked independently with a throwaway candidate layout before
freezing: all 19 extraction-fragile assertions passed, including the exact
`Periods` and PVN literals, the numeric dates, the logo aspect ratio and the
negated legal wording.

`contract.md`, `acceptance.json`, this README (runner instructions),
`conftest.py` (fixtures) and `test_example_invoice.py` are the protected inputs,
together with the `tests/acceptance/w2_example` directory as a whole. Their
`.delivery/w2-example/*-lock.json` digests still describe revision 2; the
delivery lead re-freezes revisions, not the acceptance owner.
