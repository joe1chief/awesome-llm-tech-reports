from pathlib import Path

import pytest

from analytics.extraction.pipeline import verify
from analytics.extraction.recall import _score_candidates
from analytics.extraction.table_evidence import table_measurements
from analytics.extraction.taxonomy import load_taxonomy

TAX = load_taxonomy(Path("data/taxonomy/seed_taxonomy.yaml"))["concepts"]


def source(text, name="Example Model 2", title="Results"):
    return (
        {"doc_id": "fixture", "source_sha256": "a"*64, "doc_text_hash": "b"*64, "parser_version": "test",
         "sections": [{"section_id": "s", "page": 3, "section_path": [title], "text": text}]},
        [{"release_unit_id": "ru:fixture", "variant_id": "fixture", "name": name}],
    )


def test_prose_score_retains_pass_metric_and_rejects_wrong_cell():
    doc, scope = source("Example Model 2 achieves a score of 79.8% Pass@1 on Contest 2024, ahead of the runner-up at 70.1%.")
    c, _ = _score_candidates(doc, doc["sections"], scope[0])
    row, = c.values()
    assert (row["metric"], row["value"], row["conditions"]) == ("pass_at_1", 79.8, {"benchmark": "Contest 2024"})
    wrong = {**row, "value": 70.1, "verbatim_quote": doc["sections"][0]["text"]}
    assert len(verify(doc, {"experiments": [row, wrong]}, ("experiments",), TAX, scope)["experiments"]) == 1


@pytest.mark.parametrize("text", [
    "| Benchmark (Metric) | Example Model 1 | Example Model 2 |\n"
    "| --- | --- | --- |\n| Trial X (Resolved) | 42.5 | 58.1 |\n| Trial Y (Pass@1) | 66.2 | 70.9 |",
    "                           Example  Example\n    Benchmark (Metric)\n                           -Model-1 -Model-2\n"
    "    Trial X (Resolved)      42.5     58.1\n    Trial Y (Pass@1)        66.2     70.9\n\n    Table 1: Results.",
])
def test_tables_bind_exact_column_and_row(text):
    doc, scope = source(text)
    c, _ = _score_candidates(doc, doc["sections"], scope[0])
    rows = {x["conditions"]["benchmark"]: x for x in c.values()}
    assert rows["Trial X"]["value"] == 58.1
    good = rows["Trial X"]
    wrong = {**good, "value": 42.5}
    wrong_row = {**good, "value": 70.9}
    checked = verify(doc, {"experiments": [good, wrong, wrong_row]}, ("experiments",), TAX, scope)
    assert [r["value"] for r in checked["experiments"]] == [58.1]
    assert [r["code"] for r in checked["rejected"]] == ["table_cell_role_unbound"]*2


def test_duplicate_model_columns_and_unknown_units_abstain():
    assert not table_measurements(
        "| Benchmark | Example-2 | Example 2 |\n| --- | --- | --- |\n| Eval (Accuracy) | 10.5 | 21.2 |",
        ["Example 2"],
    )
    assert not table_measurements(
        "| Benchmark | Example 1 | Example 2 |\n| --- | --- | --- |\n| Eval (Rating) | 10.5 | 21.2 |",
        ["Example 2"],
    )


@pytest.mark.parametrize("text,accepted", [
    ("Example-2 series are developed from Example-1 and support context length up to 1M tokens.", True),
    ("Example-2 is trained with 128K tokens; Example-1 supports context length up to 1M tokens.", False),
])
def test_context_cap_is_not_a_training_or_competitor_quantity(text, accepted):
    doc, scope = source(text, "Example-2", "Architecture")
    c, _ = _score_candidates(doc, doc["sections"], scope[0])
    result = verify(doc, {"experiments": list(c.values())}, ("experiments",), TAX, scope)
    assert bool(result["experiments"]) is accepted


@pytest.mark.parametrize("text,accepted", [
    ("Example-2 series are developed from Example-1. Specifically, the architecture incorporates Grouped Query Attention.", True),
    ("The report compares Example-2 and Example-1. Specifically, the architecture incorporates Grouped Query Attention.", False),
    ("Example-2 series are developed from Example-1. The architecture does not incorporate Grouped Query Attention.", False),
])
def test_architecture_adoption_needs_bound_nonnegated_subject(text, accepted):
    doc, scope = source(text, "Example-2", "Architecture")
    row = {"release_unit_id": "ru:fixture", "section_id": "s", "verbatim_quote": text,
           "concept_id": "grouped_query_attention", "stance": "adopted_production"}
    checked = verify(doc, {"facts": [row]}, ("facts",), TAX, scope)
    assert bool(checked["facts"]) is accepted
