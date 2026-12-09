from copy import deepcopy
from pathlib import Path
from hashlib import sha256
import json

import pytest

from analytics.graph.build_graph import build_graph
from analytics.prediction.build_phase3 import assert_layer_boundaries, build, publish
from analytics.prediction.inputs import jsonl, prepared_inputs


ROOT = Path(__file__).resolve().parents[1]
CUTOFF = "2026-12-08"


@pytest.fixture(scope="module")
def sealed():
    with prepared_inputs(ROOT, as_of=CUTOFF) as (root, receipts):
        g = build_graph(root, CUTOFF)
        ev = jsonl(root / "data/extracted/evidence.jsonl")
        units = {d["release_unit_id"] for d in jsonl(root / "data/normalized/release_units.jsonl")}
        yield g, ev, units, receipts


def test_layer2_evidence_only_and_negative_controls(sealed):
    graph, evidence, units, _ = sealed
    assert_layer_boundaries(graph, evidence, units)
    assert graph["layer2"]["edges"]
    assert all(row["evidence_ids"] for row in graph["layer2"]["edges"])
    corrupted = deepcopy(graph)
    corrupted["layer2"]["edges"][0]["hypothesis_id"] = "hyp:forged"
    with pytest.raises(ValueError, match="Prediction or ungrounded"):
        assert_layer_boundaries(corrupted, evidence, units)
    corrupted = deepcopy(graph)
    corrupted["layer2"]["edges"][0]["evidence_ids"] = ["ev:forged"]
    with pytest.raises(ValueError, match="Prediction or ungrounded"):
        assert_layer_boundaries(corrupted, evidence, units)


def test_consolidated_pilot_and_unit_scoped_pairs(sealed):
    graph, _, _, receipts = sealed
    assert len(receipts) == 2
    assert graph["coverage"]["complete_documents"] == 40
    assert graph["coverage"]["eligible_release_units"] == 325
    assert all(len(set(e["release_unit_ids"])) == e["release_unit_count"] and
               1 <= e["org_count"] <= e["release_unit_count"] for e in graph["layer1"]["edges"])
    assert {e["scope"] for e in graph["layer1"]["edges"]} <= {"document", "section"}
    with pytest.raises(ValueError, match="before its recorded availability"):
        with prepared_inputs(ROOT, as_of="2026-12-07"):
            pytest.fail("future evidence exposed")


def test_snapshot_matches_rebuild_without_network(tmp_path):
    outputs, receipt, hyp = build(ROOT, as_of=CUTOFF)
    publish(ROOT, outputs, check=True)
    publish(tmp_path, outputs)
    publish(tmp_path, outputs, check=True)
    assert all(sha256((tmp_path / f).read_bytes()).hexdigest() == digest
               for f, digest in receipt["output_sha256"].items())
    assert not ({"predicted", "open_gap"} & {h["novelty_status"] for h in hyp["hypotheses"]})
    assert hyp["llm_generated_count"] == 0
    pinned = Path("data/snapshots") / CUTOFF / "manifest.json"
    with pytest.raises(ValueError, match="Immutable snapshot"):
        publish(tmp_path, {**outputs, pinned: json.dumps({"changed": True})})


def test_typed_edges_need_affirmative_in_scope_quote():
    from analytics.graph.typed_relations import attach_exact_relations

    def run(quote, **extra):
        graph = {"layer2": {"edges": [], "relation_counts": {}}}
        edge = {"relation":"trained_on","release_unit_id":"ru:demo","source":"ru:demo","source_label":"Demo",
                "target":"dataset:corpus_alpha","target_label":"Corpus Alpha","observed_on":CUTOFF,
                "evidence_ids":["ev:example"],**extra}
        attach_exact_relations(graph, [edge], evidence=[{"evidence_id":"ev:example","doc_id":"doc:1",
                               "verified_in_source":True,"source_type":"explicit_disclosure","verbatim_quote":quote}],
                               units=[{"release_unit_id":"ru:demo","name":"Demo","publisher":"Example"}],
                               variants=[{"release_unit_id":"ru:demo","name":"Demo","document_id":"doc:1"}],
                               concepts=[], as_of=CUTOFF, first_observed_date=CUTOFF)
        return graph["layer2"]["edges"]
    assert run("Demo was trained on Corpus Alpha.")[0]["relation"] == "trained_on"
    with pytest.raises(ValueError, match="explicit affirmative"):
        run("Demo was not trained on Corpus Alpha.")
    with pytest.raises(ValueError, match="unknown fields"):
        run("Demo was trained on Corpus Alpha.", prediction=True)
