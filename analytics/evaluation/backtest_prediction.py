"""Evaluate only timestamped, immutable prospective co-occurrence snapshots."""

from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from itertools import combinations, groupby
import json
import math
from pathlib import Path
import re

from analytics.extraction.taxonomy import load_taxonomy
from analytics.prediction.inputs import jsonl

ROOT = Path(__file__).resolve().parents[2]
GRAPH = "data/graph/cooccurrence.json"
EVIDENCE = "data/extracted/evidence.jsonl"
EXTRACTION = "data/extracted/manifest.json"
TAXONOMY = "data/taxonomy/seed_taxonomy.yaml"
PROOF = "backtest_input.json"
BASELINES = ("popularity", "common_neighbors", "jaccard", "adamic_adar", "temporal_growth")
KS = (10, 20, 50)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"


def digest(data):
    return sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def timestamp(value):
    if not isinstance(value, str) or not value.endswith("Z") or "T" not in value:
        raise ValueError("Expected an explicit UTC timestamp ending in Z")
    return datetime.fromisoformat(value[:-1] + "+00:00")


def checksum(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def load_bundle(directory):
    raw_manifest = (directory / "manifest.json").read_bytes()
    manifest = json.loads(raw_manifest)
    bundle = json.loads((directory / "bundle.json").read_bytes())
    day = date.fromisoformat(manifest["snapshot_date"])
    if (manifest["schema_version"] != 1 or bundle["schema_version"] != 1
            or directory.name != day.isoformat() or bundle["snapshot_date"] != day.isoformat()
            or manifest["cutoff_exclusive_utc"] != (day + timedelta(days=1)).isoformat() + "T00:00:00Z"):
        raise ValueError("Snapshot identity mismatch")
    if not manifest["availability_basis"].startswith("prospective_first_observation"):
        raise ValueError("Snapshot is not prospective")
    artifacts = bundle["artifacts"]
    if set(artifacts) != set(manifest["output_sha256"]) or GRAPH not in artifacts:
        raise ValueError("Incomplete snapshot bundle")
    for name, value in artifacts.items():
        if digest(canonical(value)) != manifest["output_sha256"][name]:
            raise ValueError(f"Snapshot digest mismatch for {name}")
    graph = artifacts[GRAPH]
    if graph.get("as_of") != day.isoformat():
        raise ValueError("Graph date and snapshot date differ")
    return manifest, digest(raw_manifest), graph


def validate_inputs(manifest, graph, index):
    observed = timestamp(index["captured_at"])
    cutoff = timestamp(manifest["cutoff_exclusive_utc"])
    if not cutoff - timedelta(days=1) <= observed < cutoff:
        raise ValueError("Capture not contemporaneous: retrospective evidence is ineligible")
    if any(timestamp(r["observed_at"]) > observed for r in manifest["input_receipts"]):
        raise ValueError("Input receipt postdates snapshot capture")
    if index["input_sha256"] != {name: manifest["input_sha256"][name]
                                for name in (EXTRACTION, EVIDENCE, TAXONOMY)}:
        raise ValueError("Backtest input digests do not match frozen snapshot")
    taxonomy = index["taxonomy_ids"]
    if not taxonomy or sorted(set(taxonomy)) != taxonomy:
        raise ValueError("Invalid frozen taxonomy IDs")
    nodes = [x["concept_id"] for x in graph["nodes"]]
    if len(set(nodes)) != len(nodes) or not set(nodes) <= set(taxonomy):
        raise ValueError("Graph references concepts outside the frozen taxonomy")
    documents = index["documents"]
    for row in documents.values():
        if not checksum(row["source_sha256"]) or timestamp(row["observed_at"]) > observed:
            raise ValueError("Invalid or future source version in frozen input")
    for receipt in index["evidence"].values():
        doc = documents.get(receipt["doc_id"])
        if not doc or receipt["source_sha256"] != doc["source_sha256"]:
            raise ValueError("Evidence lacks a frozen matching source version")
    pairs = {}
    for edge in graph["edges"]:
        if edge["scope"] != "document":
            continue
        pair = tuple(sorted((edge["source"], edge["target"])))
        refs = edge["evidence_ids"]
        if (pair[0] == pair[1] or not set(pair) <= set(nodes) or pair in pairs
                or not refs or not set(refs) <= index["evidence"].keys()
                or not math.isfinite(edge["momentum_score"])
                or type(edge["release_unit_count"]) is not int or edge["release_unit_count"] < 1):
            raise ValueError("Invalid or duplicate document co-occurrence edge")
        pairs[pair] = edge
    return observed, pairs


def capture(snapshot_dir, source_root, *, captured_at=None):
    """Record compact source/version evidence for a new, contemporaneous snapshot.

    Call with the exact Phase 3 staged input root, not today's mutable output rows.
    Capture time defaults to current UTC. The full dated snapshot plus this receipt
    should be committed together to anchor them in Git.
    """
    manifest, manifest_hash, graph = load_bundle(snapshot_dir)
    captured_at = captured_at or datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    input_hashes = {name: digest((source_root / name).read_bytes()) for name in (EXTRACTION, EVIDENCE, TAXONOMY)}
    if any(value != manifest["input_sha256"].get(name) for name, value in input_hashes.items()):
        raise ValueError("Capture source root differs from sealed Phase 3 inputs")
    extracted = json.loads((source_root / EXTRACTION).read_bytes())
    taxonomy = load_taxonomy(source_root / TAXONOMY)
    if extracted["output_sha256"][EVIDENCE] != input_hashes[EVIDENCE] or (
        extracted["taxonomy_sha256"] != digest(canonical(taxonomy).rstrip("\n"))
    ):
        raise ValueError("Extraction input provenance mismatch")
    docs = {}
    by_corpus = max((r["observed_at"] for r in manifest["input_receipts"]), default=captured_at, key=timestamp)
    for row in extracted["documents"]:
        if row.get("extraction") != "complete":
            continue
        key = row["doc_id"]
        if key in docs:
            raise ValueError("Duplicate extraction document in source manifest")
        docs[key] = {"source_sha256": row["source_sha256"], "observed_at": row.get("observed_at") or by_corpus}
    evidence = {}
    for row in jsonl(source_root / EVIDENCE):
        if row.get("verified_in_source") is not True:
            continue
        key = row["evidence_id"]
        if key in evidence:
            raise ValueError("Duplicate evidence in source manifest")
        evidence[key] = {name: row[name] for name in ("doc_id", "source_sha256")}
    index = {
        "schema_version": 1, "captured_at": captured_at,
        "input_sha256": input_hashes, "snapshot_manifest_sha256": manifest_hash,
        "taxonomy_ids": sorted(x["concept_id"] for x in taxonomy["concepts"]),
        "documents": docs, "evidence": evidence,
    }
    validate_inputs(manifest, graph, index)
    payload = canonical({"source_index": index, "source_index_sha256": digest(canonical(index))})
    filename = snapshot_dir / PROOF
    if filename.exists():
        if filename.read_text(encoding="utf-8") != payload:
            raise ValueError("Immutable backtest input already exists")
    else:
        with filename.open("x", encoding="utf-8") as out:
            out.write(payload)
    return filename


def load_snapshot(directory):
    m, manifest_hash, graph = load_bundle(directory)
    obj = json.loads((directory / PROOF).read_bytes())
    index = obj["source_index"]
    if (index["schema_version"] != 1 or index["snapshot_manifest_sha256"] != manifest_hash
            or digest(canonical(index)) != obj["source_index_sha256"]):
        raise ValueError("Backtest receipt integrity check failed")
    dt, edges = validate_inputs(m, graph, index)
    return {
        "time": dt, "taxonomy": index["input_sha256"][TAXONOMY],
        "taxonomy_ids": index["taxonomy_ids"], "edges": edges,
        "documents": index["documents"], "evidence": index["evidence"],
        "nodes": {n["concept_id"] for n in graph["nodes"]},
    }


def features(base):
    neighbors = {n: set() for n in base["nodes"]}
    heat = defaultdict(int)
    for (a, b), edge in base["edges"].items():
        neighbors[a].add(b)
        neighbors[b].add(a)
        heat[a] += edge["release_unit_count"]
        heat[b] += edge["release_unit_count"]
    candidates = {}
    for a, b in combinations(sorted(neighbors), 2):
        if (a, b) in base["edges"]:
            continue
        shared = neighbors[a] & neighbors[b]
        union = neighbors[a] | neighbors[b]
        paths = [min(base["edges"][tuple(sorted((a, c)))]["momentum_score"],
                     base["edges"][tuple(sorted((b, c)))]["momentum_score"]) for c in sorted(shared)]
        candidates[a, b] = (
            heat[a] + heat[b], len(shared), len(shared) / len(union) if union else 0,
            sum(1 / math.log(len(neighbors[c])) for c in sorted(shared)),
            sum(paths) / len(paths) if paths else 0,
        )
    return candidates


def measure(rows):
    """Top-k by stable pair ID; PR-AUC is stepped AP with score ties grouped."""
    ordered = sorted(rows, key=lambda x: (-x[0], x[1]))
    positives = sum(positive for _, _, positive in rows)
    top = {}
    for k in KS:
        sl = ordered[:k]
        tp = sum(row[2] for row in sl)
        top[k] = {"n": len(sl), "tp": tp, "precision": tp / len(sl) if sl else None,
                  "recall": tp / positives if positives else None}
    ap = 0.0
    count = found = 0
    for _, group in groupby(ordered, key=lambda x: x[0]):
        chunk = list(group)
        new = sum(row[2] for row in chunk)
        count += len(chunk)
        found += new
        if positives:
            ap += (new / positives) * (found / count)
    return {"top": top, "pr_auc": ap if positives else None}


def evaluate(base, end, *, intermediate=()):
    """Score pre-frozen candidate pairs whose outcome is observable."""
    checkpoints = [*intermediate, end]
    times = [base["time"], *(s["time"] for s in checkpoints)]
    if any(a >= b for a, b in zip(times, times[1:])):
        raise ValueError("Backtest capture times must increase strictly")
    if any(base["taxonomy"] != s["taxonomy"] or base["taxonomy_ids"] != s["taxonomy_ids"] for s in checkpoints):
        raise ValueError("Frozen taxonomy changed within the outcome window")
    pairs = features(base)
    prior_sources = {d["source_sha256"] for d in base["documents"].values()}
    outcomes = {}
    for checkpoint in checkpoints:
        # Follow-up is cumulative for negative labels; otherwise lost evidence can
        # look like a verified no-event. Revisions with unchanged bytes are not new.
        visible = {d["source_sha256"] for d in checkpoint["documents"].values()}
        if not prior_sources <= visible:
            raise ValueError("Follow-up lost frozen source coverage; negatives are not defensible")
        for pair, edge in checkpoint["edges"].items():
            if pair not in pairs or outcomes.get(pair) is True:
                continue
            refs = [checkpoint["evidence"][i] for i in edge["evidence_ids"]]
            candidate_sources = [checkpoint["documents"][r["doc_id"]] for r in refs]
            admitted = all(r["source_sha256"] not in prior_sources and timestamp(r["observed_at"]) > base["time"]
                           for r in candidate_sources)
            outcomes[pair] = True if admitted else None
    eligible = {p: v for p, v in pairs.items() if p not in outcomes or outcomes[p] is not None}
    positives = sum(outcomes.get(p) is True for p in eligible)
    metrics = {name: measure([(scores[i], pair, outcomes.get(pair) is True) for pair, scores in eligible.items()])
               for i, name in enumerate(BASELINES)}
    status = "measured" if positives else "insufficient_positive_events"
    return {"status": status, "candidates_frozen": len(pairs), "candidates_scored": len(eligible),
            "excluded_ambiguous_positives": len(pairs) - len(eligible), "positive_events": positives, "metrics": metrics}


def report(root, *, cutoff=None, through=None):
    dirs = sorted(d for d in (root / "data/snapshots").glob("????-??-??") if d.is_dir())
    qualified = {}
    excluded = {}
    for d in dirs:
        if not (d / PROOF).is_file():
            excluded[d.name] = "no frozen backtest source-version receipt"
            continue
        qualified[d.name] = load_snapshot(d)
    if cutoff is None and qualified:
        cutoff = next(iter(qualified))
    if through is None and qualified:
        through = next(reversed(qualified))
    if (cutoff and through and cutoff > through):
        raise ValueError("Window end precedes cutoff")
    lines = [
        "# Phase 5 prospective graph backtest",
        "",
        "Outcome: first **observed** document-level co-occurrence among pre-cutoff active concept pairs,",
        "not first publication or proof of adoption. Candidates are non-edges in the immutable cutoff graph.",
        "Source versions and vocabulary must be frozen; a changed vocabulary or lost source coverage blocks scoring.",
        "Only new source versions first observed after cutoff can support positives; mixed or ambiguous positives",
        "are excluded, not silently counted negative. No observation is not proof of scientific absence.",
        "",
        f"- Dated snapshots: {len(dirs)}",
        f"- Eligible, contemporaneous source-provenance captures: {len(qualified)}",
    ]
    lines += [f"- Excluded {d}: {reason}." for d, reason in excluded.items()]
    if cutoff not in qualified or through not in qualified or cutoff == through:
        lines += ["", "**Status: not evaluable.** Requires a qualified frozen cutoff and later outcome capture.",
                  "Precision@10/20/50, Recall@10/20/50 and PR-AUC are **N/A**, not zero."]
        return "\n".join(lines) + "\n", {"status": "not_evaluable"}
    results = evaluate(qualified[cutoff], qualified[through],
                       intermediate=[s for d, s in qualified.items() if cutoff < d < through])
    lines += [
        "", f"**Status: {results['status']}.** Window: {cutoff} → {through} (UTC capture times).",
        f"Frozen candidates: {results['candidates_frozen']}; scored: {results['candidates_scored']}; "
        f"observed positives: {results['positive_events']}; ambiguous positives excluded: "
        f"{results['excluded_ambiguous_positives']}.",
        "", "| Baseline | P@10 | R@10 | P@20 | R@20 | P@50 | R@50 | PR-AUC |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    fmt = lambda x: "N/A" if x is None or not results["positive_events"] else f"{x:.4f}"  # noqa: E731
    for name, m in results["metrics"].items():
        cells = [fmt(m["top"][k][key]) for k in KS for key in ("precision", "recall")]
        lines.append("| " + " | ".join([name, *cells, fmt(m["pr_auc"])]) + " |")
    lines += ["", "Precision denominator: min(K, scored candidates). Score ties have a stable ID order for top-K.",
              "PR-AUC uses non-interpolated average precision with ties grouped by threshold."]
    return "\n".join(lines) + "\n", results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, default=ROOT)
    p.add_argument("--cutoff", type=date.fromisoformat)
    p.add_argument("--through", type=date.fromisoformat)
    p.add_argument("--output", type=Path, default=Path("reports/backtest_baseline.md"))
    p.add_argument("--require-results", action="store_true")
    p.add_argument("--capture-snapshot", type=Path)
    p.add_argument("--source-root", type=Path)
    args = p.parse_args()
    try:
        if args.capture_snapshot:
            if args.source_root is None:
                p.error("--capture-snapshot requires the exact Phase 3 staged --source-root")
            print(capture(args.capture_snapshot, args.source_root))
            return
        text, summary = report(args.root, cutoff=args.cutoff.isoformat() if args.cutoff else None,
                               through=args.through.isoformat() if args.through else None)
        output = args.output if args.output.is_absolute() else args.root / args.output
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
        print(f"Backtest: {summary['status']}")
        if args.require_results and summary["status"] != "measured":
            p.exit(2, "No qualified backtest result\n")
    except (OSError, TypeError, ValueError, KeyError) as e:
        p.exit(2, f"Backtest refused: {e}\n")


if __name__ == "__main__":
    main()
