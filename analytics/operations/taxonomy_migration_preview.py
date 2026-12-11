"""Preview one reviewed Phase 2 vocabulary migration without publishing or using a model."""
import argparse
from collections import Counter
from pathlib import Path
import re
from tempfile import TemporaryDirectory

from analytics.extraction.llm_extractor import digest
from analytics.extraction.taxonomy import load_taxonomy, taxonomy_digest
from analytics.graph.build_graph import build_graph
from analytics.normalization.build_release_units import ROOT, outputs
from analytics.operations.deep_track import commit
from analytics.operations.incremental import _admit_rows, _inventory
from analytics.operations.state import ACTIVE, NORMALIZED, exact_date, install, read
from analytics.prediction.build_phase3 import assert_layer_boundaries, json_text
from analytics.prediction.inputs import BASE_PATH, DATASETS, canonical_line, file_hash, jsonl, prepared_inputs, read_cohort
from analytics.statistics.build_stats import build_stats

FROM = "b1b611759cbfb154655d328ffebac78e65c35644c6817e53bc18ad3b33fba924"
TO = "f1be9441096a4430bb67f463a1284e9a4dd5c2c6be4f5275a3a7df899fe6311f"
SEED = "data/taxonomy/seed_taxonomy.yaml"
# Reviewed targets for these exact vocabulary digests. Require a literal evidence anchor.
MAPPING = {
    "context_parallelism": ("context_sequence_parallelism", r"context\s+parallelism"),
    "direct_preference_optimization": ("direct_preference_optimization", r"direct\s+preference\s+optimization"),
    "expert_parallelism": ("expert_parallelism", r"expert\s+parallelism"),
    "group_relative_policy_optimization": ("grpo_group_relative_rl", r"GRPO"),
    "multi_token_prediction": ("multi_token_prediction", r"MTP|multi[- ]token\s+prediction"),
    "semantic_deduplication": ("semantic_dedup", r"semantic\s+deduplication"),
    "supervised_fine_tuning": ("supervised_fine_tuning", r"SFT|supervised\s+fine[- ]tuning"),
}
# Sparse MoE is not sufficient evidence for the narrower fine_grained_moe label.


def target_for(old_id, quotes):
    target = MAPPING.get(old_id)
    if target is None or not any(re.search(rf"\b(?:{target[1]})\b", q, re.I) for q in quotes):
        return None
    return target[0]


