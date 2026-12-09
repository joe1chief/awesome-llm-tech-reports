from copy import deepcopy

import pytest

from analytics.evaluation.backtest_crossing import backtest, make_snapshot, metrics, report_md
from analytics.prediction.adoption_crossing import TARGETS, build_watchlist, train_calibrated


def row(cid, n, day="2026-01-31", **rest):
    return {"concept_id": cid, "month": day[:7], "as_of": day, "paper_count_m": n,
            "paper_growth_6m": n / 5, "frontier_lab_paper_share_6m": n / 20,
            "citation_velocity_pit": None, "citation_max_year_used": None,
            "time_basis": "pit_observed_versions", "inputs_observed_at": day + "T08:00:00Z",
            **rest}


def event(cid, actor, ts, *, when=None, target="lab_to_flagship", verified=True):
    return {"concept_id": cid, "target": target, "actor_id": actor, "event_date": when or ts,
            "observed_at": ts + "T01:00:00Z", "evidence_ids": ["source:abc"], "verified": verified}


def snapshot(day, names=(), *, events=(), coverage=True):
    scope = {lane: {"complete": coverage, "scope_id": "reviewed_inventory_v1", "since": "2025-01-01"}
             for lane in TARGETS}
    return make_snapshot(as_of=day, captured_at=day + "T12:00:00Z", taxonomy_sha256="a"*64,
                         features=[row(cid, n, day) for cid, n in names],
                         events=list(events), coverage=scope)


def test_watchlist_ranks_no_probability_and_evidence_is_not_absence():
    events = [
        event("established", "IndependentA", "2026-01-20"),
        event("established", "IndependentB", "2026-01-20"),
        event("emerging", "LabC", "2026-02-01"),
        event("emerging", "LabD", "2026-01-25", verified=False),
    ]
    r = build_watchlist([row("emerging", 8), row("muted", 2), row("established", 9)], events, as_of="2026-01-31")
    ids = r["targets"]["lab_to_flagship"]["candidates"]
    assert [x["concept_id"] for x in ids] == ["emerging", "muted"]
    assert ids[0]["rank_band"] == "High"
    assert ids[0]["drivers"][0]["contribution"] > 0
    assert ids[0]["current_stage"] == "no_confirmed_actor_in_inventory"
    assert r["calibration"] == "uncalibrated_rank_only"
    assert not any("probability" in c for c in ids)


def test_crossing_historical_receipts_and_guarded_negative_labels():
    start = snapshot("2026-01-31", [("fast", 8), ("slow", 2), ("late", 7)])
    finish = snapshot("2026-07-31", events=[
        event("fast", "lab_a", "2026-02-02"),
        event("fast", "lab_a", "2026-03-03"),
        event("fast", "lab_b", "2026-04-05"),
        event("future_vocab", "lab_a", "2026-02-02"),
        event("late", "lab_x", "2026-02-02", when="2026-01-20"),
        event("fast", "vllm", "2026-03-03", target="lab_to_infra"),
    ])
    r = backtest([start, finish], horizon_months=6)
    assert r["status"] == "evaluated"
    assert len(r["folds"]) == 2
    entry = r["folds"][0]
    assert entry["metrics"]["baseline_paper_volume"]["n_candidates"] == 2
    assert entry["metrics"]["baseline_paper_volume"]["n_positive"] == 1
    assert entry["metrics"]["weighted_crossing"]["recall_at_10"] == 1
    assert entry["early_captures"][0]["actors"] == ["lab_a", "lab_b"]
    assert entry["coverage"] == "censored_prior_discoveries:1"

    partial = snapshot("2026-07-31", coverage=False)
    bad = backtest([start, partial], horizon_months=6)
    assert bad["status"] == "not_evaluable"
    assert bad["excluded"][0]["reason"] == "unverified_negative_coverage"
    assert "N/A" in report_md([bad])


def test_receipt_rejects_tamper_future_year_and_current_version():
    frozen = snapshot("2026-01-31", [("fast", 3)])
    tampered = deepcopy(frozen)
    tampered["payload"]["features"][0]["paper_count_m"] = 1000
    with pytest.raises(ValueError, match="digest"):
        backtest([tampered])
    for extra, msg in [
        ({"citation_max_year_used": 2026, "citation_velocity_pit": 5}, "calendar-year"),
        ({"cited_by_count": 7}, "prohibited"),
        ({"inputs_observed_at": "2026-02-01T08:00:00Z"}, "Future"),
        ({"time_basis": "descriptive_v1_date"}, "prohibited"),
    ]:
        with pytest.raises(ValueError, match=msg):
            make_snapshot(as_of="2026-01-31", captured_at="2026-01-31T12:00:00Z", taxonomy_sha256="a"*64,
                          features=[row("fast", 3, **extra)], events=[], coverage={})


def test_sparse_ranker_stays_uncalibrated_and_metrics_ties():
    model, status = train_calibrated([], target="lab_to_infra", horizon_months=6)
    assert model is None and status == "insufficient_independent_cutoffs"
    m = metrics({"a": 1, "b": 1, "c": 0, "d": None}, {"a": 0, "b": 1, "c": 0, "d": 1}, {"b": 3})
    assert m["pr_auc"] == 0.25
    assert m["precision_at_5"] == 0.25
    assert m["recall_at_10"] == 0.5
    assert m["mean_lead_time_months"] == 3


def test_weekly_outcome_capture_never_uses_events_after_fixed_horizon():
    start = snapshot("2026-01-31", [("fast", 8), ("other", 2)])
    finish = snapshot("2026-08-02", events=[
        event("fast", "lab_a", "2026-04-03"),
        event("fast", "lab_b", "2026-08-02", when="2026-07-26"),
    ])
    r = backtest([start, finish], horizon_months=6)["folds"][0]
    assert r["label_until"] == "2026-07-31"
    assert r["outcome_capture"] == "2026-08-02"
    assert r["metrics"]["weighted_crossing"]["n_positive"] == 0


def test_republished_existing_evidence_does_not_count_as_new_adoption():
    start = snapshot("2026-01-31", [("fast", 8), ("other", 2)], events=[
        event("fast", "Lab   A", "2026-01-10"),
    ])
    finish = snapshot("2026-07-31", events=[
        event("fast", " lab a ", "2026-04-03"),
        {**event("fast", "lab_b", "2026-05-01"), "evidence_ids": ["source:xyz"]},
    ])
    r = backtest([start, finish], horizon_months=6)["folds"][0]
    assert r["metrics"]["weighted_crossing"]["n_positive"] == 0
