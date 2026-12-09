"""Evidence-separated, uncalibrated Lab-to-Flagship and Lab-to-Infra Watchlists."""

from calendar import monthrange
from dataclasses import dataclass
from datetime import date, datetime
import math
import re
from statistics import fmean, pstdev
from urllib.parse import urlsplit

TARGETS = ("lab_to_flagship", "lab_to_infra")
HORIZONS = (6, 12)
CODE = re.compile(r"[a-z0-9][a-z0-9_-]{0,127}")
FEATURES = {
    "paper_count_m": ("Monthly paper volume", 0.65),
    "paper_growth_6m": ("Six-month paper growth", 0.90),
    "burst_zscore": ("Paper burst", 0.75),
    "unique_institutions_6m": ("Independent institutions", 0.45),
    "frontier_lab_paper_share_6m": ("Frontier lab share", 0.85),
    "citation_velocity_pit": ("Point-in-time citation velocity", 0.30),
    "code_release_rate_6m": ("Code-link share", 0.55),
    "cross_domain_bridge_6m": ("Cross-domain bridge papers", 0.45),
    "core_layer_early_echo": ("Verified citations / ablations", 0.95),
}
BASELINES = {
    "baseline_paper_volume": "paper_count_m",
    "baseline_growth_rate": "paper_growth_6m",
    "baseline_frontier_lab": "frontier_lab_paper_share_6m",
}


def exact_day(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Expected a YYYY-MM-DD date")
    return date.fromisoformat(value)


def utc_stamp(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)", value
    ):
        raise ValueError("Provenance requires an explicit UTC timestamp")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def add_months(day, n):
    i = day.year * 12 + day.month - 1 + n
    y, m = divmod(i, 12)
    return date(y, m + 1, min(day.day, monthrange(y, m + 1)[1]))


def numeric(row, field):
    value = row.get(field)
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
        return None
    return float(value)


def verified_events(events, as_of):
    """Admit dated source-backed, distinct actor events only. Quotes remain outside the ranking."""
    if isinstance(as_of, str):
        as_of = exact_day(as_of)
    out = []
    for e in events:
        if not isinstance(e, dict) or e.get("target") not in TARGETS or e.get("verified") is not True:
            continue
        if (not isinstance(e.get("concept_id"), str) or not CODE.fullmatch(e["concept_id"])
                or not isinstance(e.get("actor_id"), str) or not e["actor_id"].strip()):
            continue
        refs = e.get("evidence_ids")
        if not isinstance(refs, list) or not refs or not all(isinstance(r, str) and r.strip() for r in refs):
            continue
        try:
            day = exact_day(e.get("event_date"))
            observed = utc_stamp(e.get("observed_at")).date()
        except ValueError:
            continue
        if day <= observed <= as_of:
            out.append({**e, "actor_id": " ".join(e["actor_id"].split()).casefold(),
                        "_day": day, "_observed": observed})
    return out


def current_features(rows, as_of):
    """Pick the latest known row for each concept, without ever crossing the current slice."""
    if isinstance(as_of, str):
        as_of = exact_day(as_of)
    latest = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        cid, month = row.get("concept_id"), row.get("month")
        if not isinstance(cid, str) or not CODE.fullmatch(cid) or not isinstance(month, str) or not re.fullmatch(r"\d{4}-\d{2}", month):
            continue
        try:
            first = date.fromisoformat(month + "-01")
            cutoff = exact_day(row["as_of"]) if row.get("as_of") else None
        except ValueError:
            continue
        if first > as_of or (cutoff is not None and not first <= cutoff <= as_of):
            continue
        # An undated aggregate for a partial month can include data after the requested cutoff.
        if cutoff is None and first.replace(day=monthrange(first.year, first.month)[1]) > as_of:
            continue
        rank = first, cutoff or first.replace(day=monthrange(first.year, first.month)[1])
        if cid not in latest or rank > latest[cid][0]:
            latest[cid] = (rank, row)
        elif rank == latest[cid][0] and row != latest[cid][1]:
            raise ValueError(f"Conflicting signal rows for {cid} at {month}")
    return {cid: row for cid, (_, row) in latest.items()}


