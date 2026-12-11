"""Build the two observed layers from sealed Phase 1 and Phase 2 data."""

from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
from itertools import combinations
import json
from pathlib import Path
import random
import re

import networkx as nx
import polars as pl

from analytics.extraction.taxonomy import normalize_label, sealed_taxonomy

SCOPES = ("document", "section")
RELATIONS = (
    "adopts", "rejects_in_ablation", "trained_on", "derived_from", "evaluated_on", "implements", "addresses",
)
STANCE_TO_RELATION = {"adopted_production": "adopts", "ablated_rejected": "rejects_in_ablation"}
STANCE = {*STANCE_TO_RELATION, "baseline_compared", "cited_only", "not_disclosed"}
DOMAIN_CENTERS = {
    "data": (0.25, 0.25), "algorithm": (0.75, 0.25),
    "infrastructure": (0.25, 0.75), "evaluation": (0.75, 0.75),
}
LAYOUT_SEED = 20261208
HEX = re.compile(r"[a-f0-9]{64}")
ACRONYM = re.compile(r"[A-Z][A-Z0-9-]{1,7}")
TEMPORAL_BASIS = (
    "Calendar months by known document publication or catalog release proxy, whichever is later. "
    "These are not independently established emergence dates. Rebuilding historical dates from current "
    "inputs is retrospective, not a leakage-free backtest. Preserve input snapshots for prospective tests."
)


def _index(rows, key):
    out = {}
    for row in rows:
        code = row[key]
        if not isinstance(code, str) or not code or code in out:
            raise ValueError(f"missing or duplicate {key}: {code!r}")
        out[code] = row
    return out


def _id(kind, *parts):
    data = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return f"{kind}:{sha256(data).hexdigest()[:24]}"


def _interval(value):
    if not value:
        return None
    if re.fullmatch(r"\d{4}-\d{2}", value):
        return date.fromisoformat(value + "-01")
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return date.fromisoformat(value)
    raise ValueError(f"invalid catalog date: {value!r}")


def _months(end):
    stop = end.year * 12 + end.month - 1
    return [f"{i // 12:04d}-{i % 12 + 1:02d}" for i in range(stop - 5, stop + 1)]


def _patterns(concepts):
    patterns = {}
    for concept_id, concept in concepts.items():
        terms = set()
        for alias in [concept["canonical_name"], *concept["aliases"]]:
            label = normalize_label(alias)
            # Short abbreviations are too ambiguous for quote-only discovery.
            # Phase 2's independently gated concept labels are accepted separately.
            if len(label) >= 4 and not ACRONYM.fullmatch(alias):
                terms.add(label)
        if terms:
            body = "|".join(re.escape(term) for term in sorted(terms, key=lambda term: (-len(term), term)))
            patterns[concept_id] = re.compile(r"(?<!\w)(?:" + body + r")(?!\w)")
    return patterns


def _validate_evidence(row, documents, ledger):
    doc_id = row["doc_id"]
    entry = ledger.get(doc_id, {})
    source_hash = row.get("source_sha256", "")
    section_id = row.get("section_id")
    quote = row.get("verbatim_quote")
    return (
        doc_id in documents
        and entry.get("parser") == "parsed"
        and entry.get("extraction") == "complete"
        and isinstance(source_hash, str) and HEX.fullmatch(source_hash)
        and source_hash == entry.get("source_sha256")
        and row.get("parser_version") == entry.get("parser_version")
        and isinstance(row.get("doc_text_hash"), str) and HEX.fullmatch(row["doc_text_hash"])
        and row.get("extraction_method") == "llm_then_exact_quote"
        and row.get("verified_in_source") is True
        and isinstance(row.get("section_path"), list) and bool(row["section_path"])
        and all(isinstance(s, str) and s.strip() for s in row["section_path"])
        and isinstance(section_id, str) and section_id
        and isinstance(quote, str) and quote.strip()
        and row.get("evidence_id") == _id("ev", doc_id, source_hash, section_id, quote)
    )


def _scope(row, bindings, evidence, *, explicit=False):
    key = row["doc_id"], row["release_unit_id"]
    refs = row.get("evidence_ids")
    if (
        key not in bindings
        or (row.get("variant_id") is not None and row["variant_id"] not in bindings[key])
        or not isinstance(refs, list) or not refs or len(set(refs)) != len(refs)
        or any(
            ref not in evidence or evidence[ref]["doc_id"] != row["doc_id"]
            or (explicit and evidence[ref].get("source_type") != "explicit_disclosure")
            for ref in refs
        )
    ):
        raise ValueError(f"invalid document/release/variant/evidence binding: {row!r}")
    return refs


