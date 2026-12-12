from types import SimpleNamespace

from analytics.extraction.recall import focused_extract


def test_focus_uses_source_not_gold_and_reuses_admission():
    source = {
        "section_id": "s1", "section_path": ["Methods"], "page": 2,
        "text": "We use grouped-query attention to reuse attention keys.",
    }
    score = {
        "section_id": "s2", "section_path": ["Capabilities"], "page": 3,
        "text": "Example Beta 2 scored 80% on TestBench at max effort.",
    }
    related = {**source, "section_id": "s3", "section_path": ["Related Work"]}
    doc = {"doc_id": "doc:test", "sections": [source, score, related], "source_sha256": "a" * 64,
           "doc_text_hash": "b" * 64, "parser_version": "test"}
    scope = [{"name": "Example Beta 2", "release_unit_id": "ru:test", "variant_id": "v:test"}]
    ontology = {"concepts": [{"concept_id": "gqa", "canonical_name": "grouped-query attention", "aliases": ["GQA"]}]}

    def respond(doc, taxonomy_hash, system, prompt, *, stage, attempt):
        assert len(prompt["sections"]) == 1
        sec = prompt["sections"][0]
        assert sec["section_id"] != related["section_id"]
        assert "gold" not in prompt and "positives" not in prompt
        evidence = {"release_unit_id": "ru:test", "section_id": sec["section_id"], "verbatim_quote": sec["text"]}
        if stage == "focused_concepts":
            return {"facts": [{**evidence, "concept_id": "gqa", "stance": "adopted_production"}], "experiments": []}, None
        assert len(prompt["score_clauses"]) == 1
        wrong = {**evidence, "metric": "score", "value": 79, "unit": "percent", "conditions": {"benchmark": "TestBench", "configuration": "max effort"}}
        return {"facts": [], "experiments": [{**wrong, "value": 80}, wrong]}, None

    checked, stats, error = focused_extract(SimpleNamespace(call=respond), doc, scope, ontology)
    assert error is None and stats["scores_sections"] == stats["concepts_sections"] == 1
    assert len(checked["facts"]) == len(checked["experiments"]) == 1
    assert [r["code"] for r in checked["rejected"]] == ["numeric_value_or_unit_not_in_quote"]
    assert not any(focused_extract(SimpleNamespace(call=None), doc, scope * 2, ontology)[0].values())
