from copy import deepcopy

import pytest

from report_observatory import DATA, load
from report_observatory_topics import build, render


def test_topic_pack_checks_real_anchors_and_keeps_metrics_scoped():
    result = build(load(DATA / "topics.json"), load(DATA / "corpus.json"), b"catalog")
    assert [len(t["cases"]) for t in result["topics"]] == [3, 4]
    assert all("/blob/" in row["source"] for t in result["topics"] for row in t["cases"])
    html = render(result)
    assert "No cross-report ranking" in html and "16 ms is the analytical lower-limit" in html
    assert "88.9%" in html and "79.9%" in html and "Terminus-2" in html


def test_invalid_quote_rejects_the_topic_snapshot():
    data = deepcopy(load(DATA / "topics.json"))
    data["topics"][0]["cases"][0]["anchors"][0]["quote"] = "not a quote from the source"
    with pytest.raises(ValueError, match="excerpt not found"):
        build(data, load(DATA / "corpus.json"), b"catalog")
