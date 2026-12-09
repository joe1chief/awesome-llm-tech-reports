"""Descriptive, evidence-linked research leads; never used to write fact edges."""

from __future__ import annotations

import calendar
import hashlib
import math
from collections import defaultdict
from datetime import date
from itertools import combinations

import networkx as nx


def _node_id(node):
    return node.get("concept_id") or node.get("id")


def _organizations(rows):
    names = {e["org"].strip().casefold() for e in rows if isinstance(e.get("org"), str)}
    return names - {"", "unknown", "unspecified", "n/a"}


def _ids(rows, key):
    return sorted({e[key] for e in rows if e.get(key)})


def _valid_month(month):
    try:
        return date.fromisoformat(f"{month}-01").isoformat()[:7] == month
    except (ValueError, TypeError):
        return False


def _visible_at(month, as_of):
    year, mo = map(int, month.split("-"))
    # A month-only value cannot establish visibility in a partial month.
    return date(year, mo, calendar.monthrange(year, mo)[1]) <= as_of


def _preceding_months(as_of, n=6):
    ix = as_of.year * 12 + as_of.month - 1
    if as_of.day < calendar.monthrange(as_of.year, as_of.month)[1]:
        ix -= 1
    return [f"{i // 12:04d}-{i % 12 + 1:02d}" for i in range(ix - n + 1, ix + 1)]


def _baselines(layer1, as_of):
    graph = nx.Graph()
    observations = defaultdict(dict)
    for edge in layer1.get("edges", []):
        if edge.get("scope") != "document" or not edge.get("evidence_ids"):
            continue
        u, v = edge.get("source"), edge.get("target")
        first, last = edge.get("first_seen_month"), edge.get("last_seen_month")
        if not u or not v or u == v or not _valid_month(first) or not _valid_month(last) or first > last:
            continue
        # Do not infer historical inputs from an aggregate that spans the cutoff.
        if layer1.get("as_of") != as_of.isoformat() and not _visible_at(last, as_of):
            continue
        graph.add_edge(u, v)
        weight = edge.get("momentum_score")
        if isinstance(weight, (int, float)) and math.isfinite(weight):
            observations[u][v] = weight
            observations[v][u] = weight
    candidates = sorted({tuple(sorted((u, v))) for hub in graph
                         for u, v in combinations(sorted(graph[hub]), 2)
                         if not graph.has_edge(u, v)})
    results = []
    for u, v in candidates:
        shared = sorted(nx.common_neighbors(graph, u, v))
        a, b = set(graph[u]), set(graph[v])
        values = [min(observations[u][w], observations[v][w]) for w in shared
                  if w in observations[u] and w in observations[v]]
        results.append({
            "source": u, "target": v, "common_neighbors": len(shared),
            "jaccard": round(len(shared) / len(a | b), 6),
            "adamic_adar": round(sum(1 / math.log(graph.degree(w)) for w in shared), 6),
            "temporal_growth": round(sum(values) / len(values), 6) if values else None,
            "common_neighbor_ids": shared,
        })
    return results


def _gap(detector, key, concepts, rows, status, score, reason, coverage):
    digest = hashlib.sha256(f"{detector}:{key}".encode()).hexdigest()[:20]
    return {
        "gap_id": f"gap:{digest}", "detector": detector,
        "concept_ids": sorted(concepts),
        "release_unit_ids": _ids(rows, "release_unit_id"),
        "evidence_ids": sorted({ev for row in rows for ev in row["evidence_ids"]}),
        "status": status, "score": round(score, 6), "reason": reason, "coverage": coverage,
    }


