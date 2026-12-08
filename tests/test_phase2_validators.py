from analytics.extraction.validators import reconcile_conflicts, validate_response


CONCEPTS = [{"concept_id": "grouped_query_attention", "canonical_name": "Grouped Query Attention",
             "aliases": ["GQA"]}]
UA = "ru:sample/example"


def doc(*entries):
    return {
        "doc_id": "doc:a", "source_url": "https://example.com/a", "source_sha256": "f" * 64,
        "doc_text_hash": "e" * 64, "parser_version": "v1",
        "sections": [{"section_id": f"s{i}", "section_path": [title], "page": i + 1,
                      "anchor": None, "text": source} for i, (title, source) in enumerate(entries)],
    }


def item(quote, section="s0", **fields):
    return {"release_unit_id": UA, "section_id": section, "verbatim_quote": quote, **fields}


def usage(quote, section="s0", stance="adopted_production"):
    return item(quote, section, concept_id="grouped_query_attention", stance=stance)


def run(document, **payload):
    return validate_response(document, payload, CONCEPTS, {UA})


def test_original_exact_passage_is_recovered_including_whitespace():
    source = "Prefix. We use\n   GQA for all blocks. Suffix."
    result = run(doc(("Architecture", source)), facts=[usage("We use GQA for all blocks.")])
    assert len(result["facts"]) == 1 and not result["rejected"]
    evidence = result["evidence"][0]
    assert evidence["verbatim_quote"] == "We use\n   GQA for all blocks."
    assert evidence["page_or_anchor"] == 1
    assert evidence["verified_in_source"] is True and evidence["human_reviewed"] is False


def test_wrong_section_and_stance_and_explicit_non_disclosure():
    d = doc(("Methods", "We do not disclose whether GQA is used."),
            ("Related Work", "We use GQA for all blocks."),
            ("Ablation", "We removed GQA for a comparison."))
    result = run(d, facts=[usage("We use GQA for all blocks."),
                           usage("We use GQA for all blocks.", "s1"),
                           usage("We removed GQA for a comparison.", "s2", "ablated_rejected"),
                           usage("We do not disclose whether GQA is used.", stance="not_disclosed")])
    assert {row["code"] for row in result["rejected"]} == {
        "quote_not_found_in_section", "adoption_in_excluded_section", "missing_explicit_ablation_rejection",
    }
    assert result["facts"][0]["stance"] == "not_disclosed"


def test_value_checks_unit_and_cross_row_invariants():
    source = "We support a 128K context window. The model has 8 billion total parameters; it uses 9 billion active parameters."
    window = item("We support a 128K context window.", metric="context_length", value=128000, unit="tokens")
    total = item("The model has 8 billion total parameters", metric="total_params", value=8e9, unit="parameters")
    active = item("it uses 9 billion active parameters.", metric="active_params", value=9, unit="billion parameters")
    forged = {**window, "value": 28000}
    result = run(doc(("Architecture", source)), experiments=[window, total, active, forged])
    assert [row["code"] for row in result["rejected"]] == ["numeric_value_or_unit_not_in_quote"]
    _, experiments, rejected = reconcile_conflicts([], result["experiments"])
    assert [row["value"] for row in experiments] == [128000]
    assert {row["code"] for row in rejected} == {"active_params_exceed_total"}


def test_variant_graph_and_benchmark_condition_quote_checks():
    q = "On MMLU, the model achieved a score of 83.2%."
    d = doc(("Evaluation", q))
    proposed = item(q, metric="score", value=83.2, unit="percent", conditions={"benchmark": "MMLU"})
    result = validate_response(d, {"experiments": [{**proposed, "variant_id": "x"}, proposed]},
                               CONCEPTS, {UA, "ru:another"}, allowed_variant_ids={"x"},
                               variant_to_unit={"x": "ru:another"})
    assert result["rejected"][0]["code"] == "unknown_or_wrong_variant"
    assert result["experiments"][0]["unit"] == "percent"
    q_bad = {**proposed, "conditions": {"benchmark": "HellaSwag"}}
    assert run(d, experiments=[q_bad])["rejected"][0]["code"] == "condition_not_in_quote"


def test_candidate_pool_dedup_and_does_not_promote():
    q = "We introduced Adaptive Interval Routing in the architecture."
    d = doc(("Architecture", q))
    p = item(q, canonical_name="Adaptive Interval Routing", reason="A reported technique")
    result = run(d, candidates=[p, p, {**p, "canonical_name": "GQA"}])
    assert len(result["candidates"]) == 1 and not result["facts"]
    assert result["candidates"][0]["review_status"] == "unreviewed"
    assert result["rejected"][0]["code"] == "concept_already_in_taxonomy"


def test_conflicting_model_scores_quarantine_both_not_other_benchmarks():
    q1 = "On MMLU, we achieved 72%."
    q2 = "On MMLU, we achieved 73%."
    q3 = "On HellaSwag, we achieved 74%."
    qs = [q1, q2, q3]
    result = run(doc(("Evaluation", " ".join(qs))), experiments=[
        item(q, metric="score", value=i, unit="%", conditions={"benchmark": b})
        for q, i, b in zip(qs, [72, 73, 74], ["MMLU", "MMLU", "HellaSwag"])
    ])
    _, kept, rejected = reconcile_conflicts([], result["experiments"])
    assert [row["value"] for row in kept] == [74]
    assert len(rejected) == 2


