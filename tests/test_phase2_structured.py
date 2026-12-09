"""Contract, admission and cost-free integration tests for the structured preview."""

from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path

import pytest

from analytics.extraction.llm_extractor import Budget, Config, Extractor
from analytics.extraction.structured import STAGES, extract_structured, shape_ok, wire_schema
from analytics.extraction.taxonomy import load_taxonomy
from analytics.normalization.institutions import PATH

ROOT = Path(__file__).resolve().parents[1]
TAX = load_taxonomy(ROOT / "data/taxonomy/seed_taxonomy.yaml")
CONCEPT = next(row["concept_id"] for row in TAX["concepts"] if "GQA" in row["aliases"])
UNIT = "ru:test"
SCOPE = [{"release_unit_id": UNIT, "variant_id": "m:test", "name": "TestModel", "publisher": "DeepSeek"}]
DOC = {
    "doc_id": "doc:test", "source_url": "https://example.test/report.pdf", "source_sha256": "1" * 64,
    "doc_text_hash": "2" * 64, "parser_version": "test", "source_kind": "archived_pdf",
    "sections": [
        {"section_id": "s1", "text": "We use grouped-query attention in our released TestModel.",
         "section_path": ["Architecture"], "page": 1},
        {"section_id": "s2", "text": "TestModel scored 72 percent on TestBench with zero-shot evaluation.",
         "section_path": ["Results"], "page": 2},
        {"section_id": "s3", "text": "The model has 9 billion total parameters and the active parameters are 7 billion parameters.",
         "section_path": ["Specs"], "page": 3},
        {"section_id": "s4", "text": "Related work uses grouped-query attention in a prior model.",
         "section_path": ["Related work"], "page": 4},
    ],
}
CONFIG = Config("mock", "https://api.openai.com/v1", "gpt-6-luna", Decimal("0.10"), Decimal("0.50"))
USAGE = {"prompt_tokens": 80, "completion_tokens": 20}


def ev(index, quote=None):
    s = DOC["sections"][index]
    return {"section_id": s["section_id"], "section_path": " / ".join(s["section_path"]),
            "page": s["page"], "verbatim_quote": quote or s["text"]}


def adoption(anchor=None):
    return {"concept_id": CONCEPT, "stance": "adopted_production", "source_type": "explicit_disclosure",
            "training_stage": "inference_serving", "scope_or_condition": None, "evidence": anchor or ev(0)}


def stage1(facts=None):
    unknown = {"value": None, "source_type": "unknown", "evidence": None}
    specs = {name: {**unknown, "raw_value": None} for name in
             ["total_params_b", "active_params_b", "context_window_tokens", "pretraining_tokens_t"]}
    specs.update(architecture_family=unknown, training_precision=unknown, open_weights=unknown,
                 modalities_in=[], modalities_out=[])
    return {"doc_id": DOC["doc_id"], "release_unit_id": UNIT, "model_specs": specs,
            "disclosure_tier_assessment": "tier_1_full_report", "organizations": ["deepseek"],
            "unmapped_organizations": [], "concept_adoptions": [adoption()] if facts is None else facts}


def stage2(rows=()):
    return {"doc_id": DOC["doc_id"], "release_unit_id": UNIT, "candidate_concepts": [],
            "framework_implementations": [], "experiments": list(rows)}


def metric(**overrides):
    return {"experiment_type": "benchmark_score", "subject_variant": "TestModel", "benchmark_or_task": "TestBench",
            "related_concept_ids": [CONCEPT], "metric_name": "score", "metric_value": 72, "metric_unit": "percent",
            "eval_protocol": "zero-shot evaluation", "baseline_name": None, "baseline_value": None,
            "limitations_or_conditions": None, "source_type": "explicit_disclosure",
            "evidence": ev(1), **overrides}


def repair(**values):
    r = {"item_index": 0, "action": "fix", "reason": "checked", "fixed_section_id": None,
         "fixed_verbatim_quote": None, "fixed_stance": None, "fixed_numeric_value": None}
    return {"repairs": [{**r, **values}]}


def run(tmp, responses, *, budget="1"):
    calls = []

    def fake(_, body):
        envelope = body["response_format"]
        assert envelope["type"] == "json_schema" and envelope["json_schema"]["strict"] is True
        calls.append((envelope["json_schema"]["name"], json.loads(body["messages"][1]["content"])))
        assert len(calls) <= len(responses)
        return responses[len(calls) - 1], USAGE, None

    cost = Budget(budget)
    out = extract_structured(Extractor(tmp, CONFIG, cost, transport=fake), DOC, SCOPE, TAX, ROOT / PATH)
    return out, calls, cost


