"""Focused evidence and time-scope behavior for Phase 3 research leads."""

from analytics.prediction.gap_detectors import detect_gaps


def node(concept_id, problem_group="long_context"):
    return {"concept_id": concept_id, "problem_group": problem_group,
            "node_type": "mechanism", "domains": ["algorithm"]}


def edge(concept_id, org, unit, *, relation="adopts", month="2026-02", **fields):
    return dict(source=unit, target=concept_id, relation=relation, concept_id=concept_id,
                org=org, release_unit_id=unit, evidence_ids=[f"ev:{unit}:{relation}"],
                month=month, **fields)


def test_qualified_infra_missing_coverage_vs_observed_date_gap():
    l1 = {"nodes": [node("sparse")]}
    adoption = [edge("sparse", "A", "A1", open_weights=True),
                edge("sparse", " a ", "A2", flagship=True),
                edge("sparse", "B", "B1", flagship=True)]
    l2 = {"edges": adoption}
    result = detect_gaps(l1, l2, as_of="2026-04-01")
    infra, = [g for g in result["gaps"] if g["detector"] == "infra_lag"]
    assert infra["status"] == "needs_framework_inventory"
    assert infra["coverage"]["adopting_org_count"] == 2
    assert infra["coverage"]["framework_inventory_complete"] is False
    assert result["detectors"]["evidence_gap"]["lead_count"] == 1
    l2["edges"].append(edge("sparse", "Framework", "F1", relation="implements",
                            month="2026-04", mainstream_framework=True))
    replay = detect_gaps(l1, l2, as_of="2026-04-01")
    assert replay == result
    latest = detect_gaps(l1, l2, as_of="2026-05-01")
    dated, = [g for g in latest["gaps"] if g["detector"] == "infra_lag"]
    assert dated["status"] == "observed_date_gap"
    assert dated["coverage"]["observed_date_gap_months"] == 2


def test_design_space_and_common_public_comparison():
    l1 = {"nodes": [node("sparse"), node("hybrid"), node("ability")]}
    adoption = [edge("sparse", "A", "A1"), edge("hybrid", "B", "B1")]
    claims = [edge("ability", "A", "A1", relation="claims_capability"),
              edge("ability", "A", "A2", relation="claims_capability"),
              edge("ability", "B", "B1", relation="claims_capability")]
    l2 = {"edges": adoption + claims}
    result = detect_gaps(l1, l2, as_of="2026-04-01")
    design, = [g for g in result["gaps"] if g["detector"] == "design_space_divergence"]
    assert design["status"] == "sample_divergence"
    assert design["coverage"]["normalized_entropy"] == 1
    assert result["detectors"]["eval_lag"]["lead_count"] == 1
    l2["edges"].extend([
        edge("benchmark", "A", "A1", relation="evaluated_on", public_benchmark=True, capability_ids=["ability"]),
        edge("benchmark", "B", "B1", relation="evaluated_on", public_benchmark=True, capability_ids=["ability"]),
    ])
    assert detect_gaps(l1, l2, as_of="2026-04-01")["detectors"]["eval_lag"]["lead_count"] == 0


def test_baselines_only_include_dated_document_nonedges():
    def pair(u, v, scope, momentum):
        return {"source": u, "target": v, "scope": scope, "evidence_ids": ["ev:abc"],
                "first_seen_month": "2026-01", "last_seen_month": "2026-03",
                "momentum_score": momentum}
    l1 = {"edges": [pair("A", "C", "document", 0.2), pair("B", "C", "document", 0.4),
                    pair("A", "B", "section", 0.3)]}
    assert detect_gaps(l1, {}, as_of="2026-03-15")["baselines"] == []
    baseline, = detect_gaps(l1, {}, as_of="2026-04-01")["baselines"]
    assert (baseline["source"], baseline["target"]) == ("A", "B")
    assert baseline["common_neighbors"] == 1
    assert baseline["jaccard"] == 1
    assert baseline["adamic_adar"] > 1
    assert baseline["temporal_growth"] == 0.2
