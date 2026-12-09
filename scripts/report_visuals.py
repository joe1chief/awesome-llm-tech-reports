from __future__ import annotations

import html
import json
import math
import textwrap
from datetime import date, timedelta
from pathlib import Path

from report_design import (
    BORDER, COBALT_VIVID, GRID, INK, MUTED, NAVY, PLUM, SECONDARY, SLATE, TERRACOTTA, WHITE, colophon,
)
from generate_header_figs import Plate, load_fonts
from report_terms import BODY_SOURCES, latest_year, word_cloud_data

PREVIEW_LIMIT = 10
CLOUD_LIMIT = 64
CLOUD_WIDTH, CLOUD_HEIGHT = 1120, 600
PALETTE = [NAVY, COBALT_VIVID, PLUM, TERRACOTTA, SLATE, MUTED]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def escape(value):
    return html.escape(str(value), quote=True)


def svg_start(width, height, title, description):
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img">',
        f"<title>{escape(title)}</title><desc>{escape(description)}</desc>",
        f'<rect x=".5" y=".5" width="{width - 1}" height="{height - 1}" fill="{WHITE}" stroke="{BORDER}" rx="2"/>',
    ]


def chart_label(plate):
    def label(x, y, value, size=14, color=INK, *, serif=False, mono=False, max_width=None):
        role = "serif" if serif else "mono" if mono else "sans"
        return plate.label(x, y, value, size, role=role, fill=color, max_width=max_width)

    return label


def svg_line(x1, y1, x2, y2):
    return f'<path d="M{x1} {y1}H{x2}V{y2}" stroke="{GRID}" fill="none"/>'


def year_stats(rows):
    latest = max(row["released_on"] for row in rows)
    days = [date.fromisoformat(row["released_on"]) for row in rows if len(row["released_on"]) == 10]
    recent = "–"
    if len(latest) == 10 and days:
        end = date.fromisoformat(latest)
        recent = str(sum(end - timedelta(days=71) <= item <= end for item in days))
    return [
        (str(len(rows)), "Releases"),
        (str(len({row["org"] for row in rows})), "Organizations"),
        (f"{len(rows) / int(latest[5:7]):.1f}", "Per month"),
        (recent, "Last 72 days"),
    ]


def month_rows(rows, month):
    return sorted(
        (row for row in rows if int(row["released_on"][5:7]) == month),
        key=lambda row: (len(row["released_on"]) == 7, row["released_on"], row["org"], row["model"]),
    )


def form_label(row):
    badges = list(row.get("forms", []))
    if not row.get("report"):
        badges.append("Documentation pending")
    return " · ".join(badges)


def preview_events(rows):
    def priority(row):
        report = row.get("report") or {}
        return (
            not row.get("featured"),
            row.get("follow_up", False),
            not any(notice in row.get("forms", []) for notice in ("Preview", "General availability", "Open weights")),
            report.get("kind") not in {"technical report", "system card", "archive"},
        )

    return sorted(sorted(rows, key=lambda row: row["released_on"], reverse=True), key=priority)[:PREVIEW_LIMIT]