def test_strict_shapes_and_runtime_enumerations():
    for stage in STAGES:
        wire = wire_schema(stage, TAX, ["deepseek"])
        assert set(wire) == {"name", "strict", "schema"}

        def check(node):
            if isinstance(node, dict):
                if node.get("type") == "object":
                    assert node["additionalProperties"] is False and set(node["required"]) == set(node["properties"])
                for value in node.values():
                    check(value)
            elif isinstance(node, list):
                for value in node:
                    check(value)
        check(wire)

    wire = wire_schema("stage1", TAX, ["deepseek"])["schema"]
    typed = stage1()
    assert len(wire["properties"]["concept_adoptions"]["items"]["properties"]["concept_id"]["enum"]) == 91
    assert shape_ok(typed, wire, wire["$defs"])
    assert not shape_ok({**typed, "extra": True}, wire, wire["$defs"])
    assert not shape_ok(stage1([{**adoption(), "concept_id": "invented"}]), wire, wire["$defs"])
    assert not shape_ok({**typed, "organizations": ["invented"]}, wire, wire["$defs"])


def test_success_model_calls_revalidate_same_path_cache(tmp_path):
    cases = [stage1(), stage2([metric()])]
    (rows, review, stats, error), calls, cost = run(tmp_path, cases)
    assert error is None and cost.calls == 2
    assert [name for name, _ in calls] == ["stage1_closed_set_extraction", "stage2_open_and_experiments"]
    assert calls[1][1]["stage1_concept_ids"] == [CONCEPT]
    assert calls[0][1]["sections"][0]["page"] == 1
    assert len(rows["facts"]) == len(rows["experiments"]) == 1 and not rows["rejected"]
    assert review[-1]["catalog_bindings"][0]["institution_id"] == "deepseek"
    again, second, free = run(tmp_path, [], budget="0")
    assert again == (rows, review, stats, error) and not second and free.cache_hits == 2


def test_misanchored_quote_uses_repair_not_automatic_fulltext_match(tmp_path):
    bad = stage1([adoption(ev(1, DOC["sections"][0]["text"]))])
    (rows, _, stats, error), calls, _ = run(tmp_path, [bad, repair(fixed_section_id="s1"), stage2()])
    assert error is None and len(rows["facts"]) == 1 and stats["repair_calls"] == 1
    assert calls[1][1]["failed_items"][0]["source_section"]["section_id"] == "s1"
    assert rows["evidence"][0]["section_id"] == "s1"
    (_, _, stats, error), calls, _ = run(tmp_path / "bad", [bad, repair()])
    assert error == "stage1_gate_blocked" and stats["stage2_blocked"] and len(calls) == 2


def test_repairs_do_not_admit_fuzzy_or_related_work(tmp_path):
    for name, anchor in (("fuzzy", ev(0, DOC["sections"][0]["text"].replace("released", "unreleased"))),
                         ("related", ev(3))):
        (rows, _, stats, error), calls, _ = run(tmp_path / name, [stage1([adoption(anchor)]), repair()])
        assert error == "stage1_gate_blocked" and len(calls) == 2 and stats["repair_calls"] == 1
        assert not rows["facts"] and not rows["evidence"]
        assert rows["rejected"]


def test_repair_cannot_inject_unrequested_stance_or_use_twice(tmp_path):
    bad = stage1([adoption(ev(0, "We use grouped-query attention for impossible fabricated results."))])
    options = [bad, repair(fixed_verbatim_quote=DOC["sections"][0]["text"]), stage2([metric(metric_value=92)])]
    (rows, _, stats, error), calls, _ = run(tmp_path, options)
    assert error == "stage2_items_quarantined" and len(calls) == 3 and stats["repair_calls"] == 1
    assert rows["facts"] and not rows["experiments"] and rows["rejected"]
    edited = repair(fixed_verbatim_quote=DOC["sections"][0]["text"], fixed_stance="cited_only")
    (rows, _, _, error), _, _ = run(tmp_path / "injected", [bad, edited])
    assert error == "stage1_gate_blocked" and not rows["facts"]


def test_numeric_stage1_guard_and_unknown_values(tmp_path):
    p = stage1([])
    p["model_specs"]["total_params_b"] = {"value": 9, "raw_value": "9 billion total parameters",
                                        "source_type": "explicit_disclosure", "evidence": ev(2)}
    p["model_specs"]["active_params_b"] = {"value": 12, "raw_value": "7 billion parameters",
                                         "source_type": "explicit_disclosure", "evidence": ev(2)}
    (rows, _, stats, error), _, _ = run(tmp_path, [p, repair(fixed_numeric_value=7), stage2()])
    assert error is None and stats["repair_calls"] == 1
    assert {r["metric"]: r["value"] for r in rows["experiments"]} == {
        "total_params": 9_000_000_000, "active_params": 7_000_000_000,
    }
    q = deepcopy(p)
    q["model_specs"]["total_params_b"]["source_type"] = "unknown"
    (rows, _, _, error), _, _ = run(tmp_path / "unknown", [q, {"repairs": []}])
    assert error == "stage1_gate_blocked" and any(r["code"] == "unknown_spec_has_claim" for r in rows["rejected"])


