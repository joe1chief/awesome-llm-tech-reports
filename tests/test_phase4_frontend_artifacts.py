"""Contract checks for the additive, static Observatory atlas."""
from html.parser import HTMLParser
import json
import re
from urllib.parse import urlsplit

import pytest

from analytics.publish_atlas import DEST, ROOT, build_atlas
from analytics.prediction.build_phase3 import json_text

ATLAS = ROOT / DEST.parent


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.targets = []
        self.ids = set()

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        self.targets += [(tag, attr[k]) for k in ("href", "src") if attr.get(k)]
        if "id" in attr:
            self.ids.add(attr["id"])


def test_atlas_is_exact_rebuild_from_verified_inputs():
    data = build_atlas()
    assert (ROOT / DEST).read_bytes() == json_text(data).encode()
    assert data["metadata"]["normalized_counts"]["release_units"] == len(data["units"])
    assert data["metadata"]["normalized_counts"]["documents"] == len(data["documents"])
    assert data["metadata"]["schema_version"] == 1
    evidence = {e["evidence_id"] for e in data["evidence"] if e["verified_in_source"]}
    assert all(set(e["evidence_ids"]) <= evidence for e in data["technical_kg"]["edges"])
    assert all("hypothesis_id" not in e for e in data["technical_kg"]["edges"])
    assert len((ROOT / DEST).read_bytes()) < 1_100_000


def test_atlas_routes_and_data_paths_resolve():
    page = Links()
    page.feed((ATLAS / "index.html").read_text())
    routes = {"overview", "landscape", "matrix", "evolution", "radar", "compare", "briefs"}
    assert routes <= {url[1:] for _, url in page.targets if url.startswith("#")}
    assert "atlas-view" in page.ids
    for _, target in page.targets:
        p = urlsplit(target)
        if p.path:
            assert not p.scheme and not p.netloc
            local = ATLAS / p.path
            assert (local / "index.html" if local.is_dir() else local).is_file(), target
    script = (ATLAS / "atlas.js").read_text()
    technical_inputs = set(re.findall(r"""\bjson\(['"]([^'"]+\.json)['"]\)""", script))
    assert technical_inputs == {"./data.json", "../topics.json", "../../data/catalog-version.json"}
    for path in technical_inputs:
        assert isinstance(json.loads((ATLAS / path).read_bytes()), dict), path
    modules = set(re.findall(r"""\bimport\(['"]([^'"]+\.js)['"]\)""", script))
    assert all((ATLAS / module).is_file() for module in modules)
    index = (ROOT / "docs/index.html").read_text()
    assert all(link in index for link in ("observatory/atlas/", "observatory/atlas/#compare",
                                          "observatory/landscape.html", "observatory/corpus.html",
                                          "observatory/topics.html"))


def test_brief_template_slots_are_complete_and_reference_seeded_concepts():
    data = json.loads((ROOT / DEST).read_bytes())
    terms = {c["concept_id"] for c in data["taxonomy"]}
    groups = {c["problem_group"] for c in data["taxonomy"]}
    legacy = json.loads((ATLAS.parent / "topics.json").read_bytes())
    legacy_cases = {t["id"]: {c["id"] for c in t["cases"]} for t in legacy["topics"]}
    templates = data["briefTemplates"]
    assert templates["schema_version"] == 1
    assert {x["id"] for x in templates["topics"]} == {
        "inference-efficiency-long-context", "agentic-post-training-evaluation",
    }
    for topic in templates["topics"]:
        assert topic["title"].strip()
        assert len(topic["slots"]) == 4
        assert len({s["id"] for s in topic["slots"]}) == len(topic["slots"])
        for s in topic["slots"]:
            assert s["title"].strip()
            assert s.get("concept_ids") or s.get("problem_groups") or s.get("case_ids")
            assert set(s.get("concept_ids", ())) <= terms, s["id"]
            assert set(s.get("problem_groups", ())) <= groups, s["id"]
            assert set(s.get("case_ids", ())) <= legacy_cases[topic["legacy_topic"]], s["id"]
    script = (ATLAS / "briefs.js").read_text()
    assert "briefTemplates" in script and "briefSlot" in script and "Not Disclosed" in script


def test_cannot_rebuild_with_unsealed_graph(tmp_path):
    import shutil

    for rel in ("data/graph", "data/hypotheses", "data/snapshots"):
        shutil.copytree(ROOT / rel, tmp_path / rel)
    graph = tmp_path / "data/graph/technical_kg.json"
    graph.write_bytes(graph.read_bytes() + b" ")
    with pytest.raises(ValueError, match="output changed"):
        build_atlas(tmp_path)
