"""Shared static shell for generated Observatory views and accessible fallbacks."""
from html import escape

VIEWS = (
    ("index.html", "Overview & Matrix"),
    ("landscape.html", "Concept Star-Map"),
    ("radar.html", "Research Radar"),
    ("topics.html", "Technical Briefs"),
    ("corpus.html", "Source Corpus"),
)


def navigation(current, prefix=""):
    links = []
    for path, label in VIEWS:
        attrs = ' aria-current="page"' if path == current else ""
        links.append(f'<a href="{prefix}{path}"{attrs}>{escape(label)}</a>')
    return '<nav class="v22-nav" aria-label="Observatory views">' + "".join(links) + "</nav>"


def assets(script=None, *, charts=True):
    parts = ['<link rel="stylesheet" href="assets/observatory-v22.css">']
    if script == "overview.js":
        parts.append('<link rel="stylesheet" href="assets/overview.css">')
    if script == "technical-briefs.js":
        parts.append('<link rel="stylesheet" href="atlas/atlas.css">')
    if script and charts:
        parts += ['<script defer src="assets/echarts.min.js"></script>',
                  '<script defer src="assets/archival_theme.js"></script>']
    if script:
        attr = 'type="module"' if script == "technical-briefs.js" else "defer"
        parts.append(f'<script {attr} src="assets/{script}"></script>')
    return "\n".join(parts)


CATALOG_LINK = '<p class="v22-return"><a class="almanac-mastlink" href="../">← Technical reports catalog</a></p>'
