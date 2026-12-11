from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from analytics.extraction import pipeline
from analytics.extraction.llm_extractor import Budget, BudgetExceeded, Config, Extractor


CONFIG = Config("mock-unused", "https://api.openai.com/v1", "gpt-6-luna", Decimal("0.10"), Decimal("0.50"))
REPORT = {
    "doc_id": "doc:demo", "source_url": "https://example.test/tech.pdf", "source_sha256": "1" * 64,
    "doc_text_hash": "2" * 64, "parser_version": "mock-parser-1", "source_kind": "archived_pdf",
    "sections": [{"section_id": "s0", "section_path": ["Architecture"], "page": 2, "anchor": None,
                  "text": "We use grouped-query attention for efficient inference."}],
}
SCOPE = [{"release_unit_id": "ru:demo", "variant_id": "v:demo", "name": "Demo", "publisher": "Sample",
          "variant_role": "flagship"}]
ONTOLOGY = {
    "version": 1,
    "concepts": [{"concept_id": "gqa", "canonical_name": "grouped-query attention", "aliases": ["GQA"],
                  "domains": ["algorithm", "infrastructure"], "node_type": "mechanism",
                  "problem_group": "low_cost_attention"}],
}
QUOTE = REPORT["sections"][0]["text"]


def proposal(quote):
    return {"section_id": "s0", "section_path": ["Architecture"], "release_unit_id": "ru:demo",
            "concept_id": "gqa", "stance": "adopted_production", "verbatim_quote": quote}


class Mock:
    calls = 0

    def __call__(self, config, body):
        self.calls += 1
        request = json.loads(body["messages"][1]["content"])
        usage = {"prompt_tokens": 80, "completion_tokens": 10}
        if "candidates array" in body["messages"][0]["content"]:
            return {"candidates": []}, usage, None
        quote = QUOTE if "gate_failures" in request else "We always use grouped-query attention to obtain 90% accuracy."
        return {"facts": [proposal(quote)], "experiments": []}, usage, None


def test_quote_retry_then_zero_duplicate_calls(tmp_path):
    model = Mock()
    budget = Budget("1")
    extractor = Extractor(tmp_path, CONFIG, budget, transport=model)
    result, stats, error = pipeline.extract_document(extractor, REPORT, SCOPE, ONTOLOGY)
    assert error is None
    assert len(result["facts"]) == len(result["evidence"]) == 1 and not result["rejected"]
    assert result["evidence"][0]["verbatim_quote"] == QUOTE
    assert result["evidence"][0]["page_or_anchor"] == 2
    assert result["evidence"][0]["verified_in_source"]
    assert not result["evidence"][0]["human_reviewed"]
    assert (stats["initial_quote_pass"], stats["initial_quote_checked"]) == (0, 1)
    assert (stats["retry_quote_pass"], stats["retry_quote_checked"]) == (1, 1)
    assert budget.calls == model.calls == 3
    rerun = Budget("0")
    rerun_result, _, error = pipeline.extract_document(
        Extractor(tmp_path, CONFIG, rerun, transport=model), REPORT, SCOPE, ONTOLOGY)
    assert rerun_result == result and error is None
    assert rerun.calls == 0 and rerun.cache_hits == 3


def test_hard_budget_before_dispatch_and_reservation_concurrency(tmp_path):
    model = Mock()
    result, _, error = pipeline.extract_document(
        Extractor(tmp_path, CONFIG, Budget("0"), transport=model), REPORT, SCOPE, ONTOLOGY)
    assert error and "budget" in error and model.calls == 0 and not any(result.values())
    budget = Budget("0.01")
    budget.reserve(Decimal("0.006"))
    with pytest.raises(BudgetExceeded):
        budget.reserve(Decimal("0.006"))
    budget.finish(Decimal("0.006"), CONFIG, None)
    assert budget.uncertain == Decimal("0.006")
    with pytest.raises(BudgetExceeded):
        budget.reserve(Decimal("0.005"))


