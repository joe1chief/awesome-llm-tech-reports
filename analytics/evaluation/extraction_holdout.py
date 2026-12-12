"""One read-only, paired extraction evaluation on two frozen archived reports."""
from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path

from analytics.evaluation.extraction_regression import normalize, score
from analytics.extraction.llm_extractor import Budget, Config, Extractor, atomic_json, digest
from analytics.extraction.parser import parse_document
from analytics.extraction.pipeline import empty_result, extract_document, merge, verify
from analytics.extraction.recall import _score_candidates, focused_extract
from analytics.extraction.taxonomy import load_taxonomy
from analytics.operations.incremental import _admit_rows, _inventory

REGRESSION_PATH = Path("data/eval/extraction_holdout_v1.json")
GOLD_PATH = Path("data/eval/extraction_holdout_v2.json")
MODEL = "gpt-6-luna"


def prepare(root, gold, taxonomy):
    """Match exact archive bytes and evaluated scope, then exercise negative controls."""
    _, inventory, _ = _inventory(root, require_catalog=False)
    if len(gold["cases"]) != 2 or len({c["doc_id"] for c in gold["cases"]}) != 2:
        raise ValueError("Expected exactly two distinct held-out sources")
    result, controls = [], []
    for case in gold["cases"]:
        doc, scope, fingerprint = inventory[case["doc_id"]]
        if len(scope) != 1 or fingerprint != case["scope_fingerprint"]:
            raise ValueError("Held-out binding mismatch")
        # Preserve the exact archived variant, even if an arXiv HTML cache is present.
        parsed = {**parse_document(root, {**doc, "arxiv_id": None, "url": None}, offline=True),
                  "source_url": doc["url"]}
        matched = (
            (parsed["source_kind"], parsed["source_sha256"], parsed["parser_version"], len(parsed["sections"]))
            == (case["source_kind"], case["source_sha256"], gold["parser_version"], case["sections"])
        )
        if not matched:
            raise ValueError("Held-out source mismatch")
        sections = {s["section_id"]: s for s in parsed["sections"]}
        for target in case["positives"] + case["negatives"]:
            section = sections[target["section_id"]]
            if (section["page"] != target["page"] or section["section_path"] != target["section_path"]
                    or normalize(target["excerpt"]) not in normalize(section["text"])):
                raise ValueError("Held-out label no longer anchors to its source")
        for target in case["negatives"]:
            bucket = target["bucket"]
            candidate = {**target["match"], "release_unit_id": case["release_unit_id"],
                         "section_id": target["section_id"], "verbatim_quote": target["excerpt"]}
            checked = verify(parsed, {bucket: [candidate]}, (bucket,), taxonomy["concepts"], scope)
            controls.append({"id": target["id"], "rejected": not checked[bucket] and bool(checked["rejected"]),
                             "codes": [r["code"] for r in checked["rejected"]]})
        result.append((case["name"], parsed, scope))
    return result, controls


def replay_regression(root, taxonomy):
    """Deterministic source-candidate and validator gates; no model access."""
    gold = json.loads((root / REGRESSION_PATH).read_text())
    entries, negatives = prepare(root, gold, taxonomy)
    output = empty_result()
    for (_, parsed, scope), case in zip(entries, gold["cases"], strict=True):
        candidates, _ = _score_candidates(parsed, parsed["sections"], scope[0])
        proposals = {"facts": [], "experiments": list(candidates.values())}
        # Adoption is checked from an annotated quote, not claimed as independent recall.
        for row in case["positives"]:
            if row["bucket"] == "facts":
                proposals["facts"].append({
                    **row["match"], "release_unit_id": case["release_unit_id"],
                    "section_id": row["section_id"], "verbatim_quote": row["excerpt"],
                })
        merge(output, verify(parsed, proposals, ("facts", "experiments"), taxonomy["concepts"], scope))
    _admit_rows(output, {d["doc_id"] for _, d, _ in entries}, taxonomy["concepts"])
    report = score({**output, "taxonomy_sha256": digest(taxonomy)}, gold)
    return {**report, "negatives": negatives,
            "passed": report["passed"] and all(c["rejected"] for c in negatives)}


