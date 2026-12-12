"""Offline regressions for source-local measurement binding and aliases."""
from copy import deepcopy

import pytest

from analytics.extraction.pipeline import verify
from analytics.extraction.validators import reconcile_conflicts

# Short evidence only. Source: locked Anthropic Opus 5.5 system card p.179,
# arxiv.org/html/2511.00279#S3.SS2.SSS5. Trailing context is deliberately
# preserved (or reduced to the minimal exact snippet for the wrong pairing).
FRONTIER = "Claude Opus 5.5 scored 62.3% on FrontierSWE v2, second among the models Proximal evaluated, behind GPT-6 Astra (65.5%)"
CURSOR = "Opus 5.5 scored 57.8% on CursorBench at max effort, 56.0% at xhigh and high, and 52.5% at medium."
FIRST = "We scale the context length from 8K to 32K tokens using 100B training tokens"
NEXT = "The context length is then further expanded to 128K tokens with an additional 20B tokens of training"
LOWER = "In total, this pre-training stage consumes more than 3 trillion tokens."


def check(text, value, *, benchmark=None, config=None, quote=None, name="Claude Opus 5.5"):
    document = {"doc_id": "doc:fixture", "source_sha256": "a"*64, "doc_text_hash": "b"*64,
                "parser_version": "fixture", "sections": [
                    {"section_id": "s", "section_path": ["Results"], "page": 179, "text": text}]}
    conditions = {"benchmark": benchmark} if benchmark else {}
    if config:
        conditions["configuration"] = config
    row = {"release_unit_id": "ru:fixture", "section_id": "s", "verbatim_quote": quote or text,
           "metric": "score" if benchmark else "training_tokens",
           "unit": "percent" if benchmark else "tokens", "value": value, "conditions": conditions}
    return verify(document, {"experiments": [row]}, ("experiments",), [],
                  [{"name": name, "release_unit_id": "ru:fixture", "variant_id": "v:fixture"}])


@pytest.mark.parametrize("text,benchmark,value,effort,expected", [
    (FRONTIER, "FrontierSWE v2", 62.3, None, True),
    (FRONTIER, "FrontierSWE v2", 65.5, None, False),
    (CURSOR, "CursorBench", 57.8, "max effort", True),
    (CURSOR, "CursorBench", 52.5, "max effort", False),
])
def test_full_span_positive_and_wrong_pair(text, benchmark, value, effort, expected):
    result = check(text, value, benchmark=benchmark, config=effort)
    assert bool(result["experiments"]) is expected
    assert [r["code"] for r in result["rejected"]] == ([] if expected else ["score_role_unbound"])


@pytest.mark.parametrize("text,value,expected", [
    (FIRST, 100_000_000_000, True), (FIRST, 32_000, False),
    (NEXT, 20_000_000_000, True), (NEXT, 128_000, False),
    (LOWER, 3_000_000_000_000, False),
])
def test_training_amount_roles_and_exactness(text, value, expected):
    assert bool(check(text, value, name="LongCat-Flash-Omni")["experiments"]) is expected


def test_effort_aliases_share_a_conflict_key_but_versions_do_not():
    correct, = check(CURSOR, 57.8, benchmark="CursorBench", config="max effort")["experiments"]
    conflict = {**deepcopy(correct), "experiment_id": "exp:wrong", "value": 52.5,
                "conditions": {"benchmark": "cursorbench", "protocol": "max"}}
    _, kept, rejected = reconcile_conflicts([], [correct, conflict])
    assert not kept and [row["code"] for row in rejected] == ["mutually_exclusive_metric"] * 2
    correct["conditions"]["benchmark"] = "cursorbench 4.0"
    conflict["conditions"]["benchmark"] = "cursorbench 4.1"
    _, kept, rejected = reconcile_conflicts([], [correct, conflict])
    assert len(kept) == 2 and not rejected


def test_truncating_the_quote_cannot_hide_bound_or_effort():
    assert not check(LOWER, 3_000_000_000_000, quote="3 trillion tokens.")["experiments"]
    clipped = "Opus 5.5 scored 57.8% on CursorBench"
    assert not check(CURSOR, 57.8, benchmark="CursorBench", quote=clipped)["experiments"]
