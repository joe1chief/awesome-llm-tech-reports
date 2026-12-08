import base64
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
        "MODELS": "2", "ARCHIVED PDFS": "1", "ORGANIZATIONS": "2", "COVERAGE": "2025.01–2026.04"
    }


def test_header_figures_are_deterministic_self_contained_and_linked():
    rows = read_catalog()
    figures = build_header_figs(rows)
    assert figures == build_header_figs(list(reversed(rows)))
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert readme.index("banner.svg") < readme.index("assets/badges/") < readme.index("fig1_overview.svg")
    for path, contents in figures.items():
        assert str(path) in readme
        svg = ET.fromstring(contents)
        if path.name == "ex-libris.svg":
            assert contents == (ROOT / "assets/source/ex-libris.svg").read_text(encoding="utf-8")
            continue
        assert svg.get("role") == "img"
        ids = {element.get("id") for element in svg.iter() if element.get("id")}
        for element in svg.iter():
            assert not element.tag.endswith("}text")
            if href := element.get("href"):
                if href.startswith("data:image/svg+xml;base64,"):
                    embedded = base64.b64decode(href.split(",", 1)[1], validate=True)
                    assert embedded == (ROOT / "docs/assets/ex-libris.svg").read_bytes()
                    ET.fromstring(embedded)
                else:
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
