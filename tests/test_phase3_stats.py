import json

from analytics.statistics.build_stats import build_stats


def _write(tmp_path, relative, rows):
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def test_phase3_stats_uses_only_eligible_release_units_and_checked_evidence(tmp_path):
    _write(tmp_path, "data/normalized/release_units.jsonl", [
        {"release_unit_id": uid, "first_catalog_date": when, "publisher": "Lab"}
        for uid, when in [("u", "2026-01"), ("v", "2026-02-01"), ("w", "2026-02"), ("x", "unknown")]
    ])
    _write(tmp_path, "data/normalized/model_variants.jsonl", [
        {"variant_id": vid, "release_unit_id": uid, "released_on": when, "document_id": did}
        for vid, uid, when, did in [
            ("v1", "u", "2026-01", "d1"), ("v2", "u", "2026-01", "d1"),
            ("v3", "v", "2026-02-01", "d2"),
            ("late", "u", "2026-01", "late_d"),
        ]
    ])
    _write(tmp_path, "data/normalized/documents.jsonl", [
        {"doc_id": "d1", "disclosure_tier": "tier_2_system_card_or_blog"},
        {"doc_id": "d2", "disclosure_tier": "tier_4_stub_or_empty"},
        {"doc_id": "late_d", "disclosure_tier": "tier_1_full_report", "published_date": "2026-03-01"},
    ])
    _write(tmp_path, "data/extracted/evidence.jsonl", [
        {"evidence_id": eid, "doc_id": did, "verbatim_quote": "Quote.", "verified_in_source": verified}
        for eid, did, verified in [("e1", "d1", True), ("e2", "d2", True), ("e3", "d1", False),
                                   ("late_e", "late_d", True)]
    ])
    (tmp_path / "data/taxonomy").mkdir()
    (tmp_path / "data/taxonomy/seed_taxonomy.yaml").write_text(json.dumps({
        "concepts": [{"concept_id": "c1", "domains": ["algorithm"]},
                     {"concept_id": "c2", "domains": ["data"]}],
    }))
    _write(tmp_path, "data/extracted/facts.jsonl", [
        {"record_type": "adoption_fact", "doc_id": did, "release_unit_id": uid,
         "concept_id": cid, "stance": stance, "evidence_ids": [eid]}
        for did, uid, cid, stance, eid in [
            ("d1", "u", "c1", "adopted_production", "e1"), ("d2", "v", "c1", "baseline_compared", "e2"),
            ("d1", "u", "c2", "adopted_production", "e3"),
            ("late_d", "u", "c2", "adopted_production", "late_e"),
        ]
    ])
    _write(tmp_path, "data/extracted/experiments.jsonl", [
        {"record_type": "experiment", "doc_id": "d1", "release_unit_id": "u", "variant_id": vid,
         "metric": metric, "value": value, "unit": unit, "conditions": scope, "evidence_ids": [eid]}
        for vid, metric, value, unit, scope, eid in [
            ("v1", "total_params", 111, "parameters", {}, "e1"),
            ("v2", "total_params", 111, "parameters", {}, "e1"),
            ("v1", "active_params", 112, "parameters", {}, "e1"),
            ("v1", "total_params", 100, "parameters", {"parameter_scope": "learnable"}, "e1"),
            ("v1", "context_length", 5000, "tokens", {}, "e3"),
        ]
    ])
    edges = [
        {"relation": "adopts", "release_unit_id": uid, "concept_id": cid, "evidence_ids": [eid]}
        for uid, cid, eid in [("u", "c1", "e1"), ("u", "c1", "e1"), ("v", "c1", "e2"),
                              ("u", "c2", "late_e"), ("u", "c2", "e3")]
    ]
    result = build_stats(tmp_path, layer2={"edges": edges}, as_of="2026-02-04")

    assert result["methodology"]["N"] == 2
    disclosure = {(r["domain"], r["disclosure_tier"]): r for r in result["disclosure_matrix"]}
    assert disclosure["algorithm", "tier_2_system_card_or_blog"]["observed"] == 1
    assert disclosure["algorithm", "tier_4_stub_or_empty"]["observed"] == 1
    assert disclosure["algorithm", "tier_1_full_report"]["N"] == 0
    assert disclosure["data", "tier_2_system_card_or_blog"]["unknown"] == 1

    quarters = {r["domain"]: r for r in result["adoption_trends"]["quarterly"]}
    assert quarters["algorithm"]["N"] == 2
    assert quarters["algorithm"]["observed"] == 1
    assert quarters["algorithm"]["unknown"] == 1
    assert quarters["data"]["observed"] == 0

    measured = [r for r in result["numeric_trends"] if r["observed"]]
    assert len(measured) == 1
    assert measured[0]["conditions"] == {"parameter_scope": "learnable"}
    assert measured[0]["median"] == 100
    assert result["methodology"]["ambiguous_numeric_unit_metric_scopes_excluded"] == 2

    assert result == build_stats(tmp_path, layer2={"edges": list(reversed(edges))}, as_of="2026-02-04")