def test_clipped_baseline_quote_cannot_promote_to_adoption():
    q = "We use GQA for all blocks"
    d = doc(("Methods", q + " only in the baseline, not in the final architecture."))
    result = run(d, facts=[usage(q)])
    assert not result["facts"]
    assert result["rejected"][0]["code"] == "adoption_not_explicit"


def test_quoted_author_cue_must_be_in_concept_sentence():
    q = "We use RMSNorm. Other authors discuss GQA."
    result = run(doc(("Methods", q)), facts=[usage(q)])
    assert result["rejected"][0]["code"] == "adoption_not_explicit"


def test_numeric_anchor_gate_is_opt_in_and_preserves_literal_provenance():
    quote = "It supports a context window of up to 128K tokens"
    d = doc(("Architecture", quote))
    payload = {"experiments": [item(quote, metric="context_length", value=128, unit="K tokens",
                                   conditions={"scope": "context window"})]}
    legacy = run(d, **payload)
    strict = validate_response(d, payload, CONCEPTS, {UA}, numeric_anchors=True)
    assert legacy["rejected"][0]["code"] == "unsupported_unit"
    assert strict["experiments"][0]["value"] == 128000
    assert strict["evidence"][0]["verbatim_quote"] == quote
    assert strict["experiments"][0]["conditions"] == {}


def test_paired_elided_parameter_unit_requires_total_and_active_in_same_quote():
    q = "The model comprises 397 billion total parameters, just 17 billion are activated per forward pass."
    a = item(q, metric="active_params", value=17, unit="billion parameters",
             conditions={"scope": "activated per forward pass"})
    b = item(q, metric="total_params", value=397, unit="billion parameters",
             conditions={"scope": "total parameters"})
    d = doc(("Architecture", q))
    result = validate_response(d, {"experiments": [a, b]}, CONCEPTS, {UA}, numeric_anchors=True)
    assert {r["value"] for r in result["experiments"]} == {17000000000, 397000000000}
    assert not reconcile_conflicts([], result["experiments"])[2]
    clipped = {**a, "verbatim_quote": "just 17 billion are activated per forward pass."}
    result = validate_response(d, {"experiments": [clipped]}, CONCEPTS, {UA}, numeric_anchors=True)
    assert result["rejected"][0]["code"] == "numeric_anchor_missing_or_ambiguous"


def test_new_numeric_anchors_reject_unverified_true_scope_and_wrong_unit():
    q = "It supports a context window of up to 128K tokens."
    d = doc(("Architecture", q))
    base = item(q, metric="context_length", value=128, unit="K tokens", conditions={"scope": "context window"})
    items = [{**base, "conditions": {"scope": "audio encoder only"}},
             {**base, "unit": "K parameters"}, {**base, "value": 125}]
    result = validate_response(d, {"experiments": items}, CONCEPTS, {UA}, numeric_anchors=True)
    assert not result["experiments"]
    assert [r["code"] for r in result["rejected"]] == [
        "unverified_numeric_scope", "metric_unit_mismatch", "numeric_anchor_missing_or_ambiguous",
    ]


def test_parameters_with_active_above_total_remain_quarantined():
    q = "The model comprises 8 billion total parameters, just 9 billion are activated per forward pass."
    d = doc(("Architecture", q))
    items = [item(q, metric=m, value=v, unit="B", conditions={"scope": scope})
             for m, v, scope in (("active_params", 9, "activated per forward pass"),
                                 ("total_params", 8, "total parameters"))]
    result = validate_response(d, {"experiments": items}, CONCEPTS, {UA}, numeric_anchors=True)
    _, kept, rejected = reconcile_conflicts([], result["experiments"])
    assert len(result["experiments"]) == 2 and not kept
    assert {r["code"] for r in rejected} == {"active_params_exceed_total"}


def test_full_model_learnable_scope_is_not_lost_or_extrapolated():
    q = "The full model contains 9.34B learnable parameters and uses bfloat16 precision."
    d = doc(("Configuration", q))
    p = item(q, metric="total_params", value=9.34, unit="B",
             conditions={"scope": "full model learnable parameters"})
    out = validate_response(d, {"experiments": [p, {**p, "conditions": {}}]}, CONCEPTS, {UA},
                            numeric_anchors=True)
    assert [r["value"] for r in out["experiments"]] == [9340000000]
    assert out["experiments"][0]["conditions"] == {"parameter_scope": "learnable parameters"}
    assert out["rejected"][0]["code"] == "unverified_numeric_scope"


def test_active_params_never_borrows_from_different_sentence():
    from analytics.extraction.validators import _anchor_amounts

    bad = "Our model has 397B total parameters, just enough for training. For another model, 17B are activated per token."
    paired = "although it comprises 397 billion total parameters, just 17 billion are activated per forward pass"
    assert not _anchor_amounts("active_params", bad)
    assert _anchor_amounts("active_params", paired) == {17_000_000_000}
