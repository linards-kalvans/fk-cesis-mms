# Agreement PDF feasibility checkpoint — 2026-11-18

## Acceptance and scope

User approved revision 2 samples: sans-serif legal text, bold fixed-width fill-in
values, paper/electronic wording variants, unchanged 50 EUR base fee. This is
layout/sample acceptance, not evidence of successful manual eParaksts signing,
security-risk acceptance, deployment, or completed migration.

Authoritative wording source: the configured blank, three-page DocuSeal template,
downloaded read-only as `/tmp/opencode/weasyprint-agreement/source-1.pdf`, SHA-256
`e4df368a38530e96351aec44682c14aa2cce89b7e5deb195d82201cff7d9f72b`.
Approved paper omissions and fixed-width field styling are described in the design;
the original blank PDF itself has not been edited.

All changes this checkpoint are confined to the throwaway spike and documentation.
No application dependency lock/settings/model/service modifications, DB migration,
historical agreement regeneration, live mail, signing submission, deployment,
commit, or push. No Trello mapping exists. Previous subagent authentication blocker
remains unresolved for implementation/code review. A read-only documentation review
did succeed and its source-provenance/version-retention findings were addressed.
The code-reviewer and recovery calls still returned Invalid credential. This is
not independently code-review-approved.

## Security comparison

Used repository `scripts/scan-runtime-image.sh`, pinned Trivy 0.76.1, identical
retained vulnerability DB across all five scans. DB SHA-256:
`2a16239b389bf61a1f7404eb61968d25e5aacfce3791196bdb22aea025259c3d`.
Counts below are package/advisory findings, not unique CVEs or reachability proofs.

| Image | Critical | High | Fixable H/C |
| --- | ---: | ---: | ---: |
| Existing Bookworm application baseline | 2 | 45 | 2 |
| Bookworm + WeasyPrint 68.1 | 3 | 58 | 3 |
| Bookworm + WeasyPrint 70.0 | 3 | 57 | 2 |
| Minimal Trixie baseline (Python + Django + PyMuPDF) | 0 | 53 | 6 |
| Matched minimal Trixie + WeasyPrint 70.0 | 0 | 57 | 6 |

**Every absolute fixable-H/C image gate failed.** Reports completed successfully;
the nonzero exits are vulnerability-gate results, not scanner execution errors.
These are local experiments, not scans proving the deployed environment's state.

The initial spike pin **WeasyPrint 68.1 is not suitable for adoption**: scan reports
`CVE-2026-106443`, HIGH, fixed in 70.0. Upgraded only the experimental renderer to
70.0, adapted its changed fetcher API, rebuilt and rescanned. That finding is absent
from both 70.0 candidates. Reference:
https://avd.aquasec.com/nvd/cve-2026-106443

Bookworm renderer dependencies still introduce **1 critical + 12 high** findings
relative to the recorded application baseline, all without a reported fix. Trixie
does substantially better on the renderer delta: **0 critical + 4 high**, no newly
introduced fixable H/C. All four introduced Trixie findings are `libexpat1`
2.9.0-1~deb13u1, with no reported fixed version:

- CVE-2026-113351
- CVE-2026-115506
- CVE-2026-117610
- CVE-2026-118370

The six fixable Trixie findings are inherited from the minimal baseline: zlib1g
(one), and vendored/system Python tooling findings for msgpack (two), setuptools
(one), urllib3 (two). The minimal image deliberately is not the hardened production
image; these counts cannot be copied into release sign-off. Full production-image
rebuild/scan is still required. No unrelated system/tooling fixes were made here.

Approved trusted templates, escaped text values, explicit bundled assets and
blocked network access limit renderer inputs. They do not establish that Expat
findings are unreachable. Before promotion, assess current advisories, final-image
exposure, available fixes, and any required explicit time-bounded risk acceptance.
Do not turn “no newly fixable findings” into “security passed.”

## Current target smoke and resource boundary

Current project `pyproject.toml` requires Python >=3.14; current Dockerfile defaults
to `python:3.14-slim-trixie`. A separate **minimal**, matched two-stage smoke image
was built from that target, not the full app. Resolved Python base index digest:
`sha256:9aaa474097d094040649f2162a627c0049b408f52138d980916788d80f04802f`.