def _section_key(row):
    # HTML parsing may split a titled heading across several paragraphs; merge
    # those by semantic heading path, but never merge bare PDF fallback pages.
    path = tuple(normalize_label(item) for item in row["section_path"])
    return path if path not in {("document",), ("untitled",)} else path + (row["section_id"],)


def _layout(concepts, edges):
    graph = nx.Graph()
    graph.add_nodes_from(sorted(concepts))
    for edge in edges:
        if edge["scope"] == "document":
            graph.add_edge(edge["source"], edge["target"], weight=edge["release_unit_count"])
    anchors = {}
    for key in sorted(concepts):
        group = concepts[key]["domains"][0]
        rng = random.Random(f"{LAYOUT_SEED}:{key}")
        x, y = DOMAIN_CENTERS[group]
        anchors[key] = (x + rng.uniform(-0.17, 0.17), y + rng.uniform(-0.17, 0.17))
    result = {}
    for key, (x, y) in anchors.items():
        group = concepts[key]["domains"][0]
        weights = [
            (neighbor, graph[key][neighbor]["weight"]) for neighbor in sorted(graph.neighbors(key))
            if concepts[neighbor]["domains"][0] == group
        ]
        if weights:
            total = sum(weight for _, weight in weights)
            dx, dy = (
                sum(anchors[neighbor][axis] * weight for neighbor, weight in weights) / total - anchors[key][axis]
                for axis in (0, 1)
            )
            # Adding arbitrary neighbors cannot displace an anchor by > .02 per axis.
            x += max(-.02, min(.02, dx * .14))
            y += max(-.02, min(.02, dy * .14))
        result[key] = {"x": round(x, 6), "y": round(y, 6), "primary_domain": group}
    return result


def _make_pair_edges(scopes, observation_date, units, windows, coverage):
    rows = []
    for (scope, doc_id, unit_id, _), concepts in sorted(scopes.items()):
        for left, right in combinations(sorted(concepts), 2):
            rows.append({
                "scope": scope, "source": left, "target": right, "release_unit_id": unit_id,
                "org": units[unit_id]["publisher"], "month": observation_date[doc_id, unit_id].isoformat()[:7],
                "doc_id": doc_id, "evidence_ids": sorted(concepts[left] | concepts[right]),
            })
    if not rows:
        return []
    frame = pl.DataFrame(rows)
    # Attribute a ReleaseUnit once per pair to the month of its first known
    # observation, even if a later revision/report reiterates the same pair.
    frame = frame.with_columns(
        pl.col("month").min().over("scope", "source", "target", "release_unit_id").alias("unit_first_month")
    )
    grouped = (
        frame
        .group_by("scope", "source", "target")
        .agg(
            pl.col("release_unit_id").unique().sort().alias("release_unit_ids"),
            pl.col("org").unique().sort().alias("organizations"),
            pl.col("doc_id").n_unique().alias("document_count"),
            pl.col("month").min().alias("first_seen_month"),
            pl.col("month").max().alias("last_seen_month"),
            pl.col("evidence_ids").explode().unique().sort().alias("evidence_ids"),
            *(
                pl.col("release_unit_id").filter(pl.col("unit_first_month") == month).n_unique().alias(month)
                for month in windows
            ),
        )
        .sort("scope", "source", "target")
    )
    edges = []
    for row in grouped.to_dicts():
        counts = [row.pop(month) for month in windows]
        # Ordinary least-squares slope on six equally spaced calendar months, including zero sample counts.
        slope = sum((i - 2.5) * n for i, n in enumerate(counts)) / 17.5
        edges.append({
            **row, "edge_id": _id("cooccurs", row["scope"], row["source"], row["target"]),
            "release_unit_count": len(row["release_unit_ids"]), "org_count": len(row["organizations"]),
            "momentum_score": round(slope, 6),
            "monthly_release_unit_counts": dict(zip(windows, counts, strict=True)),
            "scope_coverage": coverage[row["scope"]],
        })
    return edges


