"""Offline-first Phase 3 build: distinct factual layers, hypotheses, and immutable snapshots."""

import argparse
from collections import Counter
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from analytics.extraction.taxonomy import load_taxonomy
from analytics.graph.build_graph import build_graph
from analytics.graph.typed_relations import attach_exact_relations
from analytics.prediction.gap_detectors import detect_gaps
from analytics.prediction.hypothesis_generator import generate_hypotheses, model_client
from analytics.prediction.inputs import jsonl, prepared_inputs
from analytics.statistics.build_stats import build_stats


ROOT = Path(__file__).resolve().parents[2]
RELATIONS = {"adopts", "rejects_in_ablation", "trained_on", "derived_from", "evaluated_on", "implements", "addresses"}
GRAPH = Path("data/graph")
HYPOTHESES = Path("data/hypotheses/latest.json")
REPORT = Path("reports/phase3_discovery_report.md")


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"


def assert_layer_boundaries(graph, evidence, release_ids):
    """Separate loaders and reject any non-factual row before writing Layer 2."""
    eligible = {r["evidence_id"] for r in evidence if r.get("verified_in_source") is True}
    for row in graph["layer1"]["edges"]:
        refs = set(row.get("evidence_ids", []))
        units = set(row.get("release_unit_ids", []))
        if not refs or not refs <= eligible or not units or not units <= release_ids:
            raise ValueError("Co-occurrence without verified supporting excerpts/releases")
        if row["release_unit_count"] != len(units):
            raise ValueError("Co-occurrence inflated beyond distinct release units")
    seen = set()
    for row in graph["layer2"]["edges"]:
        rid, refs, relation = row.get("release_unit_id"), set(row.get("evidence_ids", [])), row.get("relation")
        if (relation not in RELATIONS or not rid or rid not in release_ids or not refs or not refs <= eligible
                or "hypothesis_id" in row or "prediction" in row or "novelty_status" in row
                or row.get("record_type") == "hypothesis"):
            raise ValueError("Prediction or ungrounded edge in Layer 2")
        if relation == "adopts" and row.get("stance") != "adopted_production":
            raise ValueError("Non-production stance cannot be emitted as adoption")
        if relation == "rejects_in_ablation" and row.get("stance") != "ablated_rejected":
            raise ValueError("Ablation rejection lacks an explicit stance")
        if row["edge_id"] in seen:
            raise ValueError("Duplicated Layer 2 edge ID")
        seen.add(row["edge_id"])


def report(graph, gaps, hypotheses, stats, as_of, receipts):
    n = graph["coverage"]["eligible_release_units"]
    observed = graph["coverage"]["release_units_with_complete_extraction"]
    rels = Counter(e["relation"] for e in graph["layer2"]["edges"])
    gap_types = Counter(x["detector"] for x in gaps["gaps"])
    lines = [
        "# V2.0 Phase 3: evidence graph and research discovery",
        "",
        f"Snapshot cutoff: **{as_of}** UTC. The pilot and supplement were observed on this date; "
        "this is a prospective baseline, not a historical replay of what was publicly known.",
        "",
        "## Scope and coverage",
        "",
        f"- Frozen catalog denominator: **{n} ReleaseUnits**. Complete extraction evidence spans **{observed}** units; "
        f"{n-observed} are outside completed extraction coverage, not known negatives.",
        f"- Input cohorts: {len(receipts)}; the resumed report bundle is digest-pinned and was joined only "
        "after matching its source fingerprints, catalog, taxonomy, and pending document IDs.",
        f"- Layer 1: {len(graph['layer1']['nodes'])} active concepts and {len(graph['layer1']['edges'])} "
        "evidence-bearing document/section co-occurrences. Form co-occurrences inside sources before release-unit deduplication.",
        f"- Layer 2: {len(graph['layer2']['edges'])} evidence-backed edges; "
        + (", ".join(f"{k}={v}" for k,v in sorted(rels.items())) or "no admitted relation") + ". "
        "No inferred framework support, untyped relationship, or prediction was materialized.",
        "- Where publication dates are unavailable, month labels are catalog proxies for descriptive plots, "
        "not actual source/edge first-observation dates or causal evidence.",
        "- Statistics keep missing or unsampled values distinct from observed negatives and preserve parameter scope. "
        "See the statistics JSON for denominators and coverage.",
        "",
        "## Four research gap detectors",
        "",
    ]
    for mode in ("infra_lag","design_space_divergence","eval_lag","evidence_gap"):
        lines.append(f"### {mode} ({gap_types[mode]} admitted leads)")
        lines.append("")
        top = [r for r in gaps["gaps"] if r["detector"] == mode][:3]
        if not top:
            lines.append("No eligible lead under current evidence and comparison coverage. This is not evidence of no gap.")
        for row in top:
            lines.append(f"- `{row['gap_id']}` · {row['status']}: {row['reason']}")
        lines.append("")
    lines.extend([
        "The Common Neighbors, Jaccard, Adamic–Adar, and Temporal Growth values in the detector JSON "
        "are descriptive reference scores only; no historical link-prediction accuracy is claimed.",
        "",
        "## Unreviewed research questions",
        "",
        f"- {hypotheses['candidate_count']} candidate questions, {hypotheses['llm_generated_count']} generated by the configured strong model, "
        f"{hypotheses['literature_screened_count']} with a classified public search, target 10.",
        f"- Readiness: **{hypotheses['status']}**. Template drafts are not LLM results or academic novelty. "
        "Unverified/zero-hit literature searches never certify an open gap.",
        "",
    ])
    for x in hypotheses["hypotheses"]:
        q, falsification = x["research_question"], x["mve"]["falsification_criterion"]
        papers = x["literature"].get("papers", [])[:3]
        sources = x["literature"].get("source_states", {})
        source_labels = [f"{name}:{state.get('status') if isinstance(state,dict) else state}" for name,state in sorted(sources.items())]
        lines.extend([
            f"- **{q}** ({x['generator']}; {x['novelty_status']})",
            f"  - Evidence: {', '.join(x['evidence_ids'])}; reject if: {falsification}",
            f"  - Public search: {', '.join(source_labels) or 'not available'}. "
            + ("Related papers: " + ", ".join(p["url"] for p in papers) if papers else "No comparable receipt included."),
        ])
    lines.extend(["", "## Reproducibility", "",
                  "Use `python -m analytics.prediction.build_phase3 --as-of YYYY-MM-DD`. "
                  "Add `--literature` to look up missing public search receipts. "
                  "Only `--model` explicitly requests paid work; it requires a configured strong model and key. "
                  "The current snapshot is outside the public site and is not routed into the live Observatory.",
                  ""])
    return "\n".join(lines)


