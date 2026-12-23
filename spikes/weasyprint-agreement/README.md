# WeasyPrint agreement rendering spike

**Throwaway feasibility experiment, not production implementation.** No application
routes, settings, services, database rows, project dependency manifests, or signing
flows changed. No historic agreements regenerated; no DocuSeal submission created,
mail sent, deployment, commit, or push performed. Trello tracking not enabled:
global workflow has no opted-in board mapping for this project.

## Current checkpoint — approved layout, renderer upgraded to 70.0

User approved revision 2 layout. This is not manual eParaksts signing evidence.
Subsequent same-DB security comparison found a HIGH advisory in the initial 68.1
pin, fixed in **70.0**. Current source/probe recipes now require 70.0 and use its
fail-closed URLFetcher API. Arbitrary HTTP/local/data resource rejection is checked
in the sample runner. WeasyPrint 70.0 Bookworm renders produced identical PNG bytes
to all 18 approved revision 2 pages. Six samples also passed on a minimal current
Python 3.14.10/Trixie target. No production app image was rebuilt or deployed.

**Security is not cleared:** Bookworm dependency delta introduces unfixed 1C/12H;
minimal Trixie delta introduces unfixed 0C/4H. All absolute image gates still fail
inherited fixable H/C. Full identities, caveats, reproduction/artifacts and next
boundary: `docs/acceptance/2026-11-18-weasyprint-feasibility.md`.
Production design/plan: `docs/superpowers/specs/2026-11-18-local-agreement-pdfs-design.md`
and `docs/superpowers/plans/2026-11-18-local-agreement-pdfs.md`. No production
implementation or retirement operation has started. Earlier timing/scan limitations
below are historical; the linked checkpoint supersedes their unmeasured-security
and unapproved-layout status, not the remaining signing/independent-review gates.

## Approved samples — revision 2 (fixed-width fill-in data)

User requested stronger contrast than the revision 1 serif font. All inserted
values now use **DejaVu Sans Mono Bold** with a monospace fallback; legal body
remains DejaVu Sans. Only the fill-in font changes, not agreement wording, 50 EUR,
signing variants, font sizes, or page spacing. The explicit asset allowlist now
selects `DejaVuSansMono-Bold.ttf` instead of `DejaVuSerif-Bold.ttf`.

Artifacts: `/tmp/opencode/weasyprint-agreement/revision-2/`, same six filenames as
revision 1 below. All six PDFs remain three pages. Existing text, signing-variant,
actual fill-font usage, embedded-font and page-bound checks pass. Representative
normal-paper first page and long-electronic final page were visually inspected.
Render times: 0.3866–0.6897 seconds; PDF sizes: 209599–214503 bytes. Exact results
and font digest are in that directory's `metrics.json`. These are isolated sample
checks, not full application tests or production/legal acceptance.

## Previous samples — revision 1

User-approved sample refinements (not production integration):

- Every inserted field uses **DejaVu Serif Bold**, contrasting with DejaVu Sans
  legal body text. Values remain black for grayscale printing. This covers the
  agreement number, initial guardian/child fields and repeated requisite/signature
  values. Template autoescaping remains enabled; variable values are never safe
  HTML. A third exact font asset is added to the local resource allowlist.
- Two explicit signing variants are produced for normal, long-field and blank
  fixtures: `normal-electronic.pdf`, `normal-paper.pdf`, `long-electronic.pdf`,
  `long-paper.pdf`, `blank-electronic.pdf`, `blank-paper.pdf`.
- Paper removes the electronic-signature declaration and its explanatory test
  footnote, uses an ordinary blank date field instead of the timestamp header,
  and retains only the general Latvian-language sentence in the final 7.5 clause.
  Electronic-signature and last-signer-timestamp sentences are omitted there.
  Signature lines remain, with timestamp-associated asterisks removed for paper.
  No new legal terms are invented. Electronic wording stays as in the source.
- The **50.00 EUR** base fee and reduction/amendment provisions stay unchanged.
  Other source anomalies remain intentionally uncorrected.

Final artifacts are in `/tmp/opencode/weasyprint-agreement/revision-1-final/`.
Use the container command below with that output directory mounted at `/results`
to reproduce current samples. The renderer now requires `DejaVuSerif-Bold.ttf`
alongside the two Sans files in `--font-dir`; existing probe image already supplies
it through `fonts-dejavu-core`. No image rebuild or project dependency change.

All **six PDFs are three pages**. Per-case checks pass for 74 expected body/text
fragments (paper deliberately uses its shortened signing clause), unchanged 50 EUR,
absence of electronic-signature/timestamp statements in paper, presence in the
electronic version, page-bound text, embedded fonts, and actual PDF font use for
every fixture value. Representative first/final page PNGs were inspected, including
long-field signatures. Header/glyph-check spacing was reduced to prevent a lone
diagnostic alphabet spilling onto a fourth page; body size/line height unchanged.