def evaluate(root, receipt, offline=False):
    gold = json.loads((root / GOLD_PATH).read_text())
    taxonomy = load_taxonomy(root / "data/taxonomy/seed_taxonomy.yaml")
    taxonomy_sha = digest(taxonomy)
    ledger = {"status": "source_preflight", "source_revision": os.environ.get("GITHUB_SHA"),
              "taxonomy_sha256": taxonomy_sha, "gold_manifest_sha256": digest(gold),
              "model": MODEL, "documents": []}
    atomic_json(receipt, ledger)
    try:
        ledger["previous_cohort_offline_regression"] = replay_regression(root, taxonomy)
        if taxonomy_sha != gold["taxonomy_sha256"]:
            raise ValueError("Held-out taxonomy mismatch")
        entries, controls = prepare(root, gold, taxonomy)
    except (KeyError, OSError, ValueError, RuntimeError) as exc:
        ledger.update(status="blocked_before_api", error=type(exc).__name__)
        atomic_json(receipt, ledger)
        raise
    ledger["offline_negative_controls"] = controls
    ledger["source_pins"] = [
        {"doc_id": d["doc_id"], "kind": d["source_kind"], "sha256": d["source_sha256"],
         "parser": d["parser_version"], "sections": len(d["sections"])}
        for _, d, _ in entries
    ]
    ledger["status"] = "preflight_passed"
    atomic_json(receipt, ledger)
    if not (ledger["previous_cohort_offline_regression"]["passed"] and all(c["rejected"] for c in controls)):
        ledger["status"] = "blocked_before_api"
        atomic_json(receipt, ledger)
        return 2
    if offline:
        return 0
    config = Config.from_env(require_key=True)
    if config.model != MODEL or config.base_url != "https://api.openai.com/v1":
        raise SystemExit("Unexpected provider or model; no requests made")
    ids = {d["doc_id"] for _, d, _ in entries}
    broad, hybrid = empty_result(), empty_result()
    for name, parsed, scope in entries:
        budget = Budget(None)
        extractor = Extractor(root, config, budget)
        primary, _, error = extract_document(extractor, parsed, scope, taxonomy)
        combined = deepcopy(primary)
        focused, focused_error = {}, None
        if not error:
            supplement, focused, focused_error = focused_extract(extractor, parsed, scope, taxonomy)
            merge(combined, supplement)
            merge(broad, primary)
            if not focused_error:
                merge(hybrid, combined)
        ledger["documents"].append({
            "name": name, "doc_id": parsed["doc_id"], "broad_error": error, "focused_error": focused_error,
            "focused": focused, "billing": budget.receipt(),
            "broad_before_admission": {k: len(v) for k, v in primary.items()},
        })
        atomic_json(receipt, ledger)
    for name, result in (("broad", broad), ("hybrid", hybrid)):
        _admit_rows(result, ids, taxonomy["concepts"])
        ledger[name] = score({**result, "taxonomy_sha256": taxonomy_sha}, gold)
        for doc_receipt in ledger["documents"]:
            did = doc_receipt["doc_id"]
            rows = {k: [r for r in v if r["doc_id"] == did] for k, v in result.items()}
            doc_receipt[f"{name}_counts"] = {k: len(v) for k, v in rows.items()}
            doc_receipt[f"{name}_rejection_codes"] = dict(Counter(r["code"] for r in rows["rejected"]))
    complete = not any(d["broad_error"] or d["focused_error"] for d in ledger["documents"])
    ledger["status"] = "complete" if complete else "incomplete"
    atomic_json(receipt, ledger)
    return 0 if complete and ledger["hybrid"]["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(evaluate(Path.cwd(), Path(os.environ["PAIR_RECEIPT"]),
                              offline=os.environ.get("HOLDOUT_OFFLINE") == "1"))