`spikes/weasyprint-agreement/Dockerfile.trixie-smoke` installs Django 6.0.8 and
PyMuPDF 1.28.2 in both baseline and candidate; candidate adds typography dependencies
and WeasyPrint 70.0. No `.env` or project source is copied into these images.

Both patched Bookworm and Trixie candidates rendered six normal/long/blank,
paper/electronic PDFs: **all three pages**, all 74 expected text-fragment checks
per case, embedded fonts, actual fill-value font checks, unchanged fee, correct
paper/electronic statements, and page-bound checks passed. Each renderer job ran
with network disabled, read-only root, no capabilities, no-new-privileges, a 512 MiB
limit, two CPUs, writable ephemeral font cache, and only explicit input/output mounts.
HTTP, arbitrary local file and data URLs are explicitly rejected before resource
access. The 70.0 fetcher aborts rendering on resource failure instead of allowing
silent missing resources.

Bookworm 70.0 PNG output is **byte-for-byte identical for all 18 pages** to approved
revision 2's 68.1 PNGs (same PyMuPDF rasterizer/font inputs). This comparison does
not imply binary PDF identity. Trixie uses different system font hashes; all text
checks pass and the long-paper final page was visually inspected. Pin/review font
assets in the production implementation to avoid environment-dependent typography.

Trixie 70.0: measured renders **0.3191–0.4960 s**, peak whole-process RSS **189528
KiB**, including extraction/rasterization across 18 renders. Not cold-worker,
incremental memory or concurrent-load evidence.

## Local identities and artifacts

| Local image | Image ID | Size bytes |
| --- | --- | ---: |
| Bookworm baseline | `sha256:0f06e3f4287c5ad2bb5b692e881f6b297b4788700b0457bb746da241a2e2ccdd` | 445989049 |
| Bookworm 68.1 | `sha256:f12ef0c1abf684b15b8d7af807b6eb9f828d6033fe258393fccdf3425793cb3f` | 547831875 |
| Bookworm 70.0 | `sha256:cbb4ee744281d7e89b5f827fccf589134aa01eda25e13e9c809d8f0361920bc8` | 547883823 |
| Minimal Trixie baseline | `sha256:07c4f06e46cc69548bdeb58a678afcc45d2e3d20ce89a5886af90f32926c3154` | 314749591 |
| Minimal Trixie 70.0 | `sha256:f338606230120e0c241c549fdce1d489c8ba4d42cd90691c5c9b44894143baa3` | 420814616 |

Minimal Trixie delta is 106065025 bytes (~101.2 MiB), not optimized or compressed
registry size. Renderer dependency overhead remains meaningful.

Artifacts under `/tmp/opencode/weasyprint-agreement/`:

- `security-baseline/`, `security-candidate/`, `security-candidate70/`
- `security-trixie-baseline/`, `security-trixie-candidate/`
- Each contains scan JSON, summaries, fixable and all H/C reports, scanner/image/DB
  identities. Scan-script temporary image tarballs were removed by its trap.
- `security-delta-68.json`, `security-delta-70.json`, `security-delta-trixie70.json`
- `renderer70-bookworm/`, `renderer70-trixie/`: six PDFs, HTML, 18 PNGs, metrics.
- `revision-2/`: approved original samples for pixel comparison.

Reproduce comparisons with `uv run --no-sync python
spikes/weasyprint-agreement/compare_security.py BASELINE_REPORT_DIR
CANDIDATE_REPORT_DIR OUTPUT_JSON`. It refuses mismatched DB hashes.
Run the existing scan script with a shared cache, updating DB only for the first
scan and `TRIVY_SKIP_DB_UPDATE=true` for subsequent comparison scans.

## Decision and next boundary

Keep the approved layout and proceed with design using **WeasyPrint 70.0**, not
68.1, against the current Trixie target. Rendering feasibility supported; security
clearance is **not** established. Local implementation can be planned/tested, but
promotion requires full final-image gate/risk review, manual signing validation,
independent review, and project delivery checks. Existing DocuSeal remains available
for historical PDFs; no retirement or mass archive operation authorized/executed.