def timeline_svg(year, rows):
    plate = Plate(load_fonts())
    svg_text = chart_label(plate)
    width, left, right = 2000, 50, 1950
    columns = (right - left) / 12
    groups = [month_rows(rows, month) for month in range(1, 13)]
    month_y = 117
    content_top = month_y + 29
    max_bottom = content_top
    body = []
    for index, group in enumerate(groups):
        x = round(left + index * columns)
        shown = sorted(preview_events(group), key=lambda row: (row["released_on"], row["model"]))
        body.append(svg_text(x, month_y, MONTHS[index].upper(), 15, mono=True))
        body.append(svg_line(x - 8, month_y - 21, x - 8, month_y + 12))
        body.append(svg_text(x + 44, month_y, f"{len(group)} releases", 10, MUTED))
        y = content_top
        if not group:
            body.append(svg_text(x, y + 5, "No releases", 10, MUTED))
            continue
        for row in shown:
            color = COBALT_VIVID if row.get("report") else TERRACOTTA
            fill = color if row.get("report") else WHITE
            published = row["released_on"]
            name_lines = textwrap.wrap(row["model"], width=21)
            body.append(svg_line(x + 3, y, x + 3, y + 26 + 13 * (len(name_lines) - 1)))
            body.append(f'<circle cx="{x + 3}" cy="{y}" r="3.5" fill="{fill}" stroke="{color}" stroke-width="1.5"/>')
            org = textwrap.shorten(row["org"], width=19, placeholder="...")
            badge = next((item for item in row.get("forms", []) if item), "")
            body.append(svg_text(x + 13, y + 3, f"{published}  {org}", 9, color, mono=True, max_width=columns - 21))
            for line_index, line in enumerate(name_lines):
                body.append(svg_text(x + 13, y + 17 + line_index * 13, line, 13, max_width=columns - 21))
            y += 29 + (len(name_lines) - 1) * 13
            if badge:
                body.append(svg_text(x + 13, y - 1, badge, 8, MUTED))
                y += 9
        if extra := len(group) - len(shown):
            body.append(svg_text(x + 13, y + 4, f"+{extra} on the full timeline", 9, MUTED))
            y += 16
        max_bottom = max(max_bottom, y)

    notes_y = max(max_bottom + 29, 573)
    height = notes_y + 89
    parts = svg_start(width, height, f"{year} model releases", f"Up to {PREVIEW_LIMIT} releases per month.")
    parts.extend([
        svg_text(left, 42, f"AI MODEL RELEASE TIMELINE  /  {year}", 12, MUTED, mono=True),
        svg_text(left, 78, "January–December · One dot per release event", 16, SECONDARY),
        svg_line(left, month_y + 12, right, month_y + 12),
        *body,
    ])
    for index, (value, label) in enumerate(year_stats(rows)):
        x = 1430 + index * 131
        parts.extend([svg_text(x, 78, value, 32, mono=True), svg_text(x, 101, label, 11, MUTED)])
    busiest = max(range(12), key=lambda index: len(groups[index]))
    pending = sum(not row.get("report") for row in rows)
    parts.extend([
        svg_line(left, notes_y, right, notes_y),
        f'<circle cx="{left+3}" cy="{notes_y+19}" r="3" fill="{COBALT_VIVID}"/>',
        svg_text(left + 14, notes_y + 23, "DOCUMENT AVAILABLE", 12, mono=True),
        f'<circle cx="{left+210}" cy="{notes_y+19}" r="3" fill="{WHITE}" stroke="{TERRACOTTA}" stroke-width="1.5"/>',
        svg_text(left + 221, notes_y + 23, "DOCUMENT PENDING", 12, mono=True),
        svg_text(left, notes_y + 42, f"Busiest month: {MONTHS[busiest]} ({len(groups[busiest])} releases)", 13),
        svg_text(570, notes_y + 42, f"{pending} releases awaiting documentation", 13),
        svg_text(1060, notes_y + 42, "Preview · Open weights · General availability", 12, MUTED),
        svg_text(left, notes_y + 67,
                 f"Up to {PREVIEW_LIMIT} events shown per month. Counts include all events for {year}. Month-only dates appear as YYYY-MM.",
                 11, MUTED),
    ])
    parts.insert(2, plate.defs())
    return "\n".join([*parts, "</svg>", ""])



def frequencies(rows, glossary):
    return word_cloud_data(rows, glossary, {})[0] if rows else []


def cloud_position(term, size, placed):
    width, height = CLOUD_WIDTH, CLOUD_HEIGHT
    width_units = sum(90 if c in "MWmw" else 43 if c in "Iiljt- " else 65 for c in term)
    word_width = (width_units * size + 50) // 100 + 13
    word_height = (116 * size + 99) // 100 + 7
    x_positions = range(28, width - 27 - word_width, 6)
    y_positions = range(108, height - 44 - word_height, 6)
    positions = sorted(
        ((x, y) for y in y_positions for x in x_positions),
        key=lambda point: (
            25 * (2 * point[0] + word_width - width) ** 2
            + 121 * (2 * point[1] + word_height - height - 57) ** 2
        ),
    )
    for x, y in positions:
        right, bottom = x + word_width, y + word_height
        if all(right <= a or b <= x or bottom <= c or d <= y for a, c, b, d in placed):
            return x, y, right, bottom
    return None


def cloud_layout(counts, scale):
    placed = []
    words = []
    for index, (term, count) in enumerate(counts[:CLOUD_LIMIT]):
        size = round(14 + 35 * math.sqrt(count / counts[0][1]))
        size = min(size, 48 - round(32 * index / (CLOUD_LIMIT - 1)))
        size = max(14, round(size * scale))
        if bounds := cloud_position(term, size, placed):
            placed.append(bounds)
            words.append((term, size, bounds))
    return words