def build(root=ROOT, *, as_of, network=False, client=None, include_resume=True):
    day = date.fromisoformat(as_of)
    if day.isoformat() != as_of:
        raise ValueError("as_of must be an exact YYYY-MM-DD")
    with prepared_inputs(root, as_of=as_of, include_resume=include_resume) as (staged, receipts):
        graph = build_graph(staged, as_of)
        evidence = jsonl(staged / "data/extracted/evidence.jsonl")
        release_rows = jsonl(staged / "data/normalized/release_units.jsonl")
        units = {d["release_unit_id"] for d in release_rows}
        concepts = load_taxonomy(staged / "data/taxonomy/seed_taxonomy.yaml")["concepts"]
        registry = Path("data/phase3_inputs/typed_relations.jsonl")
        if (root / registry).exists():
            attach_exact_relations(graph, jsonl(root / registry), evidence=evidence, units=release_rows,
                                   variants=jsonl(staged / "data/normalized/model_variants.jsonl"), concepts=concepts,
                                   as_of=as_of, first_observed_date=receipts[0]["observed_at"][:10])
            graph["input_sha256"][str(registry)] = sha256((root / registry).read_bytes()).hexdigest()
        assert_layer_boundaries(graph, evidence, units)
        gaps = detect_gaps(graph["layer1"], graph["layer2"], as_of=as_of)
        stats = build_stats(staged, layer2=graph["layer2"], as_of=as_of)
    hyp = generate_hypotheses(root, gaps, concepts, evidence, units, as_of=as_of, network=network, client=client)
    values = {
        GRAPH / "cooccurrence.json": graph["layer1"],
        GRAPH / "technical_kg.json": graph["layer2"],
        GRAPH / "gap_diagnostics.json": gaps,
        GRAPH / "statistics.json": stats,
        HYPOTHESES: hyp,
    }
    output_hashes = {str(path):sha256(json_text(value).encode()).hexdigest() for path,value in values.items()}
    snapshot = Path("data/snapshots") / as_of
    cutoff = (day + timedelta(days=1)).isoformat() + "T00:00:00Z"
    receipt = {
        "schema_version": 1, "snapshot_date": as_of, "cutoff_exclusive_utc": cutoff,
        "availability_basis": "prospective_first_observation; descriptive release month is not an observation date",
        "input_receipts": receipts, "input_sha256": graph["input_sha256"], "coverage": graph["coverage"],
        "output_sha256": output_hashes,
    }
    bundle = {"schema_version": 1, "snapshot_date": as_of,
              "artifacts": {str(path):value for path,value in values.items()}}
    output = {path:json_text(value) for path,value in values.items()}
    output[snapshot / "manifest.json"] = json_text(receipt)
    output[snapshot / "bundle.json"] = json_text(bundle)
    output[REPORT] = report(graph, gaps, hyp, stats, as_of, receipts)
    return output, receipt, hyp


def publish(root, outputs, *, check=False):
    for path, data in outputs.items():
        target = root / path
        if path.parts[:2] == ("data","snapshots") and target.exists() and target.read_text() != data:
            raise ValueError(f"Immutable snapshot content differs: {path}")
    if check:
        stale = [str(path) for path,value in outputs.items()
                 if not (root / path).is_file() or (root / path).read_text() != value]
        if stale:
            raise ValueError("Phase 3 outputs differ: " + ", ".join(stale))
        return
    for path,value in outputs.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as f:
            temp = Path(f.name)
            try:
                f.write(value)
                f.flush()
                temp.replace(target)
            finally:
                temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--literature", action="store_true")
    parser.add_argument("--model", action="store_true")
    parser.add_argument("--max-cost-usd")
    parser.add_argument("--no-cost-cap", action="store_true")
    parser.add_argument("--base-only", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.model and not (args.max_cost_usd or args.no_cost_cap):
        parser.error("a live model run requires an explicit cost choice")
    if args.model and args.check:
        parser.error("--check must not call a live model")
    if args.max_cost_usd and args.no_cost_cap:
        parser.error("choose at most one live cost policy")
    outputs, receipt, hyp = build(
        as_of=args.as_of, network=args.literature, include_resume=not args.base_only,
        client=model_client(ROOT, args.max_cost_usd) if args.model else None,
    )
    publish(ROOT, outputs, check=args.check)
    print(json_text({"as_of": args.as_of, "coverage": receipt["coverage"],
                     "candidates": hyp["candidate_count"], "status": hyp["status"]}).strip())


if __name__ == "__main__":
    main()
