"""Throwaway render experiment, not an application service or legal template.

Uses only an explicitly supplied BLANK source PDF. Never imports app settings.
Legal body is mechanically extracted for fidelity, not re-authored here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import resource
import time
from pathlib import Path

import django
import pymupdf
import weasyprint
from django.template import Context, Engine
from weasyprint import HTML
from weasyprint.text.fonts import FontConfiguration
from weasyprint.urls import FatalURLFetchingError, URLFetcher

ROOT = Path(__file__).resolve().parent
WARNING = "TESTA PARAUGS — SINTĒTISKI DATI — NAV PARAKSTĪTS"
GLYPHS = "ĀČĒĢĪĶĻŅŠŪŽ āčēģīķļņšūž"
FIXTURES = {
    "normal": {
        "number": "TEST-2026-001",
        "guardian": "Jānis Pārbaudītājs",
        "guardian_id": "000000-00000",
        "address": "Testa iela 1–2, Cēsis, LV-4101",
        "child": "Mārtiņš Pārbaudītājs",
        "child_id": "000000-00001",
        "birth": "15.06.2015.",
        "email": "paraugs@example.invalid",
        "phone": "+371 00000000",
    },
    "long": {
        "number": "TEST-2026-002",
        "guardian": "Ārija Čiekuriņa-Ģērķe Ļoti-Garš-Uzvārds-Pārbaudītāja",
        "guardian_id": "000000-00000",
        "address": "Sintētisko Pārbaudījumu un Ģimeņu Atbalsta iela 123–456, "
        "Ķūķu ciems, Ļaudonas pagasts, Pārbaudes novads, LV-0000",
        "child": "Šarlote Žanete Ģērķe-Čiekuriņa-Pārbaudītāja",
        "child_id": "000000-00001",
        "birth": "15.06.2015.",
        "email": "garais.sintetiskais.paraugs@example.invalid",
        "phone": "+371 00000000",
    },
}


def norm(text: str) -> str:
    return " ".join(text.split())


def source_parts(source: Path) -> tuple[str, list[dict[str, str]], str]:
    with pymupdf.open(source) as doc:
        raw = "\n".join(page.get_text(sort=True) for page in doc)
    # Source has numbered headings and clauses. Keep order, spelling,
    # duplicate 7.5 and out-of-order 2.2.4/2.2.3 exactly as supplied.
    start = raw.index("1.Līguma priekšmets")
    end = raw.index("8. Pušu rekvizīti:")
    introduction = norm(raw[raw.index("Biedrība"):start])
    sections: list[dict[str, str]] = []
    for line in raw[start:end].splitlines():
        line = line.strip()
        if not line:
            continue
        if re.match(r"^\d+\.\s*[^\d\s]", line):
            sections.append({"kind": "heading", "text": line})
        elif re.match(r"^\d+\.\d+", line):
            sections.append({"kind": "clause", "text": line})
        elif sections:
            sections[-1]["text"] += " " + line
        else:
            raise ValueError("Unrecognized legal-body start")
    assert sum(item["kind"] == "heading" for item in sections) == 7
    return introduction, sections, norm(raw[end:])


def fill_slots(text: str, values: list[str]) -> str:
    slots = list(re.finditer(r"_{3,}", text))
    if len(slots) != len(values):
        raise ValueError(f"Source layout changed: {len(slots)} slots != {len(values)}")
    iterator = iter(values)
    return re.sub(r"_{3,}", lambda _: next(iterator), text)


def fill_parts(text: str, values: list[str]) -> list[dict]:
    """Keep inserted values distinct without marking any input as safe HTML."""
    fill_slots(text, values)  # Validate the source field count first.
    parts = re.split(r"_{3,}", text)
    result = []
    for index, part in enumerate(parts):
        result.append({"text": part, "filled": False})
        if index < len(values):
            result.append({"text": values[index], "filled": True})
    return result


class AssetFetcher(URLFetcher):
    """WeasyPrint 70 fetcher: explicit local assets only, abort on any failure."""

    def __init__(self, allowed: set[str]):
        super().__init__(allowed_protocols={"file"}, allow_redirects=False,
                         fail_on_errors=True)
        self.allowed = frozenset(allowed)

    def fetch(self, url, headers=None):
        if url not in self.allowed:
            raise FatalURLFetchingError("Resource outside explicit asset allowlist")
        return super().fetch(url, headers)


def run(source: Path, output: Path, font_dir: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    intro, sections, source_requisites = source_parts(source)
    engine = Engine(dirs=[str(ROOT)])
    template = engine.get_template("agreement.html")
    fonts = FontConfiguration()
    font_regular = (font_dir / "DejaVuSans.ttf").resolve()
    font_bold = (font_dir / "DejaVuSans-Bold.ttf").resolve()
    font_fill = (font_dir / "DejaVuSansMono-Bold.ttf").resolve()
    font_files = (font_regular, font_bold, font_fill)
    for font in font_files:
        if not font.is_file():
            raise ValueError(f"Missing explicit font: {font.name}")
    logo = ROOT.parents[1] / "static/img/fk-cesis-logo.png"
    allowed = {*(font.as_uri() for font in font_files), logo.as_uri()}

    fetch_asset = AssetFetcher(allowed)
    for forbidden in ("https://example.invalid/font.ttf", "file:///etc/passwd",
                      "data:text/plain,forbidden"):
        try:
            fetch_asset.fetch(forbidden)
        except FatalURLFetchingError:
            pass
        else:
            raise AssertionError("Fetcher accepted a forbidden resource")

    css_text = (ROOT / "print.css").read_text()
    font_css = (
        "@font-face { font-family: Spike; src: url('" + font_regular.as_uri()
        + "'); } @font-face { font-family: Spike; font-weight: bold; src: url('"
        + font_bold.as_uri() + "'); } @font-face { font-family: Fill; font-weight: bold; src: url('"
        + font_fill.as_uri() + "'); }"
    )
    css = weasyprint.CSS(string=font_css + css_text, url_fetcher=fetch_asset,
                        font_config=fonts)
    metrics = []
    for case, signing_path in (
        (case, path) for case in ("normal", "long", "blank")
        for path in ("electronic", "paper")
    ):
        stem = f"{case}-{signing_path}"
        electronic = signing_path == "electronic"
        fixture = FIXTURES.get(case, {key: "________________" for key in FIXTURES["normal"]})
        intro_values = [fixture["guardian"], fixture["guardian_id"], fixture["address"]]
        filled_intro = fill_slots(intro, intro_values)
        intro_parts = fill_parts(intro, intro_values)
        legal: list[dict] = [dict(item) for item in sections]
        # Only clause 1.1 contains variable blanks in numbered legal body.
        child = next(item for item in legal if item["text"].startswith("1.1 "))
        child_values = [fixture["child"], fixture["child_id"], fixture["birth"], fixture["address"]]
        child["parts"] = fill_parts(child["text"], child_values)
        child["text"] = fill_slots(child["text"], child_values)
        if not electronic:
            # User-authorized paper variant: retain the general language sentence,
            # omit electronic-signature/timestamp provisions, invent no new terms.
            signing_clause = next(item for item in legal if item["text"].startswith(
                "7.5. Līgums sagatavots un parakstīts latviešu valodā."
            ))
            signing_clause["text"] = "7.5. Līgums sagatavots un parakstīts latviešu valodā."
        html = template.render(Context({"fixture": fixture, "intro_parts": intro_parts,
                                        "sections": legal, "warning": WARNING,
                                        "glyphs": GLYPHS, "logo": logo.as_uri(),
                                        "electronic": electronic,
                                        "blank": case == "blank"},
                                       use_l10n=False))
        (output / f"{stem}.html").write_text(html)
        timings = []
        for repeat in range(3):
            started = time.perf_counter()
            pdf = HTML(string=html, url_fetcher=fetch_asset).write_pdf(
                stylesheets=[css], font_config=fonts)
            timings.append(round(time.perf_counter() - started, 4))
        (output / f"{stem}.pdf").write_bytes(pdf)
        with pymupdf.open(stream=pdf, filetype="pdf") as document:
            text = norm(" ".join(page.get_text(sort=True) for page in document))
            expected = [filled_intro, *(item["text"] for item in legal), GLYPHS]
            # PDF extraction inserts whitespace after line-ending hyphens.
            # Compare non-whitespace characters, never alter punctuation.
            compact = re.sub(r"\s+", "", text)
            for fragment in expected:
                assert re.sub(r"\s+", "", fragment) in compact, f"Missing text ({case}): {fragment[:100]}"
            assert "\ufffd" not in text
            assert "50.00 EUR mēnesī." in text
            if electronic:
                assert "ŠIS DOKUMENTS IR ELEKTRONISKI PARAKSTĪTS" in text
                assert "Datums skatāms laika zīmogā" in text
                assert "pēdējā parakstītāja" in text
            else:
                assert "Datums:" in text
                assert "laika zīmog" not in text.casefold()
                assert "drošu elektronisko parakstu" not in text.casefold()
                assert "elektroniski parakstīts" not in text.casefold()
            filled_text = " ".join(
                span["text"] for page in document
                for block in page.get_text("dict")["blocks"] if "lines" in block
                for line in block["lines"] for span in line["spans"]
                if "Fill" in span["font"]
            )
            for value in fixture.values():
                assert re.sub(r"\s+", "", value) in re.sub(r"\s+", "", filled_text), (
                    stem, "value not rendered in distinct font", value)
            embedded_fonts = []
            for page_number, page in enumerate(document, 1):
                # Text bbox gate catches off-page text, not all visual overlaps.
                for word in page.get_text("words"):
                    assert page.rect.contains(pymupdf.Rect(word[:4])), (case, page_number, word)
                for font in page.get_fonts(full=True):
                    name, extension, _, data = document.extract_font(font[0])
                    assert data and extension != "n/a", f"Unembedded font {name}"
                    embedded_fonts.append(name)
                page.get_pixmap(matrix=pymupdf.Matrix(1.2, 1.2)).save(
                    output / f"{stem}-page-{page_number}.png")
            assert all(item["text"] for item in legal)
            metrics.append({"case": case, "signing_path": signing_path,
                            "pages": len(document), "bytes": len(pdf),
                            "render_seconds": timings, "fonts": sorted(set(embedded_fonts)),
                            "legal_fragments_verified": len(expected)})
    result = {"python": __import__("sys").version, "django": django.get_version(),
              "weasyprint": weasyprint.__version__, "pymupdf": pymupdf.VersionBind,
              "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
              "source_requisites": source_requisites,
              "font_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                              for p in font_files},
              "peak_process_rss_kib_linux": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
              "metrics": metrics}
    (output / "metrics.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--font-dir", type=Path, default=Path("/usr/share/fonts/truetype/dejavu"))
    args = parser.parse_args()
    run(args.source, args.output, args.font_dir)
