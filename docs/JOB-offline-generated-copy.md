# JOB — offline staff PDF: generated-copy fallback for signed legacy agreements

## Why

Dev is running the offline posture (`AGREEMENT_PROVIDER_MODE=disabled`,
`AGREEMENT_DOCUMENT_MODE=local`). Six DocuSeal-generated agreement PDFs are
imported into the legacy archive as `unsigned` / `attested_primary_unsigned`
(`docuseal-dev` namespace).

In this club DocuSeal never collected signatures — it only generated the PDF.
Signing happened manually in the Latvian eParaksts portal and those signed PDFs
were never ingested into MMS. Result: 10 of 11 legacy agreements are `signed`
rows, so `resolve_staff_pdf_artifact()` demands a `signed` /
`provider_attested_signed` artifact, finds none, and the staff PDF route returns
404. Only one `sent` row is readable.

The product owner decided: **when no signed artifact exists, staff must still be
able to open the archived generated PDF, clearly labelled as the generated
(unsigned) copy — never as the signed document.**

## Base

Work on top of the `dev` branch. Do **not** base this on `main`: the legacy
archive, local generation and offline mode do not exist there.

The harness provisions the worktree. Do not create one yourself and do not
switch the primary checkout.

## Scope

In scope:

- `apps/agreements/legacy_archive.py` — artifact selection
- `apps/agreements/document_proxy.py` — served response, filename, audit
- `apps/agreements/admin.py` and `templates/admin/agreements/agreement/change_form.html` — staff notice
- `tests/agreements/test_offline_archived_documents.py` (+ related tests if they assert the old behaviour)
- `docs/docuseal-offline-mode.md`, `docs/legacy-agreement-archive.md`

Do not modify: registration/signing flows, provider adapter, local PDF generation,
shadow comparison semantics, models (no migration is expected), or `AGENTS.md`.

There is an **uncommitted, out-of-scope** file in the primary checkout:
`apps/agreements/management/commands/export_legacy_documents.py`. Ignore it. Do
not commit, edit or delete it.

## Requirements

1. **Selection precedence** (only in disabled provider mode, only for legacy
   `document_backend=docuseal` rows with the `docuseal` provider marker):

   | agreement state | first choice | fallback |
   | --- | --- | --- |
   | `signed`, `superseded`, `discontinued` | `signed` / `provider_attested_signed` | `unsigned` / `attested_primary_unsigned`, served as generated copy |
   | `generated`, `sent` | `unsigned` / `attested_primary_unsigned`, not a copy | none |
   | `void` with `signed_at` | same as `signed` | same as `signed` |
   | `void` without `signed_at`, anything else | unavailable | none |

   - Exactly one candidate wins. Zero → 404. More than one (including more than
     one fallback candidate) → 404. Never guess.
   - The signed artifact always wins when it exists; do not label it as a copy.
   - No fallback for local-backend rows, none for the shadow-original route, and
     none in enabled (`docuseal`) provider mode — the provider stream stays the
     only source there.

2. **Make the copy unmistakable.** When the fallback is served:
   - `Content-Disposition` filename gains the ASCII suffix `-genereta-kopija`
     before `.pdf` (no diacritics in filenames);
   - response adds header `X-Agreement-Copy: generated-unsigned`;
   - the audit event records `served_copy: "generated_unsigned"` in metadata
     (still redacted: no filenames, submission IDs, member data or content);
   - the admin change page shows a Latvian notice above the preview iframe, e.g.
     *"Rāda ģenerēto (neparakstīto) līguma kopiju — parakstītais dokuments arhīvā
     nav pieejams."* The notice must be derived from archive state only, with no
     provider call.

3. **API shape.** Keep `resolve_staff_pdf_artifact()` working for existing
   callers and tests. Add a sibling that also reports whether the generated copy
   was served (e.g. `select_staff_pdf_artifact(agreement) -> StaffPdfSelection`
   with `artifact` and `served_copy`), and use it from `document_proxy.py`.

4. No new settings, no migrations, no provider calls in tests.

## Tests (specific assertions, not "write good tests")

Cover in `tests/agreements/test_offline_archived_documents.py`:

- signed row with only an `attested_primary_unsigned` artifact → 200, PDF bytes,
  `X-Agreement-Copy: generated-unsigned`, filename ends `-genereta-kopija.pdf`,
  audit metadata contains `served_copy=generated_unsigned`;
- signed row with both artifacts → 200 serving the **signed** artifact, no
  `X-Agreement-Copy` header, filename unchanged;
- signed row with no artifact → 404; signed row with two unsigned primary
  candidates → 404;
- `sent` row → 200 without the copy header (behaviour unchanged);
- `void` with `signed_at` → fallback works; `void` without `signed_at` → 404;
- local-backend row and the shadow-original route → unaffected;
- enabled provider mode → still proxies the provider, no archive read, no header;
- staff without `agreements.view_legacyagreementartifact` → 403/404 as today.

## Done means

From the job worktree:

```bash
uv run pytest -q tests/agreements tests/integrations
uv run pytest -q -m "not slow"
uv run ruff check .
uv run mypy .
uv run python manage.py makemigrations --check --dry-run
```

All clean, plus a diff that touches only the files listed in Scope. Report the
new/changed tests, the exact selection function, and any place where the policy
was ambiguous — say so rather than inventing behaviour. Do not deploy, do not
push to `main`, do not run anything against the live dev stack.

## Acceptance (the parent will verify)

On dev, `GET /admin/agreements/agreement/1/docuseal-document/` (a `signed`
agreement with only a generated artifact) must return 200 with
`X-Agreement-Copy: generated-unsigned` and the `-genereta-kopija` filename,
while agreement 11 (`sent`) stays unlabelled and a signed agreement that has a
real signed artifact would serve that one.
