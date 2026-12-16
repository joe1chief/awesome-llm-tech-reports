import re
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"


def test_observatory_has_a_homepage_section_and_local_destinations():
    home = (DOCS / "index.html").read_text(encoding="utf-8")
    assert 'href="#technical-observatory"' in home.split("</nav>", 1)[0]
    _, section = home.split('id="technical-observatory"', 1)
    section = section.split("</section>", 1)[0]
    assert ">Technical Observatory</h2>" in section
    assert 'href="observatory/"' in section
    observatory = DOCS / "observatory" / "index.html"
    contents = observatory.read_text(encoding="utf-8")
    for link in ("landscape.html", "corpus.html", "topics.html"):
        assert f'href="{link}"' in contents
        assert (observatory.parent / link).is_file()


def test_pages_share_the_almanac_tokens():
    assert (DOCS / "css/almanac.css").is_file()
    for path in ("index.html", "timeline.html"):
        assert 'href="css/almanac.css"' in (DOCS / path).read_text(encoding="utf-8")
    for path in ("index.html", "landscape.html", "corpus.html", "topics.html", "status.html"):
        assert 'href="../css/almanac.css"' in (DOCS / "observatory" / path).read_text(encoding="utf-8")
    asset = "assets/diagrams/durer-northern-sky-ink.png"
    home = (DOCS / "index.html").read_text(encoding="utf-8")
    web_asset = "assets/diagrams/durer-northern-sky-web.webp"
    assert f'src="{web_asset}"' in home
    plate = (DOCS / web_asset).read_bytes()
    assert plate[:4] == b"RIFF" and plate[8:12] == b"WEBP"
    assert len(plate) < len((DOCS / asset).read_bytes()) / 2
    assert 'rel="preload" href="data/models.json" as="fetch" crossorigin' in home
    assert 'href="css/almanac-fonts.css" media="print"' in home
    assert "fonts.googleapis.com" not in (DOCS / "css/almanac.css").read_text(encoding="utf-8")
    assert (DOCS / asset).read_bytes() == (DOCS.parent / "assets/source/durer-northern-sky-ink.png").read_bytes()


def test_archival_imprint_and_provenance_are_generated_in_the_published_views():
    for path in ("timeline.html", "observatory/index.html", "observatory/landscape.html",
                 "observatory/corpus.html", "observatory/topics.html"):
        contents = (DOCS / path).read_text(encoding="utf-8")
        assert "ex-libris.svg" not in contents
        assert 'class="almanac-colophon"' in contents
        assert "ARCHIVAL EDITION · REV 2026.12" in contents
    landscape = (DOCS / "observatory/landscape.html").read_text(encoding="utf-8")
    assert landscape.index('class="almanac-plot"') < landscape.index('MORE INFO')
    assert 'class="source-chip" href="archive-cooccurrence.json"' in landscape


def test_midcentury_palette_and_motion_are_shared_by_pages():
    css = (DOCS / "css" / "almanac.css").read_text(encoding="utf-8")
    for token in ("--accent-cobalt: #1b4d89", "--accent-plum: #5c4c69", "--bg-plate-terra: #faf0ed",
                  "--ink-primary: #181619", "--accent-steel-soft: #6b9bb3",
                  "font-variant-numeric: lining-nums tabular-nums",
                  "(prefers-reduced-motion: reduce)", "(hover: hover) and (pointer: fine)"):
        assert token in css
    for f in (p for p in DOCS.rglob("*") if p.suffix in {".html", ".css", ".svg", ".js"}):
        if f == DOCS / "observatory/assets/echarts.min.js":
            continue  # Version and digest are separately checked in the V2.2 contract.
        content = f.read_text(encoding="utf-8").lower()
        for value in ("#141b34", "#4f6b9b", "#14171f", "#eef2f8", "#e8edf5", "#000000",
                      "transition: all", "transition:all", "scale(0)"):
            assert value not in content, f
    home = (DOCS / "index.html").read_text(encoding="utf-8")
    for dialog in ("arena-compare-modal", "model-spec-drawer", "citation-modal"):
        assert f'<dialog id="{dialog}"' in home
    assert home.count("<h1>") == 1
    assert "ex-libris" not in home
    assert "ARCHIVAL EDITION" not in home
    assert 'class="almanac-primary" href="#archive"' in home
    assert home.index("Latest documents") < home.index('id="technical-observatory"')


def test_pages_fonts_are_local_woff2_assets():
    sheet = (DOCS / "css/almanac-fonts.css").read_text(encoding="utf-8")
    assert "http" not in sheet and "@import" not in sheet
    paths = re.findall(r'url\("../assets/fonts/([^"]+)"\)', sheet)
    assert len(paths) == 4
    for path in paths:
        assert (DOCS / "assets/fonts" / path).read_bytes().startswith(b"wOF2")