def detect_gaps(layer1: dict, layer2: dict, *, as_of: str) -> dict:
    """Rank evidence-linked leads and publish explicit non-observation diagnostics.

    Month-only evidence is admitted only after the end of its month, unless a
    verified day-level `available_date` is present. The input must itself have
    been constructed for the cutoff for a strict historical backtest.
    """
    cutoff = date.fromisoformat(as_of)
    nodes = {_node_id(n): n for n in layer1.get("nodes", []) if _node_id(n)}

    def visible(edge):
        if not edge.get("evidence_ids") or not edge.get("release_unit_id"):
            return False
        observed_on = edge.get("observed_on") or edge.get("available_date")
        if observed_on:
            try:
                return date.fromisoformat(observed_on) <= cutoff
            except (TypeError, ValueError):
                return False
        return _valid_month(edge.get("month")) and _visible_at(edge["month"], cutoff)

    rows = [e for e in layer2.get("edges", []) if visible(e)]

    def matching(relation):
        return [e for e in rows if e.get("relation") == relation]

    adopters = defaultdict(list)
    for e in matching("adopts"):
        concept = e.get("concept_id") or e.get("target")
        if concept in nodes:
            adopters[concept].append(e)
    gaps = []
    diagnostics = {}
    eligible_infra, unknown_model_scope, usage_stage_gap = 0, 0, 0
    implementations = defaultdict(list)
    for e in matching("implements"):
        implementations[e.get("concept_id") or e.get("target")].append(e)
    for c, adopted in sorted(adopters.items()):
        node = nodes[c]
        if node.get("node_type") != "mechanism" or "algorithm" not in node.get("domains", []):
            continue
        if len(_organizations(adopted)) < 2:
            continue
        eligible_rows = [e for e in adopted if e.get("flagship") is True or e.get("open_weights") is True]
        eligible_orgs = _organizations(eligible_rows)
        if len(eligible_orgs) < 2:
            unknown_model_scope += 1
            continue
        # Training and inference implementations are not interchangeable.
        # Raw cohort edges are marked with an explicit stage field (None is unknown).
        if any("observed_usage_stage" in e for e in eligible_rows):
            stages = {stage: [e for e in eligible_rows if e.get("observed_usage_stage") == stage]
                      for stage in ("training", "inference")}
            comparable = [(stage, rows) for stage, rows in stages.items() if len(_organizations(rows)) >= 2]
            if not comparable:
                usage_stage_gap += 1
                continue
            selected_stage, eligible_rows = min(comparable, key=lambda item: (-len(_organizations(item[1])), item[0]))
            eligible_orgs = _organizations(eligible_rows)
        else:
            selected_stage = None
        eligible_infra += 1
        supported = [e for e in implementations[c] if selected_stage is None or e.get("observed_usage_stage") == selected_stage]
        qualified_support = [e for e in supported if e.get("mainstream_framework") is True]
        adoption_months = sorted({e["month"] for e in eligible_rows if _valid_month(e.get("month"))})
        second_org_month = next((m for m in adoption_months if len(_organizations(
            e for e in eligible_rows if _valid_month(e.get("month")) and e["month"] <= m)) >= 2), None)
        support_months = [e["month"] for e in qualified_support if _valid_month(e.get("month"))]
        first_observed_support = min(support_months, default=None)
        lag_months = None
        if qualified_support:
            if not second_org_month or not first_observed_support or first_observed_support <= second_org_month:
                continue
            y_support, m_support = map(int, first_observed_support.split("-"))
            y_adoption, m_adoption = map(int, second_org_month.split("-"))
            lag_months = 12 * (y_support - y_adoption) + m_support - m_adoption
        gaps.append(_gap(
            "infra_lag", c, {c}, eligible_rows + supported,
            "observed_date_gap" if lag_months is not None else "needs_framework_inventory",
            len(eligible_orgs),
            ("First implementation observed in this corpus is dated after second-org adoption; earlier support remains possible."
             if lag_months is not None else
             "Multiple independent organizations disclose adoption; compare dated framework support before claiming lag."),
            {"adopting_org_count": len(eligible_orgs), "matched_usage_stage": selected_stage,
             "adopting_release_unit_count": len(_ids(eligible_rows, "release_unit_id")),
             "verified_implementation_edges": len(supported), "framework_inventory_complete": False,
             "second_org_adoption_month": second_org_month,
             "first_observed_mainstream_support_month": first_observed_support,
             "observed_date_gap_months": lag_months},
        ))
    diagnostics["infra_lag"] = {
        "qualifying_mechanisms": eligible_infra, "mechanisms_with_unproven_model_scope": unknown_model_scope,
        "mechanisms_without_two_orgs_in_same_documented_stage": usage_stage_gap,
        "implements_edges": len(matching("implements")), "framework_inventory_complete": False,
        "interpretation": "Missing implementation edges are unknown, not unsupported.",
    }

    grouped = defaultdict(dict)
    for c, adopted in sorted(adopters.items()):
        node = nodes[c]
        if node.get("problem_group") and node.get("node_type") == "mechanism":
            grouped[node["problem_group"]][c] = adopted
    eligible_groups = 0
    for group, mechanisms in sorted(grouped.items()):
        combined = [e for group_rows in mechanisms.values() for e in group_rows]
        orgs = _organizations(combined)
        if len(orgs) < 2:
            continue
        eligible_groups += 1
        org_sets = {c: _organizations(es) for c, es in mechanisms.items()}
        org_counts = {c: len(os) for c, os in org_sets.items()}
        portfolios = {o: {c for c, os in org_sets.items() if o in os} for o in orgs}
        distances = [1 - len(left & right) / len(left | right)
                     for left, right in combinations((portfolios[o] for o in sorted(orgs)), 2)]
        mean_distance = sum(distances) / len(distances)
        represented = sum(org_counts.values())
        p = [n / represented for n in org_counts.values() if n]
        entropy = -sum(q * math.log(q) for q in p) / math.log(len(p)) if len(p) > 1 else 0
        leading_fraction = max(org_counts.values()) / len(orgs)
        kind = "sample_divergence" if len(p) >= 2 and entropy >= 0.75 and mean_distance >= 0.5 else (
            "sample_concentration" if leading_fraction >= 0.75 and mean_distance < 0.5 else "mixed_sample")
        gaps.append(_gap(
            "design_space_divergence", group, set(mechanisms), combined, kind, len(orgs) + entropy,
            "Within-sample mechanism distribution over independent organizations; not a prevalence estimate for the industry.",
            {"problem_group": group, "org_count": len(orgs), "release_unit_count": len(_ids(combined, "release_unit_id")),
             "organizations_per_mechanism": org_counts, "normalized_entropy": round(entropy, 6),
             "leading_org_fraction": round(leading_fraction, 6),
             "mean_inter_org_jaccard_distance": round(mean_distance, 6), "multi_mechanism_orgs_allowed": True},
        ))
    diagnostics["design_space_divergence"] = {
        "groups_seen": len(grouped), "groups_with_two_or_more_independent_orgs": eligible_groups,
        "interpretation": "Distribution is conditional on observed adoption, not evidence of exclusivity or industry convergence.",
    }

    claims = defaultdict(list)
    benchmarks = defaultdict(list)
    for e in matching("claims_capability"):
        c = e.get("concept_id") or e.get("target")
        if c in nodes:
            claims[c].append(e)
    for e in matching("evaluated_on"):
        if e.get("public_benchmark") is True:
            for c in sorted(set(e.get("capability_ids") or [])):
                benchmarks[c].append(e)
    eligible_capabilities = 0
    for c, claim_rows in sorted(claims.items()):
        orgs = _organizations(claim_rows)
        units = _ids(claim_rows, "release_unit_id")
        if len(orgs) < 2 or len(units) < 3:
            continue
        eligible_capabilities += 1
        evaluations = benchmarks[c]
        by_benchmark = defaultdict(list)
        for e in evaluations:
            by_benchmark[e.get("target")].append(e)
        if any(target and len(_organizations(entries)) >= 2 for target, entries in by_benchmark.items()):
            continue
        gaps.append(_gap(
            "eval_lag", c, {c}, claim_rows + evaluations, "needs_benchmark_inventory",
            len(orgs) + len(units) / 10, "Repeated capability claims have no observed common public benchmark used across organizations.",
            {"claim_org_count": len(orgs), "claim_release_unit_count": len(units),
             "public_benchmarks_seen": len({k for k in by_benchmark if k}), "benchmark_inventory_complete": False},
        ))
    diagnostics["eval_lag"] = {
        "observed_capabilities": len(claims), "repeated_cross_org_capabilities": eligible_capabilities,
        "evaluated_on_edges": len(matching("evaluated_on")), "benchmark_inventory_complete": False,
        "interpretation": "Unobserved public benchmarks are not evidence of benchmark absence.",
    }

    support = defaultdict(lambda: defaultdict(list))
    for relation in ("evaluates_ablation", "rejects_in_ablation", "independently_replicates"):
        for e in matching(relation):
            c = e.get("concept_id") or e.get("target")
            support[c][relation].append(e)
    widely_adopted = 0
    for c, adopted in sorted(adopters.items()):
        orgs = _organizations(adopted)
        if len(orgs) < 2 or nodes[c].get("node_type") != "mechanism":
            continue
        widely_adopted += 1
        ablations = support[c]["evaluates_ablation"] + support[c]["rejects_in_ablation"]
        replication = support[c]["independently_replicates"]
        # Compare evidence per adopting release; unrelated evidence cannot
        # supply coverage for a different version or organization.
        unit_ids = set(_ids(adopted, "release_unit_id"))
        ablations = [e for e in ablations if e["release_unit_id"] in unit_ids]
        replication = [e for e in replication if e["release_unit_id"] in unit_ids]
        ablated, replicated = set(_ids(ablations, "release_unit_id")), set(_ids(replication, "release_unit_id"))
        n = len(unit_ids)
        missing_fraction = (2 * n - len(ablated) - len(replicated)) / (2 * n)
        if missing_fraction < 0.5:
            continue
        gaps.append(_gap(
            "evidence_gap", c, {c}, adopted + ablations + replication, "needs_evidence_inventory",
            len(orgs) * missing_fraction, "Observable adoption outpaces linked ablation or independent-replication evidence in this corpus.",
            {"adopting_org_count": len(orgs), "adopting_release_unit_count": n,
             "release_units_with_ablation": len(ablated), "release_units_with_independent_replication": len(replicated),
             "unobserved_evidence_fraction": round(missing_fraction, 6), "external_inventory_complete": False},
        ))
    diagnostics["evidence_gap"] = {
        "widely_adopted_mechanisms": widely_adopted, "external_inventory_complete": False,
        "interpretation": "Missing links are corpus coverage limits, not proof that experiments do not exist.",
    }

    gaps.sort(key=lambda g: (-g["score"], g["detector"], g["gap_id"]))
    for name, diag in diagnostics.items():
        diag["lead_count"] = sum(g["detector"] == name for g in gaps)
        diag["status"] = "leads_observed" if diag["lead_count"] else "no_qualifying_lead"
    return {"gaps": gaps, "detectors": diagnostics, "baselines": _baselines(layer1, cutoff),
            "as_of": as_of, "dated_fact_edges_used": len(rows),
            "score_scope": "Heuristics for triage, not confidence probabilities; detector scores are not calibrated across detectors.",
            "baseline_scope": "Document co-occurrence nonedges reachable in two hops; temporal growth is the mean weaker slope across shared-neighbor paths.",
            "window_months": _preceding_months(cutoff)}