def wordcloud_svg(year, counts, coverage):
    plate = Plate(load_fonts())
    svg_text = chart_label(plate)
    width, height = CLOUD_WIDTH, CLOUD_HEIGHT
    body_count = sum(coverage.get(source, 0) for source in BODY_SOURCES)
    document_count = sum(coverage.values())
    parts = svg_start(
        width,
        height,
        f"{year} technical word cloud",
        "Word size reflects the number of distinct documents mentioning a technical term.",
    )
    parts.append(svg_text(30, 42, f"TECHNICAL WORD CLOUD  /  {year}", 12, MUTED, mono=True))
    parts.append(svg_text(29, 79, "Document frequency · One count per distinct document", 16, mono=True))
    parts.append(svg_line(29, 94, 1091, 94))
    layout = []
    for scale in (1, 0.85, 0.7, 0.55, 0.45):
        candidate = cloud_layout(counts, scale)
        if len(candidate) > len(layout):
            layout = candidate
        if len(layout) >= min(CLOUD_LIMIT, len(counts)):
            break
    displayed = []
    for index, (term, size, (x, y, right, _)) in enumerate(layout):
        displayed.append(term)
        parts.append(svg_text(x + 6, y + size, term, size, PALETTE[index % len(PALETTE)], max_width=right - x - 12))
    if not displayed:
        parts.append(svg_text(30, 160, "No terms available for this year yet.", 15, MUTED))
    parts.append(svg_line(29, height - 41, 1091, height - 41))
    parts.append(
        svg_text(30, height - 17, (
            f"{body_count} of {document_count} documents with source text  ·  "
            f"{len(displayed)} terms shown  ·  One count per document"
        ), 12, MUTED)
    )
    parts.insert(2, plate.defs())
    return "\n".join([*parts, "</svg>", ""]), displayed


def timeline_html(by_year):
    parts = [
        """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Model Release Timeline | Awesome LLM Technical Reports</title>
<meta name="description" content="Browse cataloged model releases by month with links to official announcements and technical documentation.">
<link rel="stylesheet" href="css/almanac-fonts.css" media="print" onload="this.media='all'"><link rel="stylesheet" href="css/almanac.css">
<link rel="stylesheet" href="css/release-grouping.css">
<script defer src="js/release-grouping.js"></script>
<style>
:root{color:var(--ink-primary);background:var(--bg-page);font:15px/1.5 var(--font-sans)}
body{max-width:var(--measure-grid);margin:0 auto;padding:clamp(16px,4vw,48px)}
a{color:inherit;text-decoration-thickness:1px;text-underline-offset:3px}
header a{color:var(--ink-muted)} h1,h2,h3{font-family:var(--font-serif);font-weight:400}
h1{font-size:clamp(2.6rem,6vw,4.8rem);line-height:1;margin:.45em 0 .2em}
header{border-block:1px solid var(--border-hairline);padding:22px 0}
h2{font-size:2rem;margin:.3em 0} h3{margin:0 0 14px}
.year{margin:42px 0;border-top:1px solid var(--border-hairline);padding-top:16px}
.stats{display:flex;gap:26px;flex-wrap:wrap;margin:0 0 16px;color:var(--ink-muted)}
.stats strong{font-size:1.5rem;color:var(--ink-primary)}
.months{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));overflow:auto;padding-bottom:14px}
.month{min-width:0;padding:10px 12px;border-left:1px solid var(--border-hairline)}
article{border-left:2px solid var(--accent-steel);padding:0 0 0 8px;margin:0 0 15px}
article a{color:var(--accent-cobalt);font-weight:600;overflow-wrap:anywhere}
.kicker{display:block;color:var(--accent-cobalt);font:500 .74rem/1.5 var(--font-mono)}
.note{font-size:.83rem;color:var(--ink-muted);margin:4px 0}
@media(max-width:1050px){.months{grid-template-columns:repeat(3,minmax(0,1fr))}}
@media(max-width:650px){.months{grid-template-columns:repeat(2,minmax(0,1fr));overflow:visible}.month{border-top:1px solid var(--border-hairline)}}
</style>
<body class="almanac-reading almanac-timeline">
<header><a class="almanac-mastlink" href="./">← Living Technical Almanac</a> · <a class="almanac-mastlink" href="observatory/">Technical Observatory</a><h1>Model release timeline</h1>
<p class="note">Browse releases by month. The timeline includes distinct release stages and releases awaiting documentation.</p>
<p class="note">The 72-day count uses day-level dates and appears when the latest release in the year has a known day.</p><div id="timeline-release-grouping"></div></header>
<main>"""
    ]
    for year, rows in by_year.items():
        parts.append(f'<section class="year"><h2>{year}</h2><div class="stats" data-raw-timeline-stats>')
        for value, label in year_stats(rows):
            parts.append(f"<span><strong>{value}</strong> {label}</span>")
        parts.append('</div><p class="note" data-grouped-timeline-stats hidden></p><div class="months">')
        for month in range(1, 13):
            group = month_rows(rows, month)
            parts.append(f'<section class="month"><h3>{MONTHS[month - 1]} <small data-month-count>{len(group)}</small></h3>')
            for row in group:
                report = row.get("report")
                url = report["url"] if report and not row.get("follow_up") else row["release_url"]
                parts.append(
                    f'<article class="timeline-event" data-release-id="{escape(row.get("id", ""))}" '
                    f'data-release-follow-up="{int(bool(row.get("follow_up")))}"><span class="kicker">'
                    f"{escape(row['released_on'])} · {escape(row['org'])}</span>"
                    f'<a href="{escape(url)}">{escape(row["model"])}</a>'
                )
                if badge := form_label(row):
                    parts.append(f'<div class="note">{escape(badge)}</div>')
                parts.append("</article>")
            parts.append("</section>")
        parts.append("</div></section>")
    return "\n".join([*parts, "</main>", f"<footer>{colophon()}</footer>", "</body></html>", ""])


