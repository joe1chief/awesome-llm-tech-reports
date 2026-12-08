"""Build the README almanac cover, Fig. 1, and navigation badges offline."""
from __future__ import annotations

import argparse
import base64
import json
from functools import lru_cache
from pathlib import Path

from report_design import (
    BORDER, COBALT_VIVID, INK, MUTED, NAVY, PAPER, PLATE, PLUM, PLUM_WASH,
    SECONDARY, STEEL_MID, TERRACOTTA, TERRACOTTA_WASH, WHITE,
)
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
DIAGRAMS = Path("assets/diagrams")
BADGES = Path("assets/badges")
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

    def rect(self, x, y, w, h, fill, stroke="none", *, rx=None):
        rounded = f' rx="{rx}"' if rx is not None else ""
        self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{fill}" stroke="{stroke}"{rounded}/>')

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
    p.rect(.5, .5, 1199, 325, PAPER, BORDER, rx=2)
    p.rect(25.5, 21.5, 285, 283, WHITE, BORDER, rx=2)
    p.rect(40, 34, 256, 241, PLATE)
    # Source PNG is a grayscale ink mask in alpha. Preserve its bytes; crop
    # the upper title rule out of the presentation viewport and suppress paper noise.
    p.add(
        '<defs><filter id="engraving-ink" color-interpolation-filters="sRGB">'
        '<feComponentTransfer in="SourceAlpha" result="midtone-alpha">'
        '<feFuncA type="linear" slope="1.42" intercept="-.17"/></feComponentTransfer>'
        f'<feFlood flood-color="{STEEL_MID}" result="steel"/>'
        '<feComposite in="steel" in2="midtone-alpha" operator="in" result="midtones"/>'
        '<feComponentTransfer in="SourceAlpha" result="dense-alpha">'
        '<feFuncA type="linear" slope="2.2" intercept="-.55"/></feComponentTransfer>'
        f'<feFlood flood-color="{NAVY}" result="cobalt"/>'
        '<feComposite in="cobalt" in2="dense-alpha" operator="in" result="deep-ink"/>'
        '<feMerge><feMergeNode in="midtones"/><feMergeNode in="deep-ink"/></feMerge>'
        '</filter></defs>'
    )
    p.add('<svg x="52" y="36" width="232" height="237" viewBox="13 53 673 682" overflow="hidden">'
          f'<image width="699" height="745" filter="url(#engraving-ink)" '
          f'href="data:image/png;base64,{image}"/></svg>')
    p.text(40, 293, "PLATE 01 · DÜRER, 1515", 13, fill=MUTED)
    p.text(344, 52, "LIVING TECHNICAL ALMANAC · RELEASE & DOCUMENT INDEX", 15, fill=MUTED, tracking=.55)
    p.text(342, 110, "Awesome LLM", 57, role="serif", max_width=820, tracking=-1.14)
    p.text(342, 169, "Technical Reports", 57, role="serif", max_width=820, tracking=-1.14)
    p.text(344, 202, "Model releases, system cards, and technical reports in one index.",
           18, role="sans", fill=SECONDARY, max_width=820)
    base, widths = 330, (192, 192, 192, 270)
    p.rect(base + .5, 223.5, sum(widths), 81, WHITE, BORDER, rx=2)
    values = metrics(rows)
    x = base
    for i, ((label, value), width) in enumerate(zip(values, widths, strict=True)):
        if i:
            p.rule(x + .5, 224, x + .5, 304)
        p.text(x + 14, 250, label, 13, fill=MUTED, tracking=.45)
        # The vendored mono glyphs are intrinsically lining and tabular.
        p.text(x + 13, 285, value, 33, fill=INK, max_width=width - 28)
        x += width
    return p.svg(1200, 326, "Awesome LLM Technical Reports",
                 "Living technical almanac. " + "; ".join(f"{k}: {v}" for k, v in values) + ".")



def overview_stats(rows, config):
    hubs = {settings["hub"].casefold() for settings in config.values() if settings.get("hub")}
    feeds = set()
    for settings in config.values():
        official = settings.get("official") or []
        feeds.update([official] if isinstance(official, str) else filter(None, official))
    documented = sum(bool(row.get("report")) for row in rows)
    return {
        "hub_orgs": len(hubs),
        "official_feeds": len(feeds),
        "documented": documented,
        "awaiting": len(rows) - documented,
        "releases": len(rows),
        "events": sum(1 + len(row.get("release_events", ())) for row in rows),
        "pdfs": len({row["report"]["file"] for row in rows if (row.get("report") or {}).get("file")}),
    }


