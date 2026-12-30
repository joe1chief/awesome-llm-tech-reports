"""Phase 6 publication contract and anti-leakage regression gates."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess

import pytest

from analytics.extraction.taxonomy import load_taxonomy
from analytics.signals.build_signal_layer import FILES, HOT, MAX_HOT, ROOT, WEB, compact_coverage, verify_hot
from analytics.signals.map_concepts import citation_velocity_pit, match_concepts


def test_coverage_counts_the_restored_index_and_keeps_the_actual_weekly_window():
    prior = {"since": "2026-12-17", "until": "2026-12-30", "total_cached_papers": 1, "papers_in_window": 1}
    papers = [{"published_v1_date": d} for d in ("2023-12-12", "2026-12-17", "2026-12-30")]
    coverage = compact_coverage(prior, papers, [], [])
    assert coverage["total_cached_papers"] == coverage["arxiv_papers"] == 3
    assert coverage["papers_in_window"] == 2


def test_short_dsa_requires_technical_context():
    taxonomy = load_taxonomy(ROOT / "data/taxonomy/seed_taxonomy.yaml")
    wanted = next(r["concept_id"] for r in taxonomy["concepts"]
                  if "DSA" in r["aliases"])
    assert wanted in match_concepts(taxonomy, "DSA for sparse attention", "Long-context token selection.")
    assert wanted not in match_concepts(taxonomy, "DSA for neurovascular surgery", "Digital subtraction angiography.")
    assert wanted not in match_concepts(taxonomy, "DSA course", "Data structures and algorithms.")


def test_point_in_time_ignores_current_year_future_and_total():
    class NoFuture(dict):
        def get(self, key, fallback=None):
            if key == "cited_by_count":
                raise AssertionError("exposed future citation bucket")
            return super().get(key, fallback)

    row = {"observed_at":"2026-03-15T00:00:00Z","cited_by_count":999_999,
           "counts_by_year":[{"year":2025,"cited_by_count":12},
                             NoFuture(year=2026,cited_by_count=99),
                             NoFuture(year=2027,cited_by_count=777)]}
    assert citation_velocity_pit(row,"2026-06-01T23:59:59Z") is not None
    assert citation_velocity_pit(row,"2025-06-01T23:59:59Z") is None


def test_seal_rejects_changed_site_and_outsize_assets(tmp_path):
    for path in (HOT,WEB,Path("data/snapshots")):
        (tmp_path/path).mkdir(parents=True)
    digest={}
    for name in FILES:
        raw=json.dumps({"as_of":"2026-12-09","schema_version":1}).encode()
        for path in (HOT,WEB):
            (tmp_path/path/name).write_bytes(raw)
        digest[name]=sha256(raw).hexdigest()
    p=tmp_path/"data/snapshots/crossing_2026-12-09.json"
    p.write_text(json.dumps({"files":digest}))
    verify_hot(tmp_path)
    (tmp_path/WEB/FILES[0]).write_text("{}")
    with pytest.raises(ValueError,match="diverge"):
        verify_hot(tmp_path)
    big=b" "*MAX_HOT
    for path in (HOT,WEB):
        (tmp_path/path/FILES[0]).write_bytes(big)
    with pytest.raises(ValueError,match="oversized"):
        verify_hot(tmp_path)


def test_no_cold_raw_files_tracked_and_export_matches_site():
    status=subprocess.check_output(["git","ls-files","--",".cache/signal_layer"],cwd=ROOT)
    assert not status
    verify_hot()
    for path in (ROOT/HOT).glob("*.json"):
        raw=path.read_bytes()
        assert b'"abstract":' not in raw and b'"api_key":' not in raw
        if path.name==FILES[0]:
            assert b'"probability":' not in raw


def test_observation_only_event_is_censored_not_a_new_crossing():
    from datetime import date
    from analytics.evaluation.backtest_crossing import _classify

    target = "lab_to_infra"
    scope = {target:{"complete":True,"scope_id":"fixture-reviewed","since":"2026-01-01"}}
    start, end = date(2026,1,1), date(2026,7,1)
    row = {"concept_id":"a","target":target,"actor_id":"framework","verified":True,
           "event_date_verified":False,"event_date":"2026-06-01","observed_at":"2026-06-01T00:00:00Z",
           "evidence_ids":["fixture-quote"]}
    labels, leads, _, _ = _classify(start,end,{"coverage":scope,"events":[]},
                                     {"coverage":scope,"events":[row]},{"a":{}},target)
    assert labels == {} and leads == {}
