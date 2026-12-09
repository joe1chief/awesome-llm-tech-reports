"""Prospective, availability-gated crossing backtests. Unknown outcomes are not negatives."""

import argparse
from collections import defaultdict
from datetime import timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import fmean

from analytics.prediction.adoption_crossing import (
    BASELINES, HORIZONS, TARGETS, add_months, baseline_scores, build_watchlist, current_features, exact_day,
    train_calibrated, utc_stamp, verified_events,
)

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = "crossing-freeze-v1"
HEX = re.compile(r"[0-9a-f]{64}")
METHODS = (*BASELINES, "weighted_crossing")


def canonical(v):
    return json.dumps(v, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"


def make_snapshot(*, as_of, captured_at, taxonomy_sha256, features, events, coverage):
    """Create a receipt when observing actual inputs, never as a way to backdate later data."""
    out = dict(schema=SCHEMA, as_of=as_of, captured_at=captured_at, taxonomy_sha256=taxonomy_sha256,
               features=features, events=events, coverage=coverage, frozen=True)
    _validate_snapshot(out)
    return {"payload": out, "sha256": sha256(canonical(out).encode()).hexdigest()}


def _validate_snapshot(s):
    cutoff = exact_day(s["as_of"])
    stamp = utc_stamp(s["captured_at"])
    if s["schema"] != SCHEMA or s["frozen"] is not True or stamp.date() != cutoff:
        raise ValueError("Snapshot was not frozen contemporaneously")
    if not isinstance(s["taxonomy_sha256"], str) or not HEX.fullmatch(s["taxonomy_sha256"]):
        raise ValueError("Snapshot must pin the reviewed concept vocabulary")
    if (not isinstance(s["features"], list) or not isinstance(s["events"], list)
            or not isinstance(s["coverage"], dict)):
        raise ValueError("Invalid frozen table containers")
    for row in s["features"]:
        if (row.get("as_of") != s["as_of"] or row.get("time_basis") != "pit_observed_versions"
                or utc_stamp(row.get("inputs_observed_at")) > stamp
                or any(k in row for k in ("cited_by_count", "total_citations", "future_labels"))):
            raise ValueError("Future, unstamped or prohibited feature input")
        if row.get("observed_cutoff") and not utc_stamp(row["inputs_observed_at"]) <= utc_stamp(
            row["observed_cutoff"]
        ) <= stamp:
            raise ValueError("Feature observation cutoff does not fit the sealed receipt")
        if "citation_max_year_used" not in row:
            raise ValueError("Missing citation year ceiling receipt")
        cy = row["citation_max_year_used"]
        if cy is not None and (type(cy) is not int or cy >= cutoff.year):
            raise ValueError("Incomplete/future calendar-year citations are not point-in-time")
        if cy is None and row.get("citation_velocity_pit") is not None:
            raise ValueError("A citation feature without available years is not point-in-time")
    for row in s["events"]:
        if (utc_stamp(row.get("observed_at")) > stamp or not verified_events([row], cutoff)):
            raise ValueError("Future or unverified event in the frozen label inventory")
    for target, state in s["coverage"].items():
        if (target not in TARGETS or type(state.get("complete")) is not bool or
                not isinstance(state.get("scope_id"), str) or not state["scope_id"].strip() or
                exact_day(state["since"]) > cutoff):
            raise ValueError("Invalid target coverage receipt")
    return cutoff


def verify_snapshot(receipt):
    s = receipt["payload"]
    if sha256(canonical(s).encode()).hexdigest() != receipt.get("sha256"):
        raise ValueError("Frozen snapshot digest mismatch")
    return _validate_snapshot(s), s


def _average_precision(rows):
    # Treat equal scores as one threshold. AP is the step-wise area under precision–recall.
    positive = sum(r[2] for r in rows)
    if not positive:
        return None
    cumulative_positive = cumulative_n = 0
    ap = 0.0
    i = 0
    while i < len(rows):
        j = i + 1
        while j < len(rows) and rows[j][0] == rows[i][0]:
            j += 1
        chunk = sum(r[2] for r in rows[i:j])
        cumulative_positive += chunk
        cumulative_n += j - i
        ap += (chunk / positive) * (cumulative_positive / cumulative_n)
        i = j
    return round(ap, 6)


def metrics(scores, labels, leads):
    """Compare only labeled, scored concepts; report score coverage separately."""
    rows = sorted(((sc, cid, labels[cid]) for cid, sc in scores.items() if cid in labels and sc is not None),
                  key=lambda r: (-r[0], r[1]))
    positives = sum(labels.values())
    if not rows:
        return dict(n_candidates=len(labels), n_scored=0, n_positive=positives, precision_at_5=None,
                    precision_at_10=None, recall_at_10=None, pr_auc=None, mean_lead_time_months=None)
    items = [leads[cid] for _, cid, ok in rows[:10] if ok and cid in leads]
    # Unknown feature scores never silently become zeros; missing scored positives still count toward recall/AP.
    missing_positives = positives - sum(x[2] for x in rows)
    ap = _average_precision(rows)
    if positives:
        ap = (ap or 0) * ((positives - missing_positives) / positives)
    return {
        "n_candidates": len(labels), "n_scored": len(rows), "n_positive": positives,
        "precision_at_5": round(sum(x[2] for x in rows[:5]) / min(5, len(labels)), 6),
        "precision_at_10": round(sum(x[2] for x in rows[:10]) / min(10, len(labels)), 6),
        "recall_at_10": round(sum(x[2] for x in rows[:10]) / positives, 6) if positives else None,
        "pr_auc": round(ap, 6) if ap is not None else None,
        "mean_lead_time_months": round(fmean(items), 4) if items else None,
    }


def _classify(start, finish, s, t, slate, target):
    # A scope ID identifies the same reviewed registry across both ends, not a list of fetched pages.
    a, b = s["coverage"].get(target, {}), t["coverage"].get(target, {})
    if (not a.get("complete") or not b.get("complete") or a.get("scope_id") != b.get("scope_id")
            or exact_day(b["since"]) > start):
        return None, None, None, "unverified_negative_coverage"
    old = verified_events(s["events"], start)
    new = verified_events(t["events"], finish)
    baseline = defaultdict(set)
    old_evidence = defaultdict(set)
    old_event_ids = defaultdict(set)
    for e in old:
        if e["target"] == target:
            actor = e["actor_id"]
            cid = e["concept_id"]
            baseline[cid].add(actor)
            old_evidence[cid, actor].update(e["evidence_ids"])
            if isinstance(e.get("event_id"), str):
                old_event_ids[cid, actor].add(e["event_id"])
    dates, censored = defaultdict(list), set()
    for e in new:
        if e["concept_id"] not in slate or e["target"] != target:
            continue
        key = e["concept_id"], e["actor_id"]
        # A refreshed evidence snapshot can assign a new capture timestamp to
        # an already-known claim. That does not make the same source a new event.
        if old_evidence[key].intersection(e["evidence_ids"]) or (
            isinstance(e.get("event_id"), str) and e["event_id"] in old_event_ids[key]
        ):
            continue
        if e.get("event_date_verified") is False and start < e["_observed"] <= finish:
            # Observation of an undated disclosure is not evidence of a new adoption date.
            censored.add(e["concept_id"])
        elif e["_day"] <= start < e["_observed"]:
            # Late-discovered prior support could have invalidated candidate eligibility.
            censored.add(e["concept_id"])
        elif start < e["_day"] <= finish and start < e["_observed"] <= finish:
            dates[e["concept_id"]].append((e["_observed"], e["_day"], e["actor_id"].casefold()))
    labels, leads, positive_details = {}, {}, {}
    for cid in slate.keys() - censored:
        actors, label = set(), 0
        for observed, event, actor in sorted(dates[cid]):
            if target == "lab_to_infra" and actor in baseline[cid]:
                continue
            actors.add(actor)
            if len(actors) >= (2 if target == "lab_to_flagship" else 1):
                # Use observed date for measured prospective lead time, not backfilled published-date proxy.
                label = 1
                leads[cid] = (observed - start).days / 30.4375
                positive_details[cid] = {"concept_id": cid, "qualifying_observation": observed.isoformat(),
                                         "event_date": event.isoformat(), "actors": sorted(actors)}
                break
        labels[cid] = label
    return labels, leads, positive_details, f"censored_prior_discoveries:{len(censored)}"


def backtest(snapshots, *, horizon_months=6, fit_models=False):
    if horizon_months not in HORIZONS:
        raise ValueError("Supported horizons are 6 and 12 months")
    available = {}
    for x in snapshots:
        day, s = verify_snapshot(x)
        if day in available and available[day] != s:
            raise ValueError("Conflicting frozen versions at one cutoff")
        available[day] = s
    folds, excluded = [], []
    history = []
    for start, s in sorted(available.items()):
        finish = add_months(start, horizon_months)
        # Weekly captures seldom land exactly on a calendar-month boundary.
        # A later receipt may establish completed coverage, but cannot contribute
        # events first observed after the fixed outcome cutoff.
        end_capture = next((d for d in sorted(available)
                            if finish <= d <= finish + timedelta(days=8)), None)
        t = available.get(end_capture)
        if not t or t["taxonomy_sha256"] != s["taxonomy_sha256"]:
            excluded.append({"cutoff": start.isoformat(), "reason": "no_matching_outcome_or_vocabulary_changed"})
            continue
        watched = build_watchlist(s["features"], s["events"], as_of=start.isoformat(),
                                  horizon_months=horizon_months, limit=250)
        features = current_features(s["features"], start)
        for target in TARGETS:
            predictions = watched["targets"][target]["candidates"]
            slate = {row["concept_id"]: features[row["concept_id"]] for row in predictions}
            labels, leads, positives, note = _classify(start, finish, s, t, slate, target)
            if labels is None or not labels:
                excluded.append({"cutoff": start.isoformat(), "target": target, "reason": note})
                continue
            scores = baseline_scores(slate)
            scores["weighted_crossing"] = {r["concept_id"]: r["momentum_score"] for r in predictions}
            if fit_models:
                # Prior OUTCOME windows must end before this fold's observation boundary.
                prior = [x for x in history if exact_day(x["available_on"]) < start]
                for algorithm in ("logistic", "hgb"):
                    model, _ = train_calibrated(prior, target=target, horizon_months=horizon_months,
                                                algorithm=algorithm)
                    if model is not None and model.reviewed_through < start:
                        scores[algorithm + "_calibrated"] = {cid: model.predict(f) for cid, f in slate.items()}
            examples = [{"cutoff": start.isoformat(), "label_until": finish.isoformat(),
                         "available_on": end_capture.isoformat(), "target": target,
                         "horizon_months": horizon_months, "fully_observed": True,
                         "features": slate[cid], "label": value} for cid, value in sorted(labels.items())]
            history.extend(examples)
            ranked = [r["concept_id"] for r in predictions if r["concept_id"] in labels]
            folds.append({
                "cutoff": start.isoformat(), "label_until": finish.isoformat(),
                "outcome_capture": end_capture.isoformat(), "target": target, "coverage": note,
                "metrics": {key: metrics(r, labels, leads) for key, r in scores.items()},
                "early_captures": [positives[cid] for cid in ranked[:10] if labels[cid]],
                "false_alarms": [cid for cid in ranked[:10] if not labels[cid]],
                "missed_positives": sorted(cid for cid, label in labels.items() if label and cid not in ranked[:10]),
            })
    return {"schema_version": 1, "horizon_months": horizon_months, "frozen_snapshots": len(available),
            "status": "evaluated" if folds else "not_evaluable", "folds": folds, "excluded": excluded}


def report_md(results):
    lines = ["# Phase 6 prospective crossing backtest", "",
             "Lab → Flagship requires verified observations at two independent organizations in the window. "
             "Lab → Infra requires a newly observed supporting framework; release-note mentions do not qualify.",
             "", "Frozen feature inputs and explicitly covered outcome scopes are required. "
             "Intra-year citations, publication backdating and unreconciled absences are not used. "
             "PR-AUC is step-wise average precision. Precision uses min(K, labeled candidates), with unscored slots left empty. "
             "Lead time uses verified observation dates.", ""]
    for result in results:
        lines.extend([f"## {result['horizon_months']}-month horizon", "",
                      f"Frozen snapshots: **{result['frozen_snapshots']}**; evaluated target folds: **{len(result['folds'])}**.", ""])
        if not result["folds"]:
            lines.extend(["**Not evaluable.** Precision@5/10, Recall@10, PR-AUC and mean lead time are N/A. "
                          "No authentic historical lead-time or false-positive results are available.", ""])
        for row in result["folds"]:
            lines.extend([f"### {row['cutoff']} · {row['target']} through {row['label_until']}", "",
                          f"Outcome capture: {row['outcome_capture']}.", "",
                          "| Method | Labeled / scored | Positive | P@5 | P@10 | R@10 | PR-AUC | Lead months |",
                          "| --- | --- | --- | --- | --- | --- | --- | --- |"])
            for method, m in row["metrics"].items():
                values = [m[k] for k in ("n_positive", "precision_at_5", "precision_at_10", "recall_at_10",
                                         "pr_auc", "mean_lead_time_months")]
                rendered = " | ".join("N/A" if v is None else str(v) for v in values)
                lines.append(f"| {method} | {m['n_candidates']} / {m['n_scored']} | {rendered} |")
            lines.extend(["", "Confirmed early captures: " + (", ".join(
                r["concept_id"] for r in row["early_captures"]) or "none"),
                "Covered false alarms: " + (", ".join(row["false_alarms"]) or "none"), ""])
        if result["excluded"]:
            lines.extend(["Exclusions:", *[f"- {r['cutoff']} · {r.get('target', 'both targets')} · {r['reason']}"
                                           for r in result["excluded"]], ""])
    return "\n".join(lines).rstrip() + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, action="append")
    parser.add_argument("--output", type=Path, default=ROOT / "reports/phase6_crossing_backtest.md")
    parser.add_argument("--fit-models", action="store_true")
    args = parser.parse_args()
    paths = args.snapshot or sorted((ROOT / ".cache/signal_layer").glob("captures/*/bundle.json"))
    frozen = [json.loads(p.read_text(encoding="utf-8")) for p in paths]
    results = [backtest(frozen, horizon_months=h, fit_models=args.fit_models) for h in HORIZONS]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(report_md(results), encoding="utf-8")
    print(f"Crossing backtest: {sum(len(x['folds']) for x in results)} evaluable target folds")


if __name__ == "__main__":
    main()
