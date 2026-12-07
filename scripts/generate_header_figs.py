"""Build the README almanac cover, Fig. 1, and navigation badges offline."""
from __future__ import annotations

import argparse
import base64
import json
from functools import lru_cache
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
DIAGRAMS = Path("assets/diagrams")
BADGES = Path("assets/badges")
PAPER, WHITE, INK, NAVY, RED = "#FAF9F5", "#FFFFFF", "#141413", "#0B1973", "#C84B31"
TINT, BORDER, MUTED = "#E6ECF7", "#D8D5CE", "#6B6963"
BADGE_LABELS = {
    "catalog": "LIVE CATALOG",
    "timeline": "RELEASE TIMELINE",
    "pdfs": "PDF ARCHIVE",
    "method": "METHODOLOGY",
}


@lru_cache(maxsize=4)
def load_fonts(root=ROOT):
    return json.loads((root / "assets/fonts/header-glyphs.json").read_text(encoding="utf-8"))


def metrics(rows):
    dates = sorted(row["released_on"][:7].replace("-", ".") for row in rows)
    documented = [row for row in rows if row.get("report")]
    archived = {row["report"]["file"] for row in documented if row["report"].get("file")}
    return (
        ("MODELS", str(len(documented))),
        ("ARCHIVED PDFS", str(len(archived))),
        ("ORGANIZATIONS", str(len({row["org"] for row in rows}))),
        ("COVERAGE", f"{dates[0]}–{dates[-1]}" if dates else "–"),
    )


class Plate:
    def __init__(self, fonts):
        self.fonts, self.elements, self.glyphs = fonts, [], {}

    def add(self, markup):
        self.elements.append(markup)

    def rect(self, x, y, w, h, fill, stroke="none"):
        self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="{stroke}"/>')

    def rule(self, x, y, x2, y2, color=BORDER, *, dash=False):
        extra = ' stroke-dasharray="4 4"' if dash else ""
        self.add(f'<path d="M{x} {y}L{x2} {y2}" stroke="{color}" fill="none"{extra}/>')

    def text(self, *args, **kwargs):
        self.add(self.label(*args, **kwargs))

    def label(self, x, y, label, size=13, *, role="mono", fill=INK, max_width=None, tracking=0):
        font = self.fonts[role]
        name = escape(label, {chr(34): "&quot;"})
        if any(char not in font["paths"] for char in label):
            # Preserve future non-Latin model names without requiring a network font.
            fallback = {"serif": "serif", "sans": "sans-serif", "mono": "monospace"}[role]
            return (f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" '
                    f'font-family="{fallback}">{escape(label)}</text>')
        scale = size / font["units"]
        layout, pen_x = [], 0.0
        for char in label:
            advance, commands = font["paths"][char]
            if commands:
                ref = f"{role}-{ord(char):x}"
                self.glyphs[ref] = commands
                layout.append(f'<use href="#{ref}" x="{pen_x:.2f}"/>')
            pen_x += advance + tracking / scale
        if max_width is not None and pen_x * scale > max_width:
            scale = max_width / pen_x
        return (f'<g aria-label="{name}" fill="{fill}" '
                f'transform="translate({x} {y}) scale({scale:.8f} {-scale:.8f})">{"".join(layout)}</g>')

    def defs(self):
        return "<defs>" + "".join(
            f'<path id="{key}" d="{d}"/>' for key, d in sorted(self.glyphs.items())
        ) + "</defs>"

    def svg(self, w, h, title, desc):
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" '
                f'role="img" aria-labelledby="title desc">\n<title id="title">{escape(title)}</title>'
                f'<desc id="desc">{escape(desc)}</desc>\n{self.defs()}\n' +
                "\n".join(self.elements) + "\n</svg>\n")


def cover(fonts, image, rows):
    p = Plate(fonts)
    p.rect(.5, .5, 1199, 319, PAPER, BORDER)
    p.rect(27.5, 23.5, 371, 273, TINT, BORDER)
    p.rule(286.5, 24, 286.5, 296)
    p.add(f'<image x="39" y="32" width="235" height="254" href="data:image/png;base64,{image}"/>')
    p.text(300, 53, "PLATE 01", 12, fill=NAVY, tracking=.4)
    p.rule(300, 65, 384, 65)
    p.text(300, 91, "NORTHERN", 11, fill=MUTED)
    p.text(300, 108, "CELESTIAL", 11, fill=MUTED)
    p.text(300, 125, "HEMISPHERE", 11, fill=MUTED)
    p.text(300, 250, "DURER", 12, fill=NAVY)
    p.text(300, 269, "NGA 43181", 10, fill=MUTED)
    p.text(300, 285, "1515", 11, fill=MUTED)
    p.rule(421.5, 24, 421.5, 296)
    p.text(447, 49, "LIVING TECHNICAL ALMANAC  /  SCHEDULED EVERY 8H", 13, fill=MUTED, tracking=.4)
    p.text(445, 106, "Awesome LLM", 51, role="serif", max_width=720)
    p.text(445, 163, "Technical Reports", 51, role="serif", max_width=720)
    p.text(448, 198, "Model releases, system cards, and technical reports in one index.",
           17, role="sans", fill=MUTED, max_width=710)
    p.rule(446, 218.5, 1171, 218.5)
    values = metrics(rows)
    for i, (label, value) in enumerate(values):
        x = 448 + i * 181
        if i:
            p.rule(x - 12.5, 232, x - 12.5, 294)
        p.text(x, 246, label, 12, fill=MUTED, tracking=.5)
        p.text(x - 1, 282, value, 33, role="serif", fill=NAVY, max_width=163)
    return p.svg(1200, 320, "Awesome LLM Technical Reports",
                 "Living technical almanac. " + "; ".join(f"{k}: {v}" for k, v in values) + ".")


