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