def test_uncorrected_quote_does_not_write_any_evidence(tmp_path):
    def transport(config, body):
        if "candidates array" in body["messages"][0]["content"]:
            return {"candidates": []}, {}, None
        return {"facts": [proposal("fabricated source quote to exercise quarantine")], "experiments": []}, {}, None
    extractor = Extractor(tmp_path, CONFIG, Budget("1"), transport=transport)
    result, stats, error = pipeline.extract_document(extractor, REPORT, SCOPE, ONTOLOGY)
    assert error is None and stats["retry_batches"] == 1 and extractor.budget.calls == 3
    assert not result["facts"] and not result["evidence"]
    assert len(result["rejected"]) == 2
    assert "fabricated source quote" not in json.dumps(result["rejected"])


def test_dry_run_never_calls_provider_or_writes_formal_results(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/catalog.json").write_text("mocked catalog")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setattr(pipeline, "pilot_documents", lambda root, limit: [({"doc_id": REPORT["doc_id"]}, SCOPE)])
    monkeypatch.setattr(pipeline, "load_taxonomy", lambda path: ONTOLOGY)
    monkeypatch.setattr(pipeline, "parse_document", lambda root, doc, offline: REPORT)
    def forbidden(config, body):
        raise AssertionError("should not use network")
    args = SimpleNamespace(max_docs=40, max_cost_usd="0", concurrency=1, dry_run=True, offline=True)
    rows, receipt = pipeline.run(
        tmp_path, args, extractor_factory=lambda root, cfg, budget: Extractor(root, cfg, budget, transport=forbidden)
    )
    assert rows[0]["parser"] == "parsed" and receipt["api_calls"] == 0
    assert not (tmp_path / "data/extracted").exists()
    assert (tmp_path / ".cache/phase2_dry_run.md").is_file()


def test_pilot_has_40_distinct_qualified_public_sources():
    root = Path(__file__).resolve().parents[1]
    # Snapshot remains intentionally separate from future eight-hour updates.
    import hashlib
    manifest = json.loads((root / "data/normalized/manifest.json").read_text())
    if hashlib.sha256((root / "data/catalog.json").read_bytes()).hexdigest() != manifest["catalog_sha256"]:
        pytest.skip("frozen Phase 1 cohort is not the current live catalog")
    pilot = pipeline.pilot_documents(root, 40)
    assert len(pilot) == len({d["url"] for d, _ in pilot}) == 40
    assert all(len({r["release_unit_id"] for r in variants}) == 1 for _, variants in pilot)
    assert {d["disclosure_tier"] for d, _ in pilot} <= {"tier_1_full_report", "tier_2_system_card_or_blog"}


def test_envelope_alias_only_when_unambiguous():
    v = proposal(QUOTE)
    v["short_verbatim_quote"] = v.pop("verbatim_quote")
    result = pipeline.verify(REPORT, {"facts": [v], "experiments": []}, pipeline.CLOSED, ONTOLOGY["concepts"], SCOPE)
    assert len(result["facts"]) == 1
    v["verbatim_quote"] = "different"
    result = pipeline.verify(REPORT, {"facts": [v], "experiments": []}, pipeline.CLOSED, ONTOLOGY["concepts"], SCOPE)
    assert not result["facts"] and result["rejected"]


def test_billing_receipt_survives_process_restart(tmp_path):
    from analytics.extraction.llm_extractor import ProviderError

    def interrupted(config, body):
        raise ProviderError("provider_transport")
    with pytest.raises(ProviderError, match="provider_transport"):
        Extractor(tmp_path, CONFIG, Budget("1"), interrupted).call(
            REPORT, "taxonomy", "system", {}, stage="closed", attempt=0
        )
    receipts = list((tmp_path / ".cache/extractions/accounting").glob("*.json"))
    assert len(receipts) == 1 and json.loads(receipts[0].read_text())["state"] == "reserved_before_dispatch"
    with pytest.raises(ProviderError, match="prior_incomplete_request"):
        Extractor(tmp_path, CONFIG, Budget("1"), Mock()).call(
            REPORT, "taxonomy", "system", {}, stage="closed", attempt=0
        )


def test_no_default_dollar_cap_and_live_choice_required(monkeypatch, capsys):
    import sys
    monkeypatch.setattr(sys, "argv", ["pipeline"])
    with pytest.raises(SystemExit):
        pipeline.main()
    assert "explicit --no-cost-cap or --max-cost-usd" in capsys.readouterr().err
    unbounded = Budget(None)
    unbounded.reserve(Decimal("6"))
    unbounded.finish(Decimal("6"), CONFIG, None)
    assert unbounded.receipt()["budget_usd"] is None
    assert unbounded.uncertain == 6


def test_manual_workflow_contains_no_scheduled_or_pull_request_trigger():
    import yaml
    raw = (Path(__file__).resolve().parents[1] / ".github/workflows/phase2-extraction.yml").read_text()
    workflow = yaml.load(raw, Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert workflow["on"]["workflow_dispatch"]["inputs"]["mode"]["default"] == "offline"
    assert "default" not in workflow["on"]["workflow_dispatch"]["inputs"]["max_cost_usd"]
    assert workflow["permissions"] == {"contents": "read"}
    assert raw.count("${{ secrets.LLM_API_KEY }}") == 1


def test_resume_reuses_prior_ids_and_never_substitutes_papers(tmp_path, monkeypatch):
    from hashlib import sha256

    root = Path(tmp_path)
    names = ("data/extracted/facts.jsonl", "data/extracted/evidence.jsonl",
             "data/extracted/experiments.jsonl", "data/staging/candidate_concepts.jsonl",
             "data/quarantine/rejected.jsonl")
    for filename in names:
        path = root / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    (root / "data/catalog.json").write_bytes(b"new live catalog fixture")
    manifest = {
        "documents": [{"doc_id": "one", "extraction": "complete"}, {"doc_id": "two", "extraction": "incomplete"}],
        "catalog_sha256": sha256(b"catalog fixture").hexdigest(),
        "output_sha256": {name: sha256(b"").hexdigest() for name in names},
    }
    receipt = root / "data/extracted/manifest.json"
    receipt.write_text(json.dumps(manifest))
    def select(current, limit, *, frozen_catalog_hash):
        assert current == root and limit == 500
        assert frozen_catalog_hash == manifest["catalog_sha256"]
        return [({"doc_id": key}, SCOPE) for key in ("one", "two", "new")]

    monkeypatch.setattr(pipeline, "pilot_documents", select)
    selected, binding, frozen = pipeline.incomplete_documents(root, 40)
    assert frozen == manifest["catalog_sha256"]
    assert [row["doc_id"] for row, _ in selected] == ["two"]
    assert binding == sha256(receipt.read_bytes()).hexdigest()
    manifest["documents"][1]["doc_id"] = "missing"
    receipt.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="no longer binds"):
        pipeline.incomplete_documents(root, 40)


def test_conflicting_acronym_is_quarantined_and_evidence_is_deduplicated():
    from analytics.extraction.semantics import reconcile_document_facts

    concepts = [{"concept_id": "grpo", "canonical_name": "Group Relative Policy Optimization", "aliases": ["GRPO"]}]
    row = {"doc_id": "d", "release_unit_id": "ru:d", "variant_id": None, "concept_id": "grpo",
           "stance": "adopted_production"}
    sources = [
        {"evidence_id": "drop", "verbatim_quote": "We use Generative Reward Preference Optimization (GRPO)."},
        {"evidence_id": "one", "verbatim_quote": "We use Group Relative Policy Optimization (GRPO)."},
        {"evidence_id": "two", "verbatim_quote": "The model was trained using GRPO."},
    ]
    facts = [{**row, "fact_id": f"f:{ref}", "evidence_ids": [ref]} for ref in ("drop", "one", "two")]
    checked, rejected = reconcile_document_facts(facts, sources, concepts)
    assert len(checked) == 1 and checked[0]["evidence_ids"] == ["one", "two"]
    assert rejected[0]["item_id"] == "f:drop"
    assert reconcile_document_facts(facts[::-1], sources[::-1], concepts) == (checked, rejected)


@pytest.mark.parametrize("sample", ["longcat_evidence", "opus_experiment_shape"])
def test_source_first_contract_and_targeted_repair(tmp_path, sample):
    from analytics.extraction import validators

    is_fact = sample == "longcat_evidence"
    # Public LongCat report excerpt; the Opus system-card field error is
    # represented by a synthetic number, not a claim about that model.
    passage = (
        "we employ the Direct Preference Optimization (DPO) (Rafailov et al., 2023) during the reinforcement learning stage."
        if is_fact else "Benchmark DemoEval accuracy is 72 percent."
    )
    unrelated = "The next section describes the remainder of the training pipeline."
    doc = {**REPORT, "sections": [{**REPORT["sections"][0], "text": passage + "\n" + unrelated}]}
    ontology = {**ONTOLOGY, "concepts": [{
        **ONTOLOGY["concepts"][0], "concept_id": "dpo", "canonical_name": "Direct Preference Optimization", "aliases": ["DPO"]
    }]}
    evidence = {"section_id": "s0", "section_path": ["Architecture"], "release_unit_id": "ru:demo"}
    calls = []

    def transport(_, body):
        request = json.loads(body["messages"][1]["content"])
        instruction = body["messages"][0]["content"]
        contract = request["output_contract"]
        calls.append(request)
        assert "Select evidence BEFORE assigning labels" in instruction
        assert "no ellipses" in instruction
        if "candidates array" in instruction:
            assert set(contract["items"]) == {"candidates"}
            return {"candidates": []}, {}, None
        assert set(contract["items"]) == {"facts", "experiments"}
        for metric, units in contract["metric_units"].items():
            for unit in units:
                assert validators._dimension(unit)[0] in validators.UNIT_DIMENSIONS[validators.METRICS[metric][1]]
        assert "benchmark" not in contract["items"]["experiments"]["required_keys"]
        assert "benchmark" in contract["condition_keys"]
        assert not contract["items"]["experiments"]["additional_keys_allowed"]
        repair = "gate_failures" in request
        if is_fact:
            row = {**evidence, "concept_id": "dpo", "stance": "adopted_production",
                   "verbatim_quote": passage if repair else unrelated}
            expected = "concept_not_in_quote"
            result = {"facts": [row], "experiments": []}
        else:
            row = {**evidence, "metric": "accuracy", "value": 72, "unit": "percent", "verbatim_quote": passage,
                   "conditions": {"benchmark": "DemoEval"}}
            if not repair:
                row["benchmark"] = row.pop("conditions")["benchmark"]
            expected = "unknown_item_fields"
            result = {"facts": [], "experiments": [row]}
        if repair:
            assert request["gate_failures"][0]["code"] == expected
            assert request["repair_actions"][expected]
        return result, {}, None

    result, metrics, error = pipeline.extract_document(
        Extractor(tmp_path, CONFIG, Budget("1"), transport=transport), doc, SCOPE, ontology
    )
    assert not error and not result["rejected"]
    assert (metrics["initial_valid"], metrics["retry_valid"]) == (0, 1)
    assert len(calls) == 3
    assert len(result["facts" if is_fact else "experiments"]) == 1
    assert result["evidence"][0]["verbatim_quote"] == passage
    if is_fact:
        assert metrics["initial_quote_pass"] == 1  # Exact source text alone cannot validate the concept.


def test_legacy_recovery_keeps_original_request_contract(tmp_path):
    def transport(_, body):
        prompt = json.loads(body["messages"][1]["content"])
        instruction = body["messages"][0]["content"]
        assert set(prompt) == {"subjects", "taxonomy_by_problem", "sections", "metric_names"}
        assert prompt["metric_names"] == list(pipeline.METRICS)
        assert instruction in (pipeline.SYSTEM + "\n" + pipeline.FACT_INSTRUCTION,
                               pipeline.SYSTEM + "\n" + pipeline.CANDIDATE_INSTRUCTION)
        result = {"candidates": []} if "candidates array" in instruction else {"facts": [], "experiments": []}
        return result, {}, None

    _, _, error = pipeline.extract_document(
        Extractor(tmp_path, CONFIG, Budget("1"), transport=transport), REPORT, SCOPE, ONTOLOGY, replay_legacy=True
    )
    assert not error