def test_budget_and_unexpected_provider_shape_fail_closed(tmp_path):
    (rows, _, _, error), calls, cost = run(tmp_path, [], budget="0")
    assert not any(rows[k] for k in rows) and not calls and cost.calls == 0 and "budget" in error
    (rows, _, _, error), calls, _ = run(tmp_path / "bad", [{**stage1(), "release_unit_id": "ru:other"}])
    assert error == "stage1_response_rejected" and len(calls) == 1 and not rows["facts"]


@pytest.mark.parametrize("other", [
    {"source_type": "external_estimate", "stance": "adopted_production"},
    {"source_type": "conflict", "stance": "adopted_production"},
])
def test_secondary_evidence_never_enters_first_party_adoption(tmp_path, other):
    (rows, _, _, error), _, _ = run(tmp_path, [stage1([{**adoption(), **other}]), {"repairs": []}])
    assert error == "stage1_gate_blocked" and not rows["facts"]


def test_pdf_dehyphenation_preserves_literal_evidence_span(tmp_path):
    patched = deepcopy(DOC)
    patched["sections"][0]["text"] = DOC["sections"][0]["text"].replace("attention", "atten-\ntion")
    bodies = iter([stage1(), stage2()])
    out, _, _, error = extract_structured(
        Extractor(tmp_path, CONFIG, Budget("1"), transport=lambda *_: (next(bodies), USAGE, None)),
        patched, SCOPE, TAX, ROOT / PATH)
    assert error is None and out["evidence"][0]["verbatim_quote"] == patched["sections"][0]["text"]
    assert out["facts"]


def test_verified_but_mutually_impossible_numeric_claims_are_quarantined(tmp_path):
    patched = deepcopy(DOC)
    raw = "The model has 9 billion total parameters and the active parameters are 12 billion parameters."
    patched["sections"][2]["text"] = raw
    p = stage1([])
    p["model_specs"]["total_params_b"] = {"value": 9, "raw_value": "9 billion total parameters",
                                        "source_type": "explicit_disclosure", "evidence": ev(2, raw)}
    p["model_specs"]["active_params_b"] = {"value": 12, "raw_value": "12 billion parameters",
                                         "source_type": "explicit_disclosure", "evidence": ev(2, raw)}
    bodies = iter([p, {"repairs": []}])
    out, _, stats, error = extract_structured(
        Extractor(tmp_path, CONFIG, Budget("1"), transport=lambda *_: (next(bodies), USAGE, None)),
        patched, SCOPE, TAX, ROOT / PATH)
    assert error == "stage1_gate_blocked" and not out["experiments"] and stats["repair_calls"] == 1
    assert {r["code"] for r in out["rejected"]} == {"active_params_exceed_total"}


def test_stage2_waits_for_every_stage1_chunk(tmp_path, monkeypatch):
    monkeypatch.setattr("analytics.extraction.structured.chunks", lambda sections: [sections[:3], sections[3:]])
    bad = stage1([adoption(ev(3))])
    (rows, _, stats, error), calls, _ = run(tmp_path, [stage1(), bad, {"repairs": []}])
    assert [x[0] for x in calls] == ["stage1_closed_set_extraction", "stage1_closed_set_extraction", "phase2_repair"]
    assert error == "stage1_gate_blocked" and stats["stage2_blocked"] and rows["facts"]


def test_open_set_rejects_seed_alias_even_when_proposed_name_is_novel(tmp_path):
    p2 = stage2()
    p2["candidate_concepts"].append({
        "proposed_canonical_name": "invented name", "observed_aliases": ["GQA"], "domains": ["algorithm"],
        "node_type": "mechanism", "nearest_problem_group": None, "stance": "adopted_production",
        "short_definition": "a new name", "why_not_in_seed": "proposed for review", "evidence": ev(0),
    })
    (rows, _, _, error), calls, _ = run(tmp_path, [stage1(), p2, {"repairs": []}])
    assert error == "stage2_items_quarantined" and len(calls) == 3 and not rows["candidates"]
    assert rows["rejected"][0]["code"] == "candidate_already_in_taxonomy"


def test_two_numbers_in_one_result_are_not_interchangeable(tmp_path):
    patched = deepcopy(DOC)
    quote = "TestModel scored 60 percent on TestBench with zero-shot evaluation, compared with 72 percent for Another."
    patched["sections"][1]["text"] = quote
    bodies = iter([stage1(), stage2([metric(evidence=ev(1, quote))]), {"repairs": []}])
    out, _, _, error = extract_structured(
        Extractor(tmp_path, CONFIG, Budget("1"), transport=lambda *_: (next(bodies), USAGE, None)),
        patched, SCOPE, TAX, ROOT / PATH)
    assert not out["experiments"] and error == "stage2_items_quarantined"
    assert out["rejected"][0]["code"] == "numeric_experiment_role_ambiguous"