def preview(root, output, as_of):
    root = root.resolve()
    output = output.resolve()
    cache = (root / ".cache").resolve()
    if not cache.is_relative_to(root) or not output.is_relative_to(cache) or output == cache or output.exists():
        raise ValueError("Use a new directory inside the checkout's .cache")
    if (root / ACTIVE).exists():
        raise ValueError("This preview only supports the frozen Phase 2 pilot, not an active Deep snapshot")
    exact_date(as_of)
    seed = load_taxonomy(root / SEED)
    if taxonomy_digest(seed) != TO:
        raise ValueError("Target vocabulary digest not approved by this migration")
    cache.mkdir(exist_ok=True)
    targets = {row["concept_id"] for row in seed["concepts"]}
    with TemporaryDirectory(prefix="migration-", dir=cache) as name, prepared_inputs(root, as_of=as_of) as (old, receipts):
        staged = Path(name)
        before = read(old / BASE_PATH)
        historical_hash = file_hash(old / BASE_PATH)
        if before["taxonomy_sha256"] != FROM:
            raise ValueError("Source vocabulary digest not approved by this migration")
        incoming = read_cohort(old, before)
        old_refs = {row["evidence_id"]: row for row in incoming["evidence"]}
        old_inventory = _inventory(old, require_catalog=False)[1]
        fresh, _ = outputs(root)
        for node in NORMALIZED:
            rel = Path("data/normalized") / node
            install(staged, rel, fresh[rel].encode())
        for rel in [SEED, "data/catalog.json"]:
            install(staged, rel, (root / rel).read_bytes())
        current, inventory, _ = _inventory(staged)
        retained = {did for did in old_inventory.keys() & inventory.keys()
                    if old_inventory[did][2] == inventory[did][2]}
        rows = {bucket: [] for bucket in DATASETS}
        trace = []

        def annotated_refs(row):
            refs = [old_refs.get(ref) for ref in row["evidence_ids"]]
            return refs if refs and all(ref and ref["doc_id"] == row["doc_id"]
                                       and ref["verified_in_source"] is True for ref in refs) else []

        def quarantine(bucket, row, reason):
            rows["rejected"].append({"doc_id": row["doc_id"], "collection": bucket, "code": reason,
                                     "item_id": row["fact_id" if bucket == "facts" else "experiment_id"]})

        mapped = {}
        for row in incoming["facts"]:
            did, old_id = row["doc_id"], row["concept_id"]
            new_id = target_for(old_id, [e["verbatim_quote"] for e in annotated_refs(row)
                                         if e["source_type"] == "explicit_disclosure"])
            if did not in retained:
                quarantine("facts", row, "source_or_subject_scope_changed")
            elif new_id not in targets:
                quarantine("facts", row, "no_safe_vocabulary_mapping")
            else:
                key = tuple(row.get(k) if k != "concept_id" else new_id for k in
                            ("release_unit_id", "variant_id", "concept_id", "stance", "doc_id"))
                new_fact = "fact:" + digest(key)[:24]
                rows["facts"].append({**row, "concept_id": new_id, "fact_id": new_fact})
                mapped[row["fact_id"]] = (new_fact, new_id)
        for row in incoming["experiments"]:
            if row["doc_id"] in retained and annotated_refs(row):
                rows["experiments"].append(row)
            else:
                quarantine("experiments", row, "source_scope_or_evidence_not_preserved")
        # Historical candidates and rejections stay in their original vocabulary, not in this preview.
        rows["evidence"] = list(old_refs.values())
        _admit_rows(rows, retained, seed["concepts"])
        final = {f["fact_id"] for f in rows["facts"]}
        for row in incoming["facts"]:
            old_key = row["fact_id"]
            item = {"old_fact_id": old_key, "old_concept_id": row["concept_id"]}
            if old_key in mapped:
                new_key, new_id = mapped[old_key]
                item.update(new_fact_id=new_key, new_concept_id=new_id,
                            status="retained" if new_key in final else "rejected_by_gate")
            else:
                item.update(status="quarantined", reason=next(
                    q["code"] for q in rows["rejected"] if q.get("item_id") == old_key))
            trace.append(item)
        hashes = {}
        admitted_docs = {r["doc_id"] for r in rows["evidence"]}
        for bucket, relative in DATASETS.items():
            raw = "".join(canonical_line(row) for row in rows[bucket]).encode()
            install(staged, relative, raw)
            hashes[relative] = file_hash(staged / relative)
        manifest = {
            "preview_only": True, "taxonomy_sha256": TO, "catalog_sha256": current["catalog_sha256"],
            "as_of": as_of, "documents": [{**row, "vocabulary_rescan_required": True}
                                       for row in before["documents"] if row["doc_id"] in admitted_docs],
            "counts": {label: len(bucket) for label, bucket in rows.items()}, "output_sha256": hashes,
        }
        install(staged, BASE_PATH, json_text(manifest).encode())
        read_cohort(staged, manifest)
        graph = build_graph(staged, as_of)
        units = {r["release_unit_id"] for r in jsonl(staged / "data/normalized/release_units.jsonl")}
        assert_layer_boundaries(graph, rows["evidence"], units)
        stats = build_stats(staged, layer2=graph["layer2"], as_of=as_of)
        receipt = {
            "preview_only": True, "api_calls": 0, "base_commit": commit(root), "as_of": as_of,
            "source_taxonomy_sha256": FROM, "target_taxonomy_sha256": TO, "source_receipts": receipts,
            "old_combined_manifest_sha256": historical_hash, "live_catalog_sha256": current["catalog_sha256"],
            "before": before["counts"], "after": manifest["counts"],
            "status": dict(Counter(r["status"] for r in trace)), "decisions": trace,
            "legacy_documents_retained_for_preview": sorted(admitted_docs),
            "historical_completions_not_certified_under_new_taxonomy": sorted(
                row["doc_id"] for row in before["documents"] if row["extraction"] == "complete"),
            "graph_coverage": graph["coverage"], "graph_layer2_edges": len(graph["layer2"]["edges"]),
        }
        for rel, payload in {"receipt.json": receipt, "graph.json": graph, "statistics.json": stats}.items():
            install(staged, rel, json_text(payload).encode())
        if output.exists():
            raise ValueError("Preview destination appeared during validation")
        staged.rename(output)
        return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = preview(ROOT, args.output, args.as_of)
    print(json_text({k: report[k] for k in ("before", "after", "status", "graph_layer2_edges", "api_calls")}), end="")


if __name__ == "__main__":
    main()