def overview(fonts):
    p = Plate(fonts)
    p.rect(.5, .5, 1199, 359, PAPER, BORDER)
    p.text(28, 39, "FIG. 1   /   FROM FRAGMENTED RELEASES TO A LIVING ALMANAC", 15, fill=NAVY, tracking=.5)
    p.rule(28, 54.5, 1172, 54.5)
    p.rect(28.5, 74.5, 350, 216, WHITE, BORDER)
    p.rect(398.5, 74.5, 773, 216, WHITE, BORDER)
    p.text(47, 106, "RELEASE SOURCES", 13, fill=MUTED)
    for i, name in enumerate(("Hugging Face", "arXiv", "Vendor blogs", "Ephemeral PDFs")):
        x, y = 47 + (i % 2) * 161, 124 + (i // 2) * 58
        p.rect(x + .5, y + .5, 146, 42, PAPER, BORDER)
        p.text(x + 10, y + 26, name, 14, role="sans")
        p.rule(x + 73, y + 42, x + 73, y + 54, dash=True)
    p.text(47, 264, "Scattered URLs and document formats", 13, fill=RED, role="sans")
    p.text(418, 106, "COLLECTION, VERIFICATION, PUBLICATION", 13, fill=MUTED)
    stages = (
        ("01", "WATCH", ("Hugging Face orgs", "Official vendor feeds", "arXiv sources")),
        ("02", "RESOLVE & VERIFY", ("Match the exact release", "Verify document type", "Pin reviewed sources")),
        ("03", "ARCHIVE & INDEX", ("Structured catalog", "Selected local PDFs", "Timeline and taxonomy")),
    )
    for i, (n, label, details) in enumerate(stages):
        x = 418 + i * 249
        p.rect(x + .5, 126.5, 218, 105, WHITE, INK if i == 2 else BORDER)
        p.rect(x + .5, 126.5, 218, 29, TINT if i == 2 else NAVY)
        p.text(x + 10, 146, n + "  " + label, 13, fill=NAVY if i == 2 else WHITE, max_width=197)
        for j, line in enumerate(details):
            p.text(x + 10, 175 + j * 20, line, 14, role="sans")
        if i < 2:
            p.rule(x + 222, 177, x + 244, 177, NAVY)
            p.add(f'<path d="M{x+237} 172l7 5-7 5" stroke="{NAVY}" fill="none"/>')
    p.rect(837, 253, 10, 10, NAVY)
    p.text(855, 263, "AUTOMATED", 11, fill=MUTED)
    p.rect(957.5, 253.5, 9, 9, WHITE, INK)
    p.text(975, 263, "CURATED / STRUCTURED", 11, fill=MUTED)
    p.text(28, 329, "(a) Fragmented release artifacts", 20, role="serif")
    p.text(399, 329, "(b) Continuous catalog and archival loop", 20, role="serif")
    return p.svg(1200, 360, "Fig. 1. How the technical almanac works",
                 "(a) Fragmented release sources. (b) A scheduled workflow watches, verifies, archives, and indexes them.")


def badge(fonts, label, color):
    p = Plate(fonts)
    w = 22 + len(label) * 8
    p.rect(0, 0, w, 28, color)
    p.text(11, 18.5, label, 12, fill=WHITE, tracking=.65, max_width=w - 22)
    return p.svg(w, 28, label, label)


def build_header_figs(rows, root=ROOT):
    fonts = load_fonts(root)
    image = base64.b64encode((root / "assets/source/durer-northern-sky-ink.png").read_bytes()).decode("ascii")
    return {
        DIAGRAMS / "banner.svg": cover(fonts, image, rows),
        DIAGRAMS / "fig1_overview.svg": overview(fonts),
        **{BADGES / f"{key}.svg": badge(fonts, label, NAVY if i % 2 == 0 else INK)
           for i, (key, label) in enumerate(BADGE_LABELS.items())},
    }


def main():
    from report_catalog import put, read_catalog

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for relpath, text in build_header_figs(read_catalog()).items():
        path = ROOT / relpath
        if args.check:
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                parser.error(f"{relpath} is stale; run make header")
        else:
            put(path, text)


if __name__ == "__main__":
    main()