def build_graph(root: Path, as_of: str) -> dict:
    """Verify recorded Phase 2 provenance and materialize observed layers as of YYYY-MM-DD."""
    cutoff = date.fromisoformat(as_of)
    if as_of != cutoff.isoformat():
        raise ValueError("as_of must be in YYYY-MM-DD format")
    root = Path(root)
    input_sha256 = {}

    def data(path, expected=None, *, require_hash=False):
        raw = (root / path).read_bytes()
        checksum = sha256(raw).hexdigest()
        if (require_hash or expected is not None) and checksum != expected:
            raise ValueError(f"sealed Phase 1/2 input hash mismatch: {path}")
        input_sha256[path] = checksum
        if path.endswith(".jsonl"):
            return [json.loads(line) for line in raw.splitlines() if line.strip()]
        return json.loads(raw) if path.endswith(".json") else None

    normalized = "data/normalized"
    extracted = "data/extracted"
    p1 = data(f"{normalized}/manifest.json")
    p2 = data(f"{extracted}/manifest.json")
    if p1.get("catalog_sha256") != p2["catalog_sha256"]:
        # The live catalog changes more frequently. A graph uses a matched *frozen* Phase 1/2 snapshot.
        raise ValueError("Phase 1/2 catalog snapshots are not aligned")

    def phase1(filename):
        return data(f"{normalized}/{filename}", p1["output_sha256"].get(filename), require_hash=True)

    def phase2(filename):
        path = f"{extracted}/{filename}"
        return data(path, p2["output_sha256"].get(path), require_hash=True)

    units = _index(phase1("release_units.jsonl"), "release_unit_id")
    variants = _index(phase1("model_variants.jsonl"), "variant_id")
    documents = _index(phase1("documents.jsonl"), "doc_id")
    taxonomy_file = "data/taxonomy/seed_taxonomy.yaml"
    source, vocabulary = sealed_taxonomy(root, p2)
    input_sha256[taxonomy_file] = sha256(source.read_bytes()).hexdigest()
    taxonomy = _index(vocabulary["concepts"], "concept_id")
    facts = _index(phase2("facts.jsonl"), "fact_id")
    experiments = _index(phase2("experiments.jsonl"), "experiment_id")
    evidence = _index(phase2("evidence.jsonl"), "evidence_id")
    ledger = _index(p2["documents"], "doc_id")
    for bucket, rows in (("facts", facts), ("experiments", experiments), ("evidence", evidence)):
        if p2["counts"][bucket] != len(rows):
            raise ValueError(f"Phase 2 manifest row count mismatch: {bucket}")

    bindings = defaultdict(set)
    unit_dates = {key: _interval(unit["first_catalog_date"]) for key, unit in units.items()}
    eligible_units = {key for key, observed in unit_dates.items() if observed is not None and observed <= cutoff}
    observation_dates = {}
    date_proxy = {}
    for variant_id, variant in variants.items():
        key = variant["document_id"], variant["release_unit_id"]
        doc_id, unit_id = key
        if unit_id not in units or variant_id not in units[unit_id]["variant_ids"]:
            raise ValueError(f"invalid normalized variant foreign key: {variant_id}")
        if doc_id is None:
            continue
        if doc_id not in documents:
            raise ValueError(f"invalid normalized document foreign key: {variant_id}")
        bindings[key].add(variant_id)
        if key in observation_dates:
            continue
        reported = _interval(documents[doc_id].get("published_date"))
        release = unit_dates[unit_id]
        observed = max((d for d in (reported, release) if d), default=None)
        if observed and observed <= cutoff:
            observation_dates[key] = observed
            date_proxy[key] = reported is None

    for ev in evidence.values():
        if not _validate_evidence(ev, documents, ledger):
            raise ValueError(f"unverified Phase 2 evidence: {ev['evidence_id']}")

    scopes = defaultdict(lambda: defaultdict(set))
    references = defaultdict(set)
    cohort = defaultdict(set)
    intended_edges = defaultdict(
        lambda: {"fact_ids": set(), "evidence_ids": set(), "variant_ids": set(), "release_scope_bindings": set()}
    )
    stances = defaultdict(set)

    for (doc_id, unit_id) in sorted(observation_dates):
        if ledger.get(doc_id, {}).get("extraction") == "complete":
            placement = observation_dates[doc_id, unit_id].isoformat()[:7]
            cohort[placement].add(unit_id)

    direct = defaultdict(set)
    for fact_id, fact in sorted(facts.items()):
        key = fact["doc_id"], fact["release_unit_id"]
        refs = _scope(fact, bindings, evidence, explicit=True)
        cid, stance = fact["concept_id"], fact["stance"]
        if fact.get("record_type") != "adoption_fact" or cid not in taxonomy or stance not in STANCE:
            raise ValueError(f"invalid Phase 2 adoption fact: {fact_id}")
        if key not in observation_dates:
            continue
        for ref in refs:
            direct[key, ref].add(cid)
        doc_id, unit_id = key
        stances[unit_id, cid].add(stance)
        if relation := STANCE_TO_RELATION.get(stance):
            edge = intended_edges[unit_id, cid, relation]
            edge["fact_ids"].add(fact_id)
            edge["evidence_ids"].update(refs)
            edge["variant_ids"].add(fact.get("variant_id"))
            if fact.get("variant_id") is None:
                edge["release_scope_bindings"].add(key)
        references[key].update(refs)

    evaluated = defaultdict(lambda: {"evidence_ids": set(), "experiment_ids": set(), "variant_ids": set()})
    for exp in experiments.values():
        if exp.get("record_type") != "experiment":
            raise ValueError("invalid Phase 2 experiment record")
        key = exp["doc_id"], exp["release_unit_id"]
        refs = _scope(exp, bindings, evidence)
        if key not in observation_dates:
            continue
        references[key].update(refs)
        # A gated score with a named quoted benchmark records evaluation,
        # not an inferred capability or a claim that the benchmark is public.
        benchmark = exp.get("conditions", {}).get("benchmark")
        if exp.get("metric") in {"score", "accuracy", "pass_at_1"} and isinstance(benchmark, str) and benchmark.strip():
            label = normalize_label(benchmark)
            term = re.compile(r"(?<!\w)" + re.escape(label) + r"(?!\w)")
            if all(evidence[ref].get("source_type") == "explicit_disclosure" and term.search(
                normalize_label(evidence[ref]["verbatim_quote"])
            ) for ref in refs):
                edge = evaluated[key[1], label]
                edge["experiment_ids"].add(exp["experiment_id"])
                edge["evidence_ids"].update(refs)
                edge["variant_ids"].add(exp.get("variant_id"))

    patterns = _patterns(taxonomy)
    represented = defaultdict(lambda: {"release_unit_ids": set(), "evidence_ids": set()})
    section_count = Counter()
    cited_ids = set()
    for (doc_id, unit_id), refs in sorted(references.items()):
        for ref in sorted(refs):
            ev = evidence[ref]
            text = normalize_label(ev["verbatim_quote"])
            mentions = {cid for cid, pattern in patterns.items() if pattern.search(text)}
            mentions.update(direct[(doc_id, unit_id), ref])
            section = _section_key(ev)
            section_count[doc_id, section] += 1
            cited_ids.add(ref)
            for cid in mentions:
                scopes["document", doc_id, unit_id, ()][cid].add(ref)
                scopes["section", doc_id, unit_id, section][cid].add(ref)
                represented[cid]["release_unit_ids"].add(unit_id)
                represented[cid]["evidence_ids"].add(ref)

    coverage = {
        "eligible_release_units": len(eligible_units),
        "release_units_with_complete_extraction": len(set().union(*cohort.values())),
        "release_units_with_graph_quote": len({key[1] for key in references}),
        "complete_documents": len({doc_id for doc_id, _ in observation_dates
                                   if ledger.get(doc_id, {}).get("extraction") == "complete"}),
        "documents_with_graph_quote": len({key[0] for key in references}),
        "publication_proxy_document_release_bindings": sum(date_proxy[key] for key in references),
        "sections_with_graph_quote": len(section_count),
        "verified_evidence_in_manifest": len(evidence),
        "verified_evidence_used_in_layer1": len(cited_ids),
        "pilot_only": True,
    }
    migrated = {doc_id for doc_id, _ in observation_dates
                if ledger.get(doc_id, {}).get("vocabulary_rescan_required") is True}
    if migrated:
        coverage["migrated_documents_pending_rescan"] = len(migrated)
        coverage["complete_current_vocabulary_documents"] = coverage["complete_documents"] - len(migrated)
    windows = _months(cutoff)
    sampled_by_month = {month: len(cohort.get(month, set())) for month in windows}
    scope_coverage = {"document": coverage["documents_with_graph_quote"], "section": len(section_count)}
    pairs = _make_pair_edges(scopes, observation_dates, units, windows, scope_coverage)
    placement = _layout({key: taxonomy[key] for key in represented}, pairs)
    nodes = [
        {
            "concept_id": key,
            **{prop: taxonomy[key][prop] for prop in ("canonical_name", "domains", "node_type", "problem_group")},
            **placement[key],
            "release_unit_count": len(rep["release_unit_ids"]),
            "org_count": len({units[unit_id]["publisher"] for unit_id in rep["release_unit_ids"]}),
            "evidence_ids": sorted(rep["evidence_ids"]),
        }
        for key, rep in sorted(represented.items())
    ]
    fact_edges = []
    conflicts = []
    relation_counts = dict.fromkeys(RELATIONS, 0)
    def report_stage(refs):
        text = " ".join(evidence[ref]["verbatim_quote"] for ref in refs)
        training = bool(re.search(r"\b(?:pre.training|post.training|training|healing|fine.tuning)\b", text, re.I))
        inference = bool(re.search(r"\b(?:inference|speculative decoding|serving|decode throughput)\b", text, re.I))
        return "training" if training and not inference else "inference" if inference and not training else None

    for (unit_id, cid, relation), edge in sorted(intended_edges.items()):
        if STANCE_TO_RELATION.keys() <= stances[unit_id, cid]:
            conflicts.append((unit_id, cid))
            continue
        refs = sorted(edge["evidence_ids"])
        rel_stance = next(s for s, r in STANCE_TO_RELATION.items() if r == relation)
        # Unit-scoped evidence in a document binding only flagship variants
        # is a flagship observation. Never promote explicit size/weight
        # variants solely because their release has a flagship elsewhere.
        scoped_variants = {v for v in edge["variant_ids"] if v is not None}
        relevant_bindings = {(evidence[ref]["doc_id"], unit_id) for ref in refs}
        if None in edge["variant_ids"]:
            scoped_variants.update(
                v for key in edge["release_scope_bindings"] for v in bindings[key]
                if all(variants[w]["variant_role"] == "flagship" for w in bindings[key])
            )
        observed = min(observation_dates[key] for key in relevant_bindings)
        fact_edges.append({
            "edge_id": _id("technical", unit_id, cid, relation),
            "source": unit_id, "target": cid, "concept_id": cid,
            "relation": relation, "stance": rel_stance, "release_unit_id": unit_id,
            "observed_usage_stage": report_stage(refs),
            "org": units[unit_id]["publisher"],
            "month": observed.isoformat()[:7],
            "observed_on": observed.isoformat(),
            "date_proxy": any(date_proxy[k] for k in relevant_bindings if observation_dates[k] == observed),
            "flagship": any(variants[v]["variant_role"] == "flagship" for v in scoped_variants),
            "open_weights": None,
            "evidence_ids": refs, "fact_ids": sorted(edge["fact_ids"]),
            "variant_ids": sorted(v for v in edge["variant_ids"] if v is not None),
            "release_scoped": None in edge["variant_ids"],
        })
        relation_counts[relation] += 1

    for (unit_id, benchmark), edge in sorted(evaluated.items()):
        refs = sorted(edge["evidence_ids"])
        target = _id("benchmark", benchmark)
        keys = {(evidence[ref]["doc_id"], unit_id) for ref in refs}
        observed = min(observation_dates[key] for key in keys)
        fact_edges.append({
            "edge_id": _id("technical", unit_id, target, "evaluated_on"),
            "source": unit_id, "target": target, "target_label": benchmark,
            "relation": "evaluated_on", "release_unit_id": unit_id,
            "org": units[unit_id]["publisher"], "observed_on": observed.isoformat(),
            "month": observed.isoformat()[:7],
            "date_proxy": any(date_proxy[key] for key in keys if observation_dates[key] == observed),
            "evidence_ids": refs, "experiment_ids": sorted(edge["experiment_ids"]),
            "variant_ids": sorted(v for v in edge["variant_ids"] if v is not None),
            "release_scoped": None in edge["variant_ids"], "public_benchmark": None,
        })
        relation_counts["evaluated_on"] += 1
    fact_edges.sort(key=lambda edge: (edge["relation"], edge["source"], edge["target"]))

    return {
        "layer1": {
            "as_of": as_of, "nodes": nodes, "edges": pairs, "scope_coverage": scope_coverage, "period": windows,
            "sampled_release_units_by_month": sampled_by_month, "temporal_basis": TEMPORAL_BASIS,
            "weight_basis": "Logical ReleaseUnit and catalog publisher label (not checkpoint, URL or quote).",
            "layout_seed": LAYOUT_SEED,
            "scope_basis": "Phase 2 accepted fact/experiment quotations, not full text or proof of adoption.",
        },
        "layer2": {
            "as_of": as_of, "edges": fact_edges, "relation_counts": relation_counts,
            "conflicting_unit_concepts_excluded": [list(key) for key in sorted(set(conflicts))],
            "temporal_basis": TEMPORAL_BASIS,
            "scope_basis": (
                "Sealed Phase 2 exact quotes and structured stances; variant-scoped evidence does not "
                "assert adoption by every variant. Absent typed disclosures and hypotheses are not edges."
            ),
        },
        "coverage": coverage,
        "input_sha256": dict(sorted(input_sha256.items())),
    }
