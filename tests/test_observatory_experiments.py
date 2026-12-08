from copy import deepcopy

import pytest

from report_observatory import DATA, load
from report_observatory_experiments import compare
from report_observatory_topics import build, render


def snapshot(ledger=None):
    return build(load(DATA / "topics.json"), load(DATA / "corpus.json"), b"catalog",
                 ledger=load(DATA / "experiments.json") if ledger is None else ledger)


def test_typed_observations_and_safe_comparison_counts():
    bundle = snapshot()
    experiment = bundle["experiments"]
    rows = {r["id"]: r for r in experiment["observations"]}
    assert len(rows) == 13
    assert experiment["comparison_counts"] == {"within_report_contrast": 1, "blocked": 8}
    assert rows["qwen-full"]["normalized"] == {"value": 732.0, "unit": "s"}
    assert rows["qwen-full"]["conditions"]["input_length_label"] == "1M"
    assert rows["nemotron-v-qwen"]["conditions"]["input_tokens"] is None
    assert rows["longcat-estimate"]["kind"] == "analytical_estimate"
    assert rows["step-sample-n"]["kind"] == "sample_size"
    html = render(bundle)
    assert html.count("<meter ") == 2 and "Comparison decisions (9 candidate pairs)" in html
    assert "Sample size (not a score)" in html


def test_missing_or_different_controls_never_create_a_chart():
    rows = {r["id"]: r for r in snapshot()["experiments"]["observations"]}
    baseline, treatment = rows["qwen-full"], deepcopy(rows["qwen-optimized"])
    treatment["conditions"]["gpu"] = None
    assert compare(baseline, treatment)["reasons"] == ["Missing gpu"]
    treatment["conditions"]["gpu"] = "Different GPU"
    assert compare(baseline, treatment)["reasons"] == ["Different gpu"]
    assert "Different result type" in compare(rows["longcat-estimate"], rows["longcat-measured"])["reasons"]
    assert "Different attempt policy" in compare(rows["kimi-agentic-one"], rows["kimi-agentic-many"])["reasons"]


def test_wrong_number_or_fabricated_source_snippet_fails():
    ledger = load(DATA / "experiments.json")
    ledger["observations"][1]["value"] = 110
    with pytest.raises(ValueError, match="value missing"):
        snapshot(ledger)
    ledger["observations"][1]["locator"]["quote"] = "110 seconds on Jupiter"
    with pytest.raises(ValueError, match="excerpt not found"):
        snapshot(ledger)