def _papers(row, as_of):
    p = row.get("representative_papers", [])
    out = []
    if not isinstance(p, list):
        return out
    for paper in p:
        if not isinstance(paper, dict):
            continue
        try:
            day = exact_day(paper.get("published_v1_date", paper.get("published_date")))
            url = urlsplit(paper.get("url", ""))
            port = url.port
        except (ValueError, TypeError):
            continue
        title = paper.get("title")
        if (not isinstance(title, str) or not title.strip() or day > as_of or url.scheme != "https"
                or url.hostname not in {"arxiv.org", "www.arxiv.org"} or not url.path.startswith("/abs/")
                or url.username or url.password or url.query or url.fragment or port):
            continue
        out.append({"title": " ".join(title.split())[:300], "url": url.geturl(),
                    "published_v1_date": day.isoformat()})
    return out[:4]


def _drivers(rows, target):
    out = {}
    for field, (label, weight) in FEATURES.items():
        vals = {cid: numeric(r, field) for cid, r in rows.items()}
        valid = [v for v in vals.values() if v is not None]
        if len(valid) < 2:
            continue
        mean, scale = fmean(valid), pstdev(valid)
        if not scale:
            continue
        if target == "lab_to_infra" and field in {"code_release_rate_6m", "cross_domain_bridge_6m"}:
            weight *= 1.4
        for cid, v in vals.items():
            if v is not None:
                score = weight * max(-3.0, min(3.0, (v - mean) / scale))
                out.setdefault(cid, []).append({"feature": field, "label": label,
                                                "value": v, "contribution": round(score, 5)})
    return out


def baseline_scores(rows):
    return {name: {cid: numeric(r, key) for cid, r in rows.items()} for name, key in BASELINES.items()}


