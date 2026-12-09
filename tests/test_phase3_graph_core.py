"""Independent regression coverage for graph provenance, counting and time semantics."""

from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import shutil

import pytest

from analytics.graph.build_graph import _layout, _make_pair_edges, _months, build_graph

ROOT = Path(__file__).resolve().parents[1]


def test_sealed_real_inputs_reproducible_and_grounded():
    first = build_graph(ROOT, "2026-12-08")
    assert build_graph(ROOT, "2026-12-08") == first
    evidence = {
        row["evidence_id"]: row
        for row in map(json.loads, (ROOT / "data/extracted/evidence.jsonl").read_text().splitlines())
    }
    assert first["layer2"]["edges"]
    for edge in first["layer2"]["edges"]:
        assert edge["relation"] in {"adopts", "rejects_in_ablation", "evaluated_on"}
        assert edge["evidence_ids"]
        assert all(evidence[vid]["verified_in_source"] is True for vid in edge["evidence_ids"])
    assert first["coverage"]["release_units_with_graph_quote"] < first["coverage"]["eligible_release_units"]
    assert not build_graph(ROOT, "2024-01-01")["layer2"]["edges"]


def test_detect_byte_tampering(tmp_path):
    for directory in ("extracted", "normalized", "taxonomy"):
        shutil.copytree(ROOT / "data" / directory, tmp_path / "data" / directory)
    target = tmp_path / "data/extracted/facts.jsonl"
    target.write_bytes(target.read_bytes() + b"\n")
    with pytest.raises(ValueError, match="hash mismatch"):
        build_graph(tmp_path, "2026-12-08")


@pytest.mark.parametrize(
    ("bucket", "field", "value", "message"),
    [
        ("facts", "record_type", "hypothesis", "invalid Phase 2 adoption fact"),
        ("facts", "evidence_ids", ["ev:does-not-exist"], "invalid document/release/variant/evidence binding"),
        ("evidence", "verbatim_quote", "an unrelated replacement", "unverified Phase 2 evidence"),
    ],
)
def test_semantic_and_provenance_gate_even_if_output_hash_is_resealed(tmp_path, bucket, field, value, message):
    for directory in ("extracted", "normalized", "taxonomy"):
        shutil.copytree(ROOT / "data" / directory, tmp_path / "data" / directory)
    target = tmp_path / f"data/extracted/{bucket}.jsonl"
    rows = [json.loads(line) for line in target.read_text().splitlines()]
    rows[0][field] = value
    target.write_text("".join(json.dumps(row) + "\n" for row in rows))
    manifest_path = tmp_path / "data/extracted/manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["output_sha256"][target.relative_to(tmp_path).as_posix()] = sha256(target.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match=message):
        build_graph(tmp_path, "2026-12-08")


def test_duplicate_release_across_docs_and_sections_counts_once_by_scope_and_month():
    units = {"R1": {"publisher": "Org1"}, "R2": {"publisher": "Org1"}, "R3": {"publisher": "Org2"}}
    observed = {
        ("D1", "R1"): date(2026, 7, 1),
        ("D2", "R1"): date(2026, 8, 2),
        ("D3", "R2"): date(2026, 12, 1),
        ("D4", "R3"): date(2026, 12, 3),
    }
    scopes = {
        ("document", "D1", "R1", ()): {"a": {"e1"}, "b": {"e2"}},
        ("document", "D2", "R1", ()): {"a": {"e3"}, "b": {"e4"}},
        ("document", "D3", "R2", ()): {"a": {"e5"}, "b": {"e6"}},
        ("document", "D4", "R3", ()): {"a": {"e7"}, "b": {"e8"}},
        ("section", "D1", "R1", ("one",)): {"a": {"e1"}, "b": {"e2"}},
        ("section", "D2", "R1", ("two",)): {"a": {"e3"}, "b": {"e4"}},
    }
    windows = _months(date(2026, 12, 8))
    a, b = _make_pair_edges(scopes, observed, units, windows, {"document": 4, "section": 2})
    assert a["scope"] == "document"
    assert a["document_count"] == 4
    assert a["release_unit_count"] == 3
    assert a["org_count"] == 2
    assert a["first_seen_month"] == "2026-07"
    assert a["last_seen_month"] == "2026-12"
    assert list(a["monthly_release_unit_counts"].values()) == [1, 0, 0, 0, 0, 2]
    assert a["momentum_score"] == pytest.approx(2.5 / 17.5, abs=1e-6)
    assert b["scope"] == "section"
    assert b["release_unit_count"] == b["org_count"] == 1
    assert b["evidence_ids"] == ["e1", "e2", "e3", "e4"]


def test_layout_has_bounded_neighbor_motion_and_domain_quadrants():
    concepts = {"a": {"domains": ["data"]}, "b": {"domains": ["data"]}}
    after = _layout(
        {**concepts, "c": {"domains": ["evaluation"]}},
        [{"scope": "document", "source": "a", "target": "b", "release_unit_count": 5}],
    )
    before = _layout(concepts, [])
    for dimension in ("x", "y"):
        assert abs(after["a"][dimension] - before["a"][dimension]) <= .020001
        assert 0 < after["a"][dimension] < .5
        assert .5 < after["c"][dimension] < 1
