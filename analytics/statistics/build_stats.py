"""ReleaseUnit-level descriptive coverage and trends, not estimates of industry prevalence."""
from __future__ import annotations

import calendar
import json
from collections import defaultdict
from datetime import date
from pathlib import Path

import polars as pl
import yaml

from analytics.extraction.taxonomy import sealed_taxonomy

DOMAINS = ("data", "algorithm", "infrastructure", "evaluation")
TIERS = (
    "tier_1_full_report", "tier_2_system_card_or_blog", "tier_3_model_card",
    "tier_4_stub_or_empty", "unknown",
)
METRICS = {"total_params": "parameters", "active_params": "parameters", "context_length": "tokens"}


def _rows(root: Path, relative: str) -> list[dict]:
    return [json.loads(line) for line in (root / relative).read_text().splitlines() if line.strip()]


def _date_bounds(value: object) -> tuple[date, date] | None:
    if not isinstance(value, str):
        return None
    try:
        if len(value) == 7:
            start = date.fromisoformat(value + "-01")
            return start, start.replace(day=calendar.monthrange(start.year, start.month)[1])
        if len(value) == 10:
            exact = date.fromisoformat(value)
            return exact, exact
    except ValueError:
        pass
    return None


def _eligible(value: object, cutoff: date) -> bool:
    bounds = _date_bounds(value)
    return bounds is not None and bounds[1] <= cutoff


def _quarter(month: str) -> str:
    return f"{month[:4]}-Q{(int(month[5:7]) - 1) // 3 + 1}"


def _coverage(n: int, observed: int) -> dict:
    return {
        "N": n, "observed": observed, "unknown": n - observed, "not_applicable": 0,
        "missing_fraction": (n - observed) / n if n else None,
    }


def _dedup_counts(pairs: list[tuple], keys: list[str]) -> dict:
    if not pairs:
        return {}
    frame = pl.DataFrame(pairs, schema=[*keys, "release_unit_id"], orient="row")
    grouped = frame.group_by(keys).agg(pl.col("release_unit_id").n_unique().alias("count"))
    return {tuple(row[key] for key in keys): row["count"] for row in grouped.to_dicts()}


