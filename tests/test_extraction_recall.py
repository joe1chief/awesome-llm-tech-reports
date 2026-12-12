from types import SimpleNamespace

import pytest

from analytics.extraction.recall import focused_extract
from test_extraction_role_binding import CURSOR, FRONTIER


def fixture(*scores, name="Example Beta 2"):
    source = {
        "section_id": "s1", "section_path": ["Methods"], "page": 2,
        "text": "We use grouped-query attention to reuse attention keys.",
    }
    sections = [source] + [
        {"section_id": f"r{i}", "section_path": ["Capabilities"], "page": 179, "text": score}
        for i, score in enumerate(scores)
    ]
    sections.append({**source, "section_id": "s3", "section_path": ["Related Work"]})
    doc = {"doc_id": "doc:test", "sections": sections, "source_sha256": "a" * 64,
           "doc_text_hash": "b" * 64, "parser_version": "test"}
    scope = [{"name": name, "release_unit_id": "ru:test", "variant_id": "v:test"}]
    ontology = {"concepts": [{"concept_id": "gqa", "canonical_name": "grouped-query attention", "aliases": ["GQA"]}]}
    return doc, scope, ontology


def test_focus_assembles_verified_measurements_after_id_selection():
    doc, scope, ontology = fixture(
        "Example Beta 2 scored 80% on TestBench at max effort, behind Competitor X (99%)."
    )

    def respond(doc, taxonomy_hash, system, prompt, *, stage, attempt):
        assert "gold" not in prompt and "positives" not in prompt
        if stage == "focused_concepts":
            sec, = prompt["sections"]
            return {"facts": [{"release_unit_id": "ru:test", "section_id": sec["section_id"],
                               "verbatim_quote": sec["text"], "concept_id": "gqa",
                               "stance": "adopted_production"}], "experiments": []}, None
        assert stage == "focused_score_selector"
        candidate, = prompt["candidates"]
        assert "80%" in candidate["source_span"] and "99%" not in candidate["source_span"]
        assert "99%" in candidate["source_context"]
        return {"selected_ids": [candidate["id"]]}, None

    checked, stats, error = focused_extract(SimpleNamespace(call=respond), doc, scope, ontology)
    assert error is None and stats["scores_sections"] == stats["concepts_sections"] == 1
    assert len(checked["facts"]) == len(checked["experiments"]) == 1
    assert not checked["rejected"]
    row, = checked["experiments"]
    assert (row["value"], row["conditions"]) == (80, {"benchmark": "testbench", "configuration": "max"})
    assert {e["extraction_method"] for e in checked["evidence"]} == {
        "llm_then_exact_quote", "llm_selected_source_clause",
    }
    assert not any(focused_extract(SimpleNamespace(call=None), doc, scope * 2, ontology)[0].values())


@pytest.mark.parametrize("bad", [
    lambda cid: {"selected_ids": [cid, "unknown"]},
    lambda cid: {"selected_ids": [cid, cid]},
    lambda cid: {"selected_ids": [cid], "experiments": [{"value": 99}]},
    lambda cid: {"selected_ids": [{"id": cid}]},
])
def test_unknown_duplicate_or_mutated_output_cannot_admit_rows(bad):
    doc, scope, ontology = fixture("Example Beta 2 scored 80% on TestBench.")
    def respond(doc, taxonomy_hash, system, prompt, *, stage, attempt):
        return bad(prompt["candidates"][0]["id"]), None
    checked, _, error = focused_extract(SimpleNamespace(call=respond), doc, scope, ontology)
    assert error == "invalid_score_selection"
    assert not checked["experiments"] and not checked["evidence"]
    assert [r["code"] for r in checked["rejected"]] == [error]


def test_publisher_evidence_cannot_swap_competitor_or_effort():
    doc, scope, ontology = fixture(FRONTIER, CURSOR, name="Claude Opus 5.5")
    def respond(doc, taxonomy_hash, system, prompt, *, stage, attempt):
        if stage == "focused_concepts":
            return {"facts": [], "experiments": []}, None
        candidates = prompt["candidates"]
        assert len(candidates) == 2
        assert all("65.5%" not in c["source_span"] and "52.5%" not in c["source_span"] for c in candidates)
        return {"selected_ids": [c["id"] for c in candidates]}, None
    checked, metrics, error = focused_extract(SimpleNamespace(call=respond), doc, scope, ontology)
    assert error is None and not checked["rejected"]
    assert {r["value"] for r in checked["experiments"]} == {62.3, 57.8}
    assert metrics["scores_verified_by_section"] == {"r0": 1, "r1": 1}


def test_empty_selection_is_not_a_deterministic_fallback():
    doc, scope, ontology = fixture("Example Beta 2 scored 80% on TestBench.")
    def respond(doc, taxonomy_hash, system, prompt, *, stage, attempt):
        if stage == "focused_concepts":
            return {"facts": [], "experiments": []}, None
        return {"selected_ids": []}, None
    checked, metrics, error = focused_extract(SimpleNamespace(call=respond), doc, scope, ontology)
    assert error is None and not checked["experiments"] and not checked["evidence"]
    assert metrics["scores_selected_by_section"] == {}