def build_watchlist(feature_rows, events=(), *, as_of, horizon_months=6, limit=10, ranked_models=None):
    """Return relative rankings. A high rank is not an estimated chance of adoption."""
    cutoff = exact_day(as_of)
    if horizon_months not in HORIZONS or type(limit) is not int or not 1 <= limit <= 250:
        raise ValueError("Expected 6 or 12 months and a rank limit from 1 to 250")
    observed = verified_events(events, cutoff)
    latest = current_features(feature_rows, cutoff)
    latest = {cid: r for cid, r in latest.items() if ((numeric(r, "paper_count_m") or 0) > 0
              or (numeric(r, "paper_count_6m") or 0) > 0 or _papers(r, cutoff))}
    targets = {}
    for target in TARGETS:
        actors = {cid: {e["actor_id"].casefold() for e in observed if
                         e["concept_id"] == cid and e["target"] == target} for cid in latest}
        active = {cid: r for cid, r in latest.items() if len(actors[cid]) < 2}
        local = _drivers(active, target)
        model = (ranked_models or {}).get(target)
        records = []
        for cid, row in active.items():
            ds = local.get(cid, [])
            score = sum(x["contribution"] for x in ds) / max(len(ds), 1) ** 0.5
            record = {
                "concept_id": cid, "momentum_score": round(score, 5),
                "drivers": sorted(ds, key=lambda d: (-abs(d["contribution"]), d["feature"]))[:3],
                "representative_papers": _papers(row, cutoff),
                "current_stage": "documented_actor" if actors[cid] else "no_confirmed_actor_in_inventory",
                "known_actor_count": len(actors[cid]),
            }
            if isinstance(model, CalibratedRanker) and model.target == target                     and model.horizon_months == horizon_months and model.reviewed_through < cutoff:
                record["probability"] = round(model.predict(row), 5)
            records.append(record)
        records.sort(key=lambda r: (-r.get("probability", r["momentum_score"]), r["concept_id"]))
        for i, rec in enumerate(records):
            rec["rank"] = i + 1
            rec["rank_band"] = ("High" if rec["momentum_score"] > 0 and i < min(3, (len(records) + 3) // 4)
                                else "Medium" if rec["momentum_score"] > 0 else "Watch")
        targets[target] = {"status": "ranked" if records else "insufficient_observed_signal",
                           "candidates": records[:limit],
                           "candidate_count": len(records),
                           "availability": "Missing actor evidence is not evidence of non-adoption."}
    return {"schema_version": 1, "as_of": as_of, "horizon_months": horizon_months,
            "calibration": "held_out_temporal" if any(
                "probability" in r for x in targets.values() for r in x["candidates"]) else "uncalibrated_rank_only",
            "targets": targets}


def _vector(row):
    # Explicit missingness flags keep unavailable inputs distinct from an observed zero.
    numbers = [numeric(row, k) for k in FEATURES]
    return [n if n is not None else 0 for n in numbers] + [int(n is None) for n in numbers]


@dataclass(frozen=True)
class CalibratedRanker:
    target: str
    horizon_months: int
    reviewed_through: date
    estimator: object
    calibrator: object
    brier: float

    def predict(self, row):
        p = self.estimator.predict_proba([_vector(row)])[0][1]
        return float(self.calibrator.predict_proba([[p]])[0][1])


def train_calibrated(examples, *, target, horizon_months, algorithm="logistic"):
    """Optional sklearn model, with disjoint cutoff/label windows and held-out Brier gate."""
    if target not in TARGETS or horizon_months not in HORIZONS or algorithm not in {"logistic", "hgb"}:
        raise ValueError("Unknown model lane")
    rows = []
    for e in examples:
        if (e.get("target") == target and e.get("horizon_months") == horizon_months
                and e.get("fully_observed") is True and type(e.get("label")) is int and e["label"] in (0, 1)):
            cutoff, label_end = exact_day(e["cutoff"]), exact_day(e["label_until"])
            if label_end != add_months(cutoff, horizon_months):
                raise ValueError("Misaligned training label window")
            available = exact_day(e["available_on"]) if e.get("available_on") else label_end
            if available < label_end:
                raise ValueError("An outcome capture cannot predate the label endpoint")
            rows.append((cutoff, available, e["features"], e["label"]))
    dates = sorted({x[0] for x in rows})
    if len(dates) < 3:
        return None, "insufficient_independent_cutoffs"
    i, j = len(dates) // 2, 3 * len(dates) // 4
    a, b = dates[i], dates[max(i + 1, j)]
    train = [r for r in rows if r[1] < a]
    calibrate = [r for r in rows if r[0] >= a and r[1] < b]
    validate = [r for r in rows if r[0] >= b]
    for batch, threshold in ((train, 25), (calibrate, 10), (validate, 10)):
        if min(sum(r[3] for r in batch), sum(1 - r[3] for r in batch)) < threshold:
            return None, "insufficient_observed_labels"
    try:
        from sklearn.ensemble import HistGradientBoostingClassifier
        from sklearn.linear_model import LogisticRegression
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
    except ImportError:
        return None, "optional_sklearn_not_installed"

    model = (make_pipeline(StandardScaler(), LogisticRegression(C=0.3, max_iter=500)) if algorithm == "logistic"
             else HistGradientBoostingClassifier(max_iter=80, max_leaf_nodes=7, l2_regularization=1.0,
                                                 random_state=0))
    model.fit([_vector(r[2]) for r in train], [r[3] for r in train])
    calibration = LogisticRegression(C=1.0, max_iter=500)
    calibration.fit([[v[1]] for v in model.predict_proba([_vector(r[2]) for r in calibrate])],
                    [r[3] for r in calibrate])
    probabilities = calibration.predict_proba([[v[1]] for v in model.predict_proba(
        [_vector(r[2]) for r in validate])])
    brier = fmean((pp[1] - r[3]) ** 2 for pp, r in zip(probabilities, validate, strict=True))
    reference_rate = fmean(r[3] for r in calibrate)
    reference = fmean((reference_rate - r[3]) ** 2 for r in validate)
    if not brier < reference:
        return None, "failed_heldout_calibration_guard"
    return CalibratedRanker(target, horizon_months, max(r[1] for r in validate),
                            model, calibration, float(brier)), "held_out_temporal"