Revision 1 container render times: **0.4056–0.5508 seconds** across 18 renders;
PDF sizes **209631–215040 bytes**; peak process RSS **176836 KiB** including all
rendering/extraction/rasterization in the six-case run. These are not concurrency
or incremental-memory measurements. Exact per-case results and third font digest
are in that directory's `metrics.json`. Earlier numbers below remain historical
evidence for the original single-signing-path samples, not revision 1 results.

Human layout approval and manual eParaksts signing remain pending. No full app
tests run for these isolated sample changes; focused rendering assertions and ruff
are the selected checks. Security/independent-review limitations below still apply.

## Source and boundaries

The actual configured **blank** DocuSeal template was downloaded using the existing
strict-origin `apps.integrations.docuseal.fetch_template_documents()` read-only
function. Source has three pages, SHA-256:
`e4df368a38530e96351aec44682c14aa2cce89b7e5deb195d82201cff7d9f72b`.
The PDF stays outside Git at `/tmp/opencode/weasyprint-agreement/source-1.pdf`.
No populated agreements or real guardian/child data were used.

For this spike, the introduction and clauses 1–7 are mechanically extracted from
the blank PDF, grouped into paragraphs, and rendered by a standalone Django
`Engine`. Only seven blank personal-data slots are replaced. Clause spelling,
punctuation, duplicate 7.5, and source ordering 2.2.4 before 2.2.3 are preserved.
This avoids silently rewriting legal text while evaluating layout. **PDF extraction
is not the proposed production architecture:** production needs a reviewed,
version-controlled HTML legal template instead of this source-PDF dependency.

Section 8 is explicitly reconstructed in `agreement.html` as two columns; controller
inspected its public club details against the source. Automated exact-fragment
comparison covers the introduction and clauses 1–7, not the full two-column section
8. Logo comes from existing `static/img/fk-cesis-logo.png`; header positioning and
typography deliberately differ from the source PDF. Dates are not actual signatures.

All outputs carry prominent TEST / SYNTHETIC / UNSIGNED markings. Sample personal
IDs and phone numbers are deliberately invalid; email uses `example.invalid`.
Generated PDFs are **unsigned originals**, never signed artifacts or billing
authorization. The source's electronic-signature declaration is preserved alongside
an explicit unsigned-test disclaimer, not asserted as true. A production paper
variant needs an approved wording decision; the spike does not revise legal terms.

## Reproduce host render

Requires the blank source PDF and installed DejaVu Sans regular/bold fonts. No
project settings are loaded by the renderer. Dependencies are isolated from the
application environment; top-level versions are pinned, transitive resolution is
not a production lockfile.

```sh
uv run --no-project --with weasyprint==70.0 --with Django==6.0 \
  --with PyMuPDF==1.26.6 python spikes/weasyprint-agreement/render.py \
  --source /tmp/opencode/weasyprint-agreement/source-1.pdf \
  --output /tmp/opencode/weasyprint-agreement/host
```

Outputs: normal / long-field / blank PDF and HTML; one PNG per PDF page; metrics
JSON recording renderer/runtime/font identities, source digest, timings, bytes,
pages, and process RSS. These contain public agreement text plus synthetic data;
do not reuse this output workflow for real identity information.

Rendering only permits two explicit local font URLs and the existing logo.
Unexpected resource URLs are rejected by the custom fetcher, never downloaded.
This is not a general untrusted HTML service or a complete hostile-input sandbox.

## Container experiment

The current repository Dockerfile defaults to Python 3.14 / Debian Trixie. The
available reviewed comparison image is **Python 3.14.10 / Debian Bookworm**;
results below apply to that exact baseline, not to a rebuilt current Trixie image.
No project source, `.env`, credentials, or host OS packages are copied/installed by
the probe build. It extends an existing app image without starting the app.

```sh
docker image inspect fk-cesis-mms:security-py314 --format '{{.Id}} {{.Size}}'
docker build --build-arg BASE_IMAGE=fk-cesis-mms:security-py314 \
  -f spikes/weasyprint-agreement/Dockerfile.probe \
  -t fk-cesis-mms:weasyprint-spike spikes/weasyprint-agreement
mkdir -p /tmp/opencode/weasyprint-agreement/container
docker run --rm --network none --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=128m --cap-drop ALL \
  --security-opt no-new-privileges --memory 512m --cpus 2 \
  --user "$(id -u):$(id -g)" -e HOME=/tmp -e XDG_CACHE_HOME=/tmp/cache \
  -v "$PWD/spikes:/experiment/spikes:ro" \
  -v "$PWD/static/img/fk-cesis-logo.png:/experiment/static/img/fk-cesis-logo.png:ro" \
  -v /tmp/opencode/weasyprint-agreement/source-1.pdf:/source.pdf:ro \
  -v /tmp/opencode/weasyprint-agreement/container:/results \
  --entrypoint /app/.venv/bin/python fk-cesis-mms:weasyprint-spike \
  /experiment/spikes/weasyprint-agreement/render.py \
  --source /source.pdf --output /results
```

