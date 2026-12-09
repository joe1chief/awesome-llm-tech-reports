"""Validate generated V2.2 routes and public data boundaries without a browser."""
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
OBS = DOCS / "observatory"
NAV = ("index.html", "landscape.html", "radar.html", "topics.html", "corpus.html")


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.links = []
        self.ids = set()
        self.assets = []
        self.in_nav = False
        self.feed(path.read_text())

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "nav":
            self.in_nav = a.get("aria-label") == "Observatory views"
        if self.in_nav and tag == "a":
            self.links.append((a.get("href"), a.get("aria-current")))
        if "id" in a:
            self.ids.add(a["id"])
        if tag in {"iframe", "script", "link"}:
            self.assets.append(a.get("src", a.get("href")))

    def handle_endtag(self, tag):
        if tag == "nav":
            self.in_nav = False


def test_five_views_have_consistent_navigation_and_a_live_status_strip():
    for name in NAV:
        page = Page(OBS / name)
        assert [url for url, _ in page.links] == list(NAV)
        assert [url for url, current in page.links if current == "page"] == [name]
        assert "status.html" in page.assets
        for asset in filter(None, page.assets):
            target = urlsplit(asset)
            if not target.scheme and not target.netloc:
                assert (OBS / target.path).is_file(), f"{name}: {asset}"
    assert [url for url, _ in Page(DOCS / "index.html").links] == [
        "observatory/", *(f"observatory/{name}" for name in NAV[1:])
    ]
    for filename, mount in (("index.html", "v22-overview"), ("landscape.html", "v22-star"),
                            ("topics.html", "observatory-briefs"), ("corpus.html", "v22-corpus")):
        assert mount in Page(OBS / filename).ids


def test_vendor_digest_and_only_explicit_local_chart_data():
    assets = OBS / "assets"
    expected = "bf4a223524e40b77c304bec67e1222cf551f14880cf42c69dc046558e11c07b1"
    assert sha256((assets / "echarts.min.js").read_bytes()).hexdigest() == expected
    assert (assets / "ECHARTS-LICENSE.txt").is_file()
    assert (assets / "ECHARTS-NOTICE.txt").is_file()
    for script in ("overview", "star", "radar", "technical-briefs"):
        source = (assets / f"{script}.js").read_text()
        assert "archival-observatory" in source and re.search(r"renderer:\s*'svg'", source)
    for p in (OBS / "atlas/data.json", OBS / "atlas/signals/crossing_watchlist.json",
              OBS / "atlas/signals/concept_trajectories.json", DOCS / "data/release-units.json"):
        assert json.loads(p.read_text())
    for page in (DOCS / "index.html", *(OBS / name for name in NAV)):
        assert not re.search(r"evidence pilot|\b15 sampled releases\b", page.read_text(), re.I)


def test_snapshot_evidence_and_template_references_remain_separate():
    data = json.loads((OBS / "atlas/data.json").read_text())
    docs = {doc["doc_id"] for doc in data["documents"]}
    assert data["metadata"]["normalized_counts"]["release_units"] == len(data["units"])
    assert all(row["verified_in_source"] is True and row["doc_id"] in docs
               and row["verbatim_quote"] for row in data["evidence"])
    assert all("evidence_ids" in row for row in data["facts"])
    assert len(data["briefTemplates"]["topics"]) >= 2
    legacy = json.loads((OBS / "topics.json").read_text())
    assert legacy["experiments"] and legacy["research_register"]
    for path in (OBS / "index.html", OBS / "topics.html"):
        text = path.read_text()
        assert "v22-reference" in text  # Preserve historic cites without using them as the core dataset.


def test_application_assets_do_not_embed_credentials():
    signature = re.compile(
        r"(?:\bsk-(?:proj-)?[A-Za-z0-9_-]{25,}|\bgh[pousr]_[A-Za-z0-9]{25,})"
    )
    paths = [*OBS.glob("*.html"), *OBS.glob("assets/*.js"), *DOCS.glob("js/*.js")]
    for p in paths:
        if p.name != "echarts.min.js":
            assert not signature.search(p.read_text()), p.name