def build_visuals(rows, glossary, portal, *, featured=(), text_index=None):
    events = [*rows, *({**row, **event, "follow_up": True} for row in rows for event in row.get("release_events", []))]
    events = [
        {**row, "featured": (row.get("key"), row["released_on"]) in featured}
        for row in events
    ]
    years = sorted({row["released_on"][:4] for row in events}, reverse=True)
    by_year = {year: [row for row in events if row["released_on"].startswith(year)] for year in years}
    year = years[0]
    latest = by_year[year]
    counts, coverage = word_cloud_data(rows, glossary, text_index or {})
    diagrams = Path("assets/diagrams")
    overview = diagrams / f"release-timeline-{year}.svg"
    cloud_year = latest_year(rows)
    cloud = diagrams / f"technical-word-cloud-{cloud_year}.svg"
    terms = Path("docs/data/word-cloud.json")
    cloud_svg, displayed = wordcloud_svg(cloud_year, counts, coverage)
    documents = sum(coverage.values())
    source_texts = sum(coverage.get(source, 0) for source in BODY_SOURCES)
    fallback = coverage.get("catalog excerpt", 0)
    no_text = coverage.get("no text", 0)
    coverage_note = (
        f"**{documents:,} distinct {'document' if documents == 1 else 'documents'}:** "
        f"{source_texts:,} with source text, "
        f"{fallback:,} using a catalog excerpt, and {no_text:,} without usable text."
        if documents else "No source documents are indexed yet."
    )
    outputs = {
        overview: timeline_svg(year, latest),
        cloud: cloud_svg,
        Path("docs/assets/diagrams/technical-word-cloud.svg"): cloud_svg,
        terms: json.dumps({
            "year": int(cloud_year), "coverage": coverage, "displayed_terms": displayed, "terms": dict(counts),
        }, indent=2) + "\n",
        Path("docs/timeline.html"): timeline_html(by_year),
    }
    sections = "\n".join(
        [
            "## Release Timeline",
            "",
            f"The {year} preview shows up to {PREVIEW_LIMIT} events per month. "
            f"[Open the full timeline]({portal}/timeline.html) for all {len(events):,} events, "
            "including follow-up release stages and releases awaiting documentation.",
            "",
            f"![{year} model release overview]({overview})",
            "",
            "## Technical Word Cloud",
            "",
            f"Terms from documents for models first released in {cloud_year}. "
            "Each term counts once per distinct document. Frequency of mention does not measure adoption.",
            "",
            coverage_note,
            "",
            f"![{cloud_year} technical terms sized by document frequency]({cloud})",
            "",
            f"[Term counts and source coverage]({terms})",
        ]
    )
    return outputs, sections
