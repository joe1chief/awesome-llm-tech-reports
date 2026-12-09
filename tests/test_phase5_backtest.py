from datetime import date, timedelta

import pytest

from analytics.evaluation.backtest_prediction import (
    BASELINES, EVIDENCE, EXTRACTION, GRAPH, PROOF, TAXONOMY,
    canonical, digest, evaluate, features, load_snapshot, measure, report,
)


def frozen(tmp, day, nodes, edges, sources, *, taxonomy="a" * 64, captured_at=None):
    directory = tmp / "data/snapshots" / day
    directory.mkdir(parents=True)
    at = captured_at or (day + "T12:00:00Z")
    graph = {
        "as_of": day,
        "nodes": [{"concept_id": n} for n in nodes],
        "edges": [
            {"scope": "document", "source": a, "target": b, "evidence_ids": [ev],
             "momentum_score": slope, "release_unit_count": 1}
            for a, b, ev, slope in edges
        ],
    }
    docs = {k: {"source_sha256": digest(k), "observed_at": observed} for k, observed in sources.items()}
    digests = {TAXONOMY: taxonomy, EVIDENCE: "b" * 64, EXTRACTION: "c" * 64}
    manifest = {
        "snapshot_date": day, "schema_version": 1,
        "cutoff_exclusive_utc": (date.fromisoformat(day) + timedelta(days=1)).isoformat() + "T00:00:00Z",
        "availability_basis": "prospective_first_observation; fixture",
        "input_receipts": [{"observed_at": min(sources.values())}],
        "input_sha256": digests, "output_sha256": {GRAPH: digest(canonical(graph))},
    }
    idx = {
        "schema_version": 1, "snapshot_manifest_sha256": digest(canonical(manifest)),
        "captured_at": at, "taxonomy_ids": ["a", "b", "c", "d"], "input_sha256": digests,
        "documents": docs, "evidence": {ev: {"doc_id": ev, "source_sha256": digest(ev)} for _, _, ev, _ in edges},
    }
    for filename, value in (
        ("manifest.json", manifest), ("bundle.json", {"schema_version": 1, "snapshot_date": day, "artifacts": {GRAPH: graph}}),
        (PROOF, {"source_index": idx, "source_index_sha256": digest(canonical(idx))}),
    ):
        (directory / filename).write_text(canonical(value))
    return directory


def inputs(tmp_path):
    first, second = "2026-01-01", "2026-01-10"
    sources = {"original": first + "T09:00:00Z"}
    old_edges = [("a", "b", "original", 2), ("b", "c", "original", 1)]
    before = frozen(tmp_path, first, ["a", "b", "c"], old_edges, sources)
    after = frozen(tmp_path, second, ["a", "b", "c", "d"],
                   old_edges + [("a", "c", "new", 1), ("a", "d", "new", 1)],
                   {**sources, "new": second + "T08:00:00Z"})
    return before, after


def test_future_graph_does_not_define_candidates_and_all_baselines(tmp_path):
    d1, d2 = inputs(tmp_path)
    base, end = load_snapshot(d1), load_snapshot(d2)
    assert set(features(base)) == {("a", "c")}
    assert features(base)[("a", "c")][:3] == (2, 1, 1)
    result = evaluate(base, end)
    assert result["positive_events"] == 1
    assert set(result["metrics"]) == set(BASELINES)
    assert all(m["top"][10] == {"n": 1, "tp": 1, "precision": 1, "recall": 1}
               and m["pr_auc"] == 1 for m in result["metrics"].values())
    text, data = report(tmp_path)
    assert data == result and "Frozen candidates: 1" in text


def test_backdating_and_mutable_inputs_fail_closed(tmp_path):
    d1, _ = inputs(tmp_path)
    (d1 / "bundle.json").write_text((d1 / "bundle.json").read_text().replace('"source":"a"', '"source":"d"'))
    with pytest.raises(ValueError, match="digest mismatch"):
        load_snapshot(d1)
    future = frozen(tmp_path, "2026-01-09", ["a", "b"], [("a", "b", "ev", 0)],
                    {"ev": "2026-01-11T00:00:00Z"})
    with pytest.raises(ValueError, match="postdates"):
        load_snapshot(future)


def test_exclude_ambiguous_old_source_and_reject_vocab_drift(tmp_path):
    d1, _ = inputs(tmp_path)
    base = load_snapshot(d1)
    timestamp = "2026-01-01T09:00:00Z"
    later = frozen(tmp_path, "2026-01-11", ["a", "b", "c"], [("a", "c", "original", 1)],
                   {"original": timestamp})
    result = evaluate(base, load_snapshot(later))
    assert result["excluded_ambiguous_positives"] == 1
    assert result["positive_events"] == 0
    drift = frozen(tmp_path, "2026-01-12", ["a", "b", "c"], [("a", "c", "original", 1)],
                   {"original": timestamp}, taxonomy="d" * 64)
    with pytest.raises(ValueError, match="taxonomy changed"):
        evaluate(base, load_snapshot(drift))


def test_rank_ties_group_pr_auc_and_unknown_recall():
    results = measure([(1, ("a", "b"), True), (1, ("a", "c"), False), (0, ("a", "d"), True)])
    assert results["pr_auc"] == pytest.approx(0.5 * 0.5 + 0.5 * (2 / 3))
    assert results["top"][10] == {"n": 3, "tp": 2, "precision": 2 / 3, "recall": 1}
    none = measure([(0, ("a", "b"), False)])
    assert none["top"][50]["recall"] is None and none["pr_auc"] is None


def test_one_cutoff_is_not_evaluable(tmp_path):
    frozen(tmp_path, "2026-01-01", ["a", "b"], [("a", "b", "ev", 1)], {"ev": "2026-01-01T09:00:00Z"})
    text, result = report(tmp_path)
    assert result == {"status": "not_evaluable"} and "**N/A**" in text


def test_capture_existing_fixture_preserves_digested_versions(tmp_path):
    from shutil import copytree

    from analytics.evaluation.backtest_prediction import ROOT, capture
    from analytics.prediction.inputs import prepared_inputs

    target = tmp_path / "2026-12-08"
    copytree(ROOT / "data/snapshots" / target.name, target)
    with prepared_inputs(ROOT, as_of=target.name) as (work, _):
        capture(target, work, captured_at="2026-12-08T18:00:00Z")
        assert (target / PROOF).is_file()
        capture(target, work, captured_at="2026-12-08T18:00:00Z")
        with pytest.raises(ValueError, match="already exists"):
            capture(target, work, captured_at="2026-12-08T18:01:00Z")
    receipt = load_snapshot(target)
    assert receipt["documents"] and receipt["evidence"] and receipt["edges"]
