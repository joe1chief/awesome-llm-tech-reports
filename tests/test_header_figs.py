from xml.etree import ElementTree as ET

from generate_header_figs import ROOT, build_header_figs, metrics, overview_stats
from report_catalog import read_catalog


def test_metrics_distinguish_release_coverage_and_archived_documents():
    report = {"file": "archive.pdf"}
    rows = [
        {"released_on": "2025-01", "org": "A", "report": report},
        {"released_on": "2025-03-14", "org": "A", "report": report},
        {"released_on": "2026-04-20", "org": "B", "report": None},
    ]
    assert dict(metrics(rows)) == {
        "MODELS": "2", "ARCHIVED PDFS": "1", "ORGANIZATIONS": "2", "COVERAGE": "2025-01–2026-04"
    }


def test_header_figures_are_deterministic_self_contained_and_linked():
    rows = read_catalog()
    figures = build_header_figs(rows)
    assert figures == build_header_figs(list(reversed(rows)))
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert readme.index("banner.svg") < readme.index("fig1_overview.svg")
    for path, contents in figures.items():
        if path.parent.name != "badges":
            assert str(path) in readme
        svg = ET.fromstring(contents)
        assert svg.get("role") == "img"
        ids = {element.get("id") for element in svg.iter() if element.get("id")}
        for element in svg.iter():
            assert not element.tag.endswith("}text")
            if href := element.get("href"):
                assert href.startswith("data:image/png;base64,") or href.removeprefix("#") in ids
    banner_path = next(path for path in figures if path.name == "banner.svg")
    assert "Living technical almanac." in figures[banner_path]
    assert all(f"{label}: {value}" in figures[banner_path] for label, value in metrics(rows))


def test_overview_counts_unique_configured_sources_and_current_holdings():
    config = {
        "a": {"hub": "Org", "official": ["https://a.example", "https://b.example"]},
        "b": {"hub": "org", "official": "https://a.example", "official_fallback": "https://fallback.example"},
        "c": {"hub": "", "official": []},
    }
    rows = [
        {"report": {"file": "pdf/example.pdf"}, "release_events": [{"released_on": "2026-01-01"}]},
        {"report": {"file": "pdf/example.pdf"}},
        {"report": None},
    ]
    assert overview_stats(rows, config) == {
        "hub_orgs": 1, "official_feeds": 2, "documented": 2, "awaiting": 1, "releases": 3, "events": 4, "pdfs": 1
    }


def test_revision_26_plate_colors_and_badge_meanings():
    ns = {"svg": "http://www.w3.org/2000/svg"}
    rows = read_catalog()
    assets = build_header_figs(rows)
    header = {path.name: ET.fromstring(raw) for path, raw in assets.items()}
    for raw in assets.values():
        assert "#141b34" not in raw.lower()
    for title in ("banner.svg", "fig1_overview.svg"):
        outer = header[title].find("svg:rect", ns)
        assert outer.get("stroke") == "#ddd9d0"
        assert outer.get("fill") == "#faf9f5"
        assert outer.get("rx") == "2"
    banner = header["banner.svg"]
    assert len(banner.findall(".//svg:image", ns)) == 1  # Woodcut only; never a seal.
    assert banner.find("svg:image", ns).get("href").startswith("data:image/png;base64,")
    assert sum(rect.get("fill") == "#fcecb3" for rect in banner.findall("svg:rect", ns)) == 1
    assert header["method.svg"].find("svg:desc", ns).text == "METHODOLOGY"
    assert header["catalog.svg"].find("svg:desc", ns).text == f"LIVE CATALOG: {len(rows)} RELEASES"
    for badge in ("catalog.svg", "timeline.svg", "pdfs.svg", "method.svg"):
        assert header[badge].get("height") == "26"
    for color in ("#dde8f5", "#e8e2ee", "#e9e6d2", "#1b4d89", "#5c4c69", "#443b1c"):
        assert color in {rect.get("fill") for rect in header["fig1_overview.svg"].findall("svg:rect", ns)}
    readme = (ROOT / "README.md").read_text(encoding="utf-8").split("## Project Scope")[0]
    assert readme.index("banner.svg") < readme.index("assets/badges/") < readme.index("fig1_overview.svg")
    assert readme.count("assets/badges/") == 4
    assert "Catalog coverage" not in readme


def test_cover_reference_tracks_generated_bytes_and_footer_stays_clean():
    from hashlib import sha256
    from pathlib import Path

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    cover = Path("assets/diagrams/banner.svg")
    svg = build_header_figs(read_catalog())[cover]
    assert f'src="{cover}?v={sha256(svg.encode()).hexdigest()[:16]}"' in readme
    assert "ARCHIVAL EDITION" not in readme
    assert "Colophon" not in readme
    assert readme.endswith("\n\x60\x60\x60\n")
    parsed = ET.fromstring(svg)
    labels = [str(element.get("id", "")) + str(element.get("aria-label", "")) for element in parsed.iter()]
    assert all(token not in label.casefold() for label in labels for token in ("ex-libris", "reticle", "seal"))
