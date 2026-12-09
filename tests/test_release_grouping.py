"""Static catalog grouping and its canonical Fast Track source must travel together."""
from hashlib import sha256
from html.parser import HTMLParser
import json

from analytics.operations.fast_track import LIVE, PUBLIC_GROUPING, live_variants, publish_grouping
from analytics.normalization.build_release_units import CATALOG, ROOT
from report_catalog import read_catalog


class TimelineParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.events = []
        self.has_grouping_mount = False

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if attrs.get("id") == "timeline-release-grouping":
            self.has_grouping_mount = True
        if tag == "article" and attrs.get("class") == "timeline-event":
            self.events.append((attrs.get("data-release-id"), attrs.get("data-release-follow-up")))


def test_release_projection_is_reproducible_and_tracks_full_catalog(tmp_path):
    catalog_hash = sha256((ROOT / CATALOG).read_bytes()).hexdigest()
    manifest = json.loads((ROOT / LIVE / "manifest.json").read_text())
    assert manifest["catalog_sha256"] == catalog_hash
    assert sha256((ROOT / LIVE / "model_variants.jsonl").read_bytes()).hexdigest() == (
        manifest["output_sha256"]["model_variants.jsonl"]
    )
    variants = list(live_variants(ROOT))
    publish_grouping(tmp_path, catalog_hash, variants)
    generated = (tmp_path / PUBLIC_GROUPING).read_bytes()
    assert generated == (ROOT / PUBLIC_GROUPING).read_bytes()
    data = json.loads(generated)
    assert data["version"] == 1
    assert data["catalog_sha256"] == catalog_hash
    assert set(data["variants"]) == {row["id"] for row in read_catalog(ROOT)}
    assert data["variants"] == {
        row["variant_id"]: [row["release_unit_id"], row["variant_role"]] for row in variants
    }
    assert len(generated) < 100_000


def test_timeline_rows_are_bound_to_variant_ids_and_keep_followup_events():
    catalog = read_catalog(ROOT)
    parsed = TimelineParser()
    parsed.feed((ROOT / "docs/timeline.html").read_text())
    assert parsed.has_grouping_mount
    assert sorted(parsed.events) == sorted(
        (row["id"], flag)
        for row in catalog for flag in ["0", *(["1"] * len(row.get("release_events", [])))]
    )