Keep the recorded baseline ID unchanged across comparison. The uv executable is a
build-time mount from `ghcr.io/astral-sh/uv:0.9.9`, resolved at build time to
`sha256:f6e3549ed287fee0ddde2460a2a74a2d74366f84b04aaa34c1f19fec40da8652`.
It is not added to the final image. This Dockerfile is not a release-ready,
fully locked production build recipe.

## Observed evidence

Container final rerun: Python 3.14.10, Django 6.0.8, WeasyPrint 68.1, PyMuPDF 1.28.2.
Pango 1.50.12+ds-1; HarfBuzz subset 6.0.0+dfsg-3; DejaVu fonts package 2.37-6
(DejaVu / Bitstream Vera-derived license). Measured runs use the system font
package, not the separate bundled font copies.

| Case | Pages | PDF bytes | Three render times, seconds |
| --- | ---: | ---: | --- |
| Normal | 3 | 209029 | 0.5691 / 0.5287 / 0.3826 |
| Long fields | 3 | 209436 | 0.3825 / 0.3868 / 0.4219 |
| Blank preview | 3 | 208688 | 0.3905 / 0.3954 / 0.4058 |

Peak process RSS: **139640 KiB (~136.4 MiB)** across the whole nine-render process,
including PDF extraction and PNG rasterization. It is not incremental renderer
memory, per-request memory, container cgroup peak, or a concurrency/load benchmark.
Timings exclude Python imports, extraction, and rasterization; first normal sample
includes first-render effects. Warm measurements are not cold-worker start times.

Each case verified **74 text fragments**: introduction, all extracted numbered
headings/clauses, plus complete Latvian upper/lowercase diagnostic alphabet.
Comparison ignores whitespace (PDF extraction inserts whitespace after line-ending
hyphens) but preserves punctuation and characters. Every extracted word bounding
box is inside its page. All output text fonts are embedded. These checks do not
prove absence of all overlap, perfect reading order, PDF/A, PDF/UA, or valid legal
wording. Controller inspected representative first/middle/final page PNGs, including
long fields and final signatures: no visible clipping; both signature blocks fit
together. An initial four-page layout was tightened to three pages without changing
font size (9pt), using smaller paragraph gaps, line height, and page margins.

Image comparison (Docker inspect size, local uncompressed image accounting):

- Baseline: **445989049 bytes**, ID
  `sha256:0f06e3f4287c5ad2bb5b692e881f6b297b4788700b0457bb746da241a2e2ccdd`.
- Candidate: **547831875 bytes**, ID
  `sha256:f12ef0c1abf684b15b8d7af807b6eb9f828d6033fe258393fccdf3425793cb3f`.
- Increase: **101842826 bytes (~97.1 MiB, ~22.8%)**.
- Apt added 18 packages, reported 18.8 MB installed size. uv added 11 Python
  packages. This is intentionally unoptimized; not compressed registry transfer size.
- Python dependencies added: brotli 1.2.1, cssselect2 0.10.1, fonttools 4.68.0,
  pillow 13.0.0, pydyf 0.13.0, pyphen 0.18.1, tinycss2 1.5.1, tinyhtml5 2.1.0,
  weasyprint 68.1, webencodings 0.6.1, zopfli 0.4.3.

First sandbox run emitted Fontconfig cache warnings because the root filesystem was
read-only. Final run sets HOME/XDG_CACHE_HOME to writable ephemeral `/tmp`; warnings
were absent. No host or production services were changed.

Focused checks: all three host and container renders pass; ruff check of render.py
passes; Git whitespace check passes. Full Django test suite intentionally not run:
standalone experimental files only, with no app behavior changes.

## Open checks / recommendation

- **Human layout acceptance and manual eParaksts signing: PENDING.** The samples
  can be signed as tests but must never be used as real agreements.
- **Security vulnerability delta: NOT MEASURED.** Package/image size is not a CVE
  assessment. Baseline and candidate need scans against the same DB before adoption.
- Current Trixie target, Python 3.12, concurrency and cold-worker performance:
  untested. Successful Bookworm/Python 3.14 rendering is not proof of these.
- Source retains 50 EUR, payment by the 10th for the previous month, electronic-only
  wording, and existing numbering anomalies. Review against intended billing/paper
  terms separately; no automatic legal cleanup or plan-data substitution performed.
- Independent review could not be confirmed: software-engineer, recovery, and
  code-reviewer calls returned **Invalid credential** without successful handoffs.
  The software-engineer session nevertheless left partial work: a read-only
  `fetch_template.py` helper, a logo copy in `assets/`, and font copies with license
  in `fonts/`. These were discovered during final ownership inspection and retained;
  measured runs use the controller's renderer and original application logo/system
  fonts, not these copies. Controller implemented and inspected the renderer
  directly; do not call this independently review-approved. Provider credentials
  were not changed or exposed. Subagent failure must not be interpreted as proof
  that no edits occurred.

**Decision:** technical rendering feasibility supported. WeasyPrint remains a good
candidate; approve layout/signing and measure security impact before committing to
production migration. Store issued PDFs immutably; a later signing adapter consumes
those bytes. This experiment is not migration delivery or release sign-off.
