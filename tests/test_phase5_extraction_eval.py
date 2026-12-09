import copy

import pytest

from analytics.evaluation.eval_extraction import TEMPLATE, build_review_rows, score
from analytics.prediction.inputs import jsonl


def test_template_is_deterministic_and_representative_about_missing_tiers():
    rows = jsonl(TEMPLATE)
    assert rows == build_review_rows()
    assert 15 <= len(rows) <= 20
    prefilled = [r for r in rows if r["prediction"]]
    assert 15 <= len(prefilled) <= 20
    assert {d for r in rows for d in r["domain_strata"]} == {"data", "algorithm", "infrastructure", "evaluation"}
    assert all(r["annotation"] is None for r in rows)
    assert {r["document"]["disclosure_tier"] for r in rows} == {
        "tier_1_full_report", "tier_2_system_card_or_blog", "tier_3_model_card",
    }
    assert all(r["prediction"] is None for r in rows if r["document"]["disclosure_tier"] == "tier_3_model_card")
    report = score(rows)
    assert report["counts"]["scored"] == 0
    assert report["concept"]["f1"] is None
    assert report["quote_provenance"] == {"accuracy": None, "correct": 0, "N": 0}
    assert report["coverage"]["evaluation/tier_3_model_card"] == {"samples": 1, "prefilled": 0, "scored": 0}


def test_metrics_require_exact_scope_provenance_and_reviewed_gold():
    quote = {
        "evidence_id": "e", "doc_id": "d", "source_url": "https://example.com/report",
        "source_sha256": "1" * 64, "section_path": ["Architecture"], "page_or_anchor": 5,
        "verbatim_quote": "We use expert parallelism.",
    }
    field = {"metric": "total_params", "unit": "parameters", "value": 9000, "conditions": {"scope": "model"}}
    row = {
        "sample_id": "s", "document": {"disclosure_tier": "tier_1_full_report"}, "domain_strata": ["algorithm"],
        "prediction": {"quotes": [quote], "numerics": [field], "concepts": [
            {"concept_id": "expert_parallelism", "stance": "adopted_production"},
            {"concept_id": "mixed_precision", "stance": "adopted_production"},
        ]},
        "annotation": {
            "status": "reviewed", "reviewer": "test", "match_scope_complete": True,
            "quotes": [{**quote, "valid": True, "page_or_anchor": 6}],
            "numerics": [{**field, "value": "9000.0"}, {**field, "metric": "active_params", "value": 750}],
            "concepts": [{"concept_id": "expert_parallelism", "stance": "baseline_compared"},
                         {"concept_id": "data_parallelism", "stance": "cited_only"}],
        },
    }
    report = score([row])
    assert report["concept"] == {"precision": .5, "recall": .5, "f1": .5, "tp": 1, "fp": 1, "fn": 1}
    assert report["stance"] == {"accuracy": 0, "correct": 0, "N": 1}
    assert report["quote_provenance"] == {"accuracy": 0, "correct": 0, "N": 1}
    assert report["numeric_parsing"] == {"accuracy": .5, "correct": 1, "N": 2}
    row["annotation"]["quotes"][0]["page_or_anchor"] = 5
    assert score([row])["quote_provenance"]["accuracy"] == 1
    row["annotation"]["quotes"].clear()
    with pytest.raises(ValueError, match="requires a verdict"):
        score([row])


def test_review_does_not_substitute_prediction_or_count_unscored():
    r = copy.deepcopy(jsonl(TEMPLATE)[0])
    r["annotation"] = {"status": "reviewed"}
    with pytest.raises(ValueError, match="complete scoped reference"):
        score([r])
    with pytest.raises(ValueError, match="Duplicate sample_id"):
        score([jsonl(TEMPLATE)[0]] * 2)
    r["prediction"] = None
    r["annotation"] = {"status": "reviewed", "reviewer": "test", "match_scope_complete": True}
    assert score([r])["counts"]["reviewed_without_prediction"] == 1