def build_stats(root: Path, *, layer2: dict, as_of: str) -> dict:
    """Build a deterministic statistics payload from the pinned public snapshot."""
    cutoff = date.fromisoformat(as_of)
    all_units = _rows(root, "data/normalized/release_units.jsonl")
    units = {r["release_unit_id"]: r for r in all_units if _eligible(r["first_catalog_date"], cutoff)}
    docs = {r["doc_id"]: r for r in _rows(root, "data/normalized/documents.jsonl")}
    variants = {}
    unit_docs = defaultdict(set)
    for row in _rows(root, "data/normalized/model_variants.jsonl"):
        uid, did = row["release_unit_id"], row["document_id"]
        if uid not in units or did not in docs or not _eligible(row["released_on"], cutoff):
            continue
        published = docs[did].get("published_date")
        if published is not None and not _eligible(published, cutoff):
            continue
        variants[row["variant_id"]] = row
        unit_docs[uid].add(did)

    manifest = root / "data/extracted/manifest.json"
    if manifest.is_file():
        _, taxonomy = sealed_taxonomy(root, json.loads(manifest.read_bytes()))
    else:
        taxonomy = yaml.safe_load((root / "data/taxonomy/seed_taxonomy.yaml").read_text())
    domains = {r["concept_id"]: r["domains"] for r in taxonomy["concepts"]}
    good_evidence = {
        r["evidence_id"]: r for r in _rows(root, "data/extracted/evidence.jsonl")
        if r.get("verified_in_source") is True
        and r.get("source_type") not in {"unknown", "conflict"}
        and r.get("verbatim_quote", "").strip()
    }

    def refs_match(refs: list[str], doc_id: str) -> bool:
        return bool(refs) and all(good_evidence.get(eid, {}).get("doc_id") == doc_id for eid in refs)

    def checked(row: dict) -> bool:
        uid, did = row.get("release_unit_id"), row.get("doc_id")
        variant = row.get("variant_id")
        if variant is not None:
            mapped = variants.get(variant, {})
            if (mapped.get("release_unit_id"), mapped.get("document_id")) != (uid, did):
                return False
        return did in unit_docs.get(uid, ()) and refs_match(row.get("evidence_ids", []), did)

    groups = {}
    months = {}
    denominator = []
    for uid, row in units.items():
        tier = next(
            (t for t in TIERS if any(docs[doc]["disclosure_tier"] == t for doc in unit_docs[uid])),
            "unknown",
        )
        groups[uid] = (row.get("publisher") or "unknown", tier)
        months[uid] = row["first_catalog_date"][:7]
        denominator.append((*groups[uid], uid))

    domain_evidence = []
    eligible_adoptions = defaultdict(set)
    for row in _rows(root, "data/extracted/facts.jsonl"):
        if row.get("record_type") != "adoption_fact" or not checked(row):
            continue
        uid, cid = row["release_unit_id"], row.get("concept_id")
        stance = row.get("stance")
        if stance in {"adopted_production", "ablated_rejected", "baseline_compared", "cited_only"}:
            domain_evidence.extend((*groups[uid], domain, uid) for domain in domains.get(cid, []))
        if stance == "adopted_production":
            eligible_adoptions[uid, cid].update(row["evidence_ids"])

    observed = _dedup_counts(domain_evidence, ["organization", "tier", "domain"])
    org_tier = _dedup_counts(denominator, ["organization", "tier"])
    matrix = [
        {
            "organization": org, "disclosure_tier": tier, "domain": domain,
            **_coverage(org_tier.get((org, tier), 0), observed.get((org, tier, domain), 0)),
        }
        for org in sorted({org for org, _ in org_tier}) for tier in TIERS for domain in DOMAINS
    ]

    adoption = defaultdict(set)
    for edge in layer2.get("edges", []):
        if edge.get("relation") != "adopts":
            continue
        uid, cid = edge.get("release_unit_id"), edge.get("concept_id")
        refs = edge.get("evidence_ids")
        if uid in units and refs and set(refs) <= eligible_adoptions.get((uid, cid), set()):
            for domain in domains.get(cid, []):
                adoption[domain].add(uid)

    period_keys = {
        "monthly": {uid: month for uid, month in months.items()},
        "quarterly": {uid: _quarter(month) for uid, month in months.items()},
    }
    adoption_trends = {}
    for grain, period_by_uid in period_keys.items():
        denominators = _dedup_counts([(p, uid) for uid, p in period_by_uid.items()], ["period"])
        counts = _dedup_counts(
            [(period_by_uid[uid], d, uid) for d, ids in adoption.items() for uid in ids],
            ["period", "domain"],
        )
        adoption_trends[grain] = [
            {"period": p, "domain": d, **_coverage(n, counts.get((p, d), 0))}
            for (p,), n in sorted(denominators.items()) for d in DOMAINS
        ]

    measurements = defaultdict(set)
    ambiguous = 0
    for row in _rows(root, "data/extracted/experiments.jsonl"):
        metric, value = row.get("metric"), row.get("value")
        if (row.get("record_type") != "experiment" or metric not in METRICS
                or row.get("unit") != METRICS[metric] or not checked(row)
                or isinstance(value, bool) or not isinstance(value, int | float)
                or not 0 < value < 2**53 or int(value) != value):
            continue
        scope = json.dumps(row.get("conditions") or {}, sort_keys=True, separators=(",", ":"))
        measurements[row["release_unit_id"], metric, scope].add((row.get("variant_id"), int(value)))

    numeric = []
    for (uid, metric, scope), candidates in sorted(measurements.items()):
        values = {value for _, value in candidates}
        if len(values) != 1:
            ambiguous += 1
            continue
        value = values.pop()
        if metric in {"active_params", "total_params"}:
            totals = measurements.get((uid, "total_params", scope), ())
            active = measurements.get((uid, "active_params", scope), ())
            if any(a > t for av, a in active for tv, t in totals if av == tv):
                ambiguous += 1
                continue
        numeric.append((months[uid], metric, scope, uid, value))

    numeric_summary = {}
    if numeric:
        frame = pl.DataFrame(numeric, schema=["period", "metric", "scope", "uid", "value"], orient="row")
        summary = frame.group_by(["period", "metric", "scope"]).agg(
            pl.col("uid").n_unique().alias("observed"),
            pl.col("value").min().alias("min"), pl.col("value").median().alias("median"),
            pl.col("value").max().alias("max"),
        )
        numeric_summary = {(r["period"], r["metric"], r["scope"]): r for r in summary.to_dicts()}
    scopes = {metric: {"{}"} | {scope for _, m, scope in numeric_summary if m == metric}
              for metric in METRICS}
    numeric_trends = []
    denominators = _dedup_counts([(p, uid) for uid, p in months.items()], ["period"])
    for (month,), n in sorted(denominators.items()):
        for metric, unit in METRICS.items():
            for scope in sorted(scopes[metric]):
                values = numeric_summary.get((month, metric, scope), {})
                numeric_trends.append({
                    "period": month, "metric": metric, "unit": unit, "conditions": json.loads(scope),
                    **_coverage(n, values.get("observed", 0)),
                    **{k: values.get(k) for k in ("min", "median", "max")},
                })

    return {
        "schema_version": 1,
        "methodology": {
            "as_of": cutoff.isoformat(),
            "unit": "ReleaseUnit",
            "N": len(units),
            "catalog_release_units": len(all_units),
            "excluded_after_cutoff_or_unusable_release_date": len(all_units) - len(units),
            "release_window": {"start_month": min(months.values(), default=None), "end_date": cutoff.isoformat()},
            "date_basis": (
                "First catalog release, not first source disclosure. Month-only dates are included only "
                "after the entire month has elapsed. Future explicit document dates are excluded. "
                "Undated documents use available snapshot evidence, not historical as-of provenance."
            ),
            "disclosure_basis": (
                "Each unit belongs to exactly one best available document tier, not a per-domain tier. "
                "Observed means validated Phase 2 concept evidence from an eligible unit document in that "
                "domain (including comparisons/citations), not complete disclosure or adoption."
            ),
            "adoption_basis": (
                "Observed means at least one matching Phase 2 adopted_production fact and a checked Layer 2 "
                "adopts edge in that domain. Cohorts use first catalog dates, not dates adoption became public."
            ),
            "numeric_basis": (
                "Verified Phase 2 numeric experiments only, grouped separately by conditions. Distinct "
                "values within a ReleaseUnit/metric/scope are excluded; agreeing variants count once."
            ),
            "ambiguous_numeric_unit_metric_scopes_excluded": ambiguous,
            "unknown_basis": (
                "Unknown includes unprocessed/not measured/unverified records, not negative results. "
                "Not applicable is reserved for explicit metadata; none is inferred. Multi-domain counts "
                "overlap and must not be summed. Results describe this corpus, not industry prevalence."
            ),
        },
        "disclosure_matrix": matrix,
        "adoption_trends": adoption_trends,
        "numeric_trends": numeric_trends,
    }