def overview(fonts, stats):
    p = Plate(fonts)
    p.rect(.5, .5, 1199, 343, PAPER, BORDER, rx=2)
    p.text(25, 39, "FIG. 1  /  FROM FRAGMENTED RELEASES TO A LIVING ALMANAC", 18, fill=NAVY, tracking=.4)
    p.rule(24, 55.5, 1176, 55.5)

    p.rect(24.5, 76.5, 245, 202, WHITE, BORDER, rx=2)
    p.text(38, 105, "RELEASE SOURCES", 15, fill=MUTED, tracking=.4)
    for i, label in enumerate(("Hugging Face", "arXiv", "Vendor blogs", "Standalone PDFs")):
        x, y = 38 + (i % 2) * 113, 123 + (i // 2) * 47
        p.rect(x + .5, y + .5, 104, 35, PAPER, BORDER, rx=2)
        p.text(x + 8, y + 23, label, 15, role="sans", max_width=89)
    p.text(38, 238, "Scattered URLs", 17, role="sans", fill=SECONDARY)
    p.text(38, 258, "and document formats", 17, role="sans", fill=SECONDARY)

    stages = (
        ("01  WATCH", ("Track model publishers", "Read official vendor feeds", "Find candidate documents"),
         PLATE, COBALT_VIVID, NAVY),
        ("02  RESOLVE & VERIFY", ("Match the exact release", "Verify the document type", "Pin reviewed sources"),
         PLUM_WASH, PLUM, PLUM),
        ("03  ARCHIVE & INDEX", ("Publish the structured catalog", "Store selected local PDFs", "Update timeline and taxonomy"),
         TERRACOTTA_WASH, TERRACOTTA, TERRACOTTA),
    )
    counters = (
        (("HUB ORGS", "hub_orgs"), ("OFFICIAL FEEDS", "official_feeds")),
        (("DOCUMENTED", "documented"), ("AWAITING DOC", "awaiting")),
        (("RELEASES", "releases"), ("LOCAL PDFS", "pdfs")),
    )
    for i, ((label, details, wash, accent, title_color), pair) in enumerate(zip(stages, counters, strict=True)):
        x = 304 + i * 300
        p.rect(x + .5, 76.5, 272, 202, WHITE, BORDER, rx=2)
        p.rect(x + 1, 78, 271, 40, wash)
        p.rect(x + 1, 77, 271, 2, accent)
        p.text(x + 13, 103, label, 15, fill=title_color, tracking=.2, max_width=246)
        for j, line in enumerate(details):
            p.text(x + 13, 145 + j * 25, line, 17, role="sans", max_width=245)
        p.rect(x + 1, 211, 271, 67, PAPER)
        p.rule(x + 1, 211.5, x + 272, 211.5)
        p.rule(x + 136.5, 217, x + 136.5, 273)
        for j, (caption, field) in enumerate(pair):
            bx = x + 13 + j * 136
            p.text(bx, 234, caption, 12, fill=MUTED, max_width=112)
            p.text(bx, 264, str(stats[field]), 26, fill=INK, max_width=112)
    for start, end in ((278, 296), (584, 596), (884, 896)):
        p.rule(start, 171, end, 171, NAVY)
        p.add(f'<path d="M{end - 5} 167l5 4-5 4" stroke="{NAVY}" fill="none"/>')

    p.rect(832, 303, 9, 9, COBALT_VIVID)
    p.rect(845, 303, 9, 9, PLUM)
    p.text(861, 312, "AUTOMATED", 13, fill=MUTED)
    p.rect(977, 303, 9, 9, TERRACOTTA)
    p.text(994, 312, "CURATED / STRUCTURED", 13, fill=MUTED)
    p.text(25, 312, "Read left to right: discovery, verification, then publication.", 14, role="sans", fill=SECONDARY)
    summary = "; ".join(f"{caption}: {stats[field]}" for pair in counters for caption, field in pair)
    return p.svg(1200, 344, "Fig. 1. How the technical almanac works",
                 f"Configured sources and current catalog holdings. {summary}.")


def badge(fonts, label, value=None):
    p = Plate(fonts)
    label_width = 19 + len(label) * 7
    value_width = 18 + len(value) * 7 if value else 0
    width = label_width + value_width
    p.rect(.5, .5, width - 1, 25, WHITE, BORDER, rx=2)
    if value:
        p.rect(label_width, 2, value_width - 2, 22, PLATE)
        p.rule(label_width + .5, 2, label_width + .5, 24, BORDER)
        p.text(label_width + 9, 17, value, 11, fill=INK)
    p.text(9, 17, label, 11, fill=NAVY, tracking=.25)
    return p.svg(width, 26, label, f"{label}: {value}" if value else label)



def build_header_figs(rows, root=ROOT):
    fonts = load_fonts(root)
    config = json.loads((root / "configs/report-sources.json").read_text(encoding="utf-8"))
    stats = overview_stats(rows, config)
    # Use counts describing the destinations, not another copy of the hero metrics.
    pdf_publishers = {row["org"] for row in rows if (row.get("report") or {}).get("file")}
    badge_values = {
        "catalog": f"{stats['releases']} RELEASES",
        "timeline": f"{stats['events']} EVENTS",
        "pdfs": f"{len(pdf_publishers)} ORGS",
        "method": None,
    }
    image = base64.b64encode((root / "assets/source/durer-northern-sky-ink.png").read_bytes()).decode("ascii")
    return {
        DIAGRAMS / "banner.svg": cover(fonts, image, rows),
        DIAGRAMS / "fig1_overview.svg": overview(fonts, stats),
        **{BADGES / f"{key}.svg": badge(fonts, label, badge_values[key])
           for key, label in BADGE_LABELS.items()},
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
