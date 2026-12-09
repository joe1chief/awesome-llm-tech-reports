"""Build an unlabelled extraction review worklist and score reviewed scopes only."""

import argparse
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path

from analytics.extraction.taxonomy import load_taxonomy
from analytics.prediction.inputs import DATASETS, jsonl, prepared_inputs
from analytics.schemas import Domain, Stance

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "data/eval/golden_set_template.jsonl"
DATE = "2026-12-08"
TIER2 = "tier_2_system_card_or_blog"
TIER3 = "tier_3_model_card"


def _scope(row):
    return row["release_unit_id"], row.get("variant_id") or ""


def _id(*fields):
    return "review:" + sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()[:20]


def build_review_rows(root=ROOT):
    """Use every admitted fact/experiment, grouped by anchored source passage and scope."""
    with prepared_inputs(root, as_of=DATE) as (source, _):
        def load(key):
            return jsonl(source / DATASETS[key])

        evidence = {x["evidence_id"]: x for x in load("evidence") if x["verified_in_source"]}
        documents = {d["doc_id"]: d for d in jsonl(source / "data/normalized/documents.jsonl")}
        taxonomy = load_taxonomy(source / "data/taxonomy/seed_taxonomy.yaml")["concepts"]
        concepts = {c["concept_id"]: c["domains"] for c in taxonomy}
        units = defaultdict(list)
        for v in jsonl(source / "data/normalized/model_variants.jsonl"):
            units[v["document_id"]].append(v)
        groups = {}
        for kind in ("facts", "experiments"):
            for item in load(kind):
                receipts = [evidence[k] for k in item["evidence_ids"]]
                proof = receipts[0]
                if any(e["doc_id"] != item["doc_id"] for e in receipts):
                    raise ValueError("Evidence does not belong to the review document")
                doc = documents[item["doc_id"]]
                scope = item["doc_id"], proof["section_id"], *_scope(item)
                row = groups.setdefault(scope, {
                    "sample_id": _id(*scope), "sample_type": "prefilled_extraction_scope",
                    "document": doc, "section_id": proof["section_id"], "section_path": proof["section_path"],
                    "section_source_sha256": proof["source_sha256"], "release_unit_id": item["release_unit_id"],
                    "variant_id": item["variant_id"], "domain_strata": [], "prediction": {
                        "concepts": [], "quotes": [], "numerics": [],
                    }, "annotation": None,
                })
                if kind == "facts":
                    row["domain_strata"].extend(concepts[item["concept_id"]])
                    row["prediction"]["concepts"].append({
                        "concept_id": item["concept_id"], "stance": item["stance"],
                    })
                else:
                    # Architecture parameters are reviewed as algorithm, not a proof of a taxonomy concept.
                    row["domain_strata"].append("algorithm")
                    row["prediction"]["numerics"].append({
                        k: item[k] for k in ("metric", "value", "unit", "conditions")
                    })
                # Keep each distinct linked receipt. Additional sections remain explicitly identified.
                seen = {r["evidence_id"] for r in row["prediction"]["quotes"]}
                row["prediction"]["quotes"].extend({k: e[k] for k in (
                    "evidence_id", "doc_id", "source_sha256", "source_url", "section_path",
                    "page_or_anchor", "verbatim_quote",
                )} for e in receipts if e["evidence_id"] not in seen)
        rows = sorted(groups.values(), key=lambda row: (row["document"]["disclosure_tier"], row["sample_id"]))
        prefilled = {r["document"]["doc_id"] for r in rows}
        # Blind prompts sample real document metadata. Their domains are annotation focus,
        # never labels about the document's contents or claims.
        for tier, domain in ((TIER2, "evaluation"), (TIER3, "data"), (TIER3, "infrastructure"), (TIER3, "evaluation")):
            available = sorted((d for d in documents.values() if d["disclosure_tier"] == tier
                                and d.get("url", "").startswith("https://") and d["doc_id"] in units
                                and d["doc_id"] not in prefilled),
                               key=lambda d: sha256(f"{tier}|{domain}|{d['doc_id']}".encode()).hexdigest())
            if not available:
                continue
            doc = available[0]
            variant = sorted(units[doc["doc_id"]], key=lambda v: v["variant_id"])[0]
            rows.append({
                "sample_id": _id(doc["doc_id"], "review-only", domain), "sample_type": "review_only",
                "document": doc, "section_id": None, "section_path": None, "section_source_sha256": None,
                "release_unit_id": variant["release_unit_id"], "variant_id": variant["variant_id"],
                "domain_strata": [domain], "prediction": None, "annotation": None,
            })
            prefilled.add(doc["doc_id"])
        for row in rows:
            row["domain_strata"] = sorted(set(row["domain_strata"]))
    return rows


def _map_unique(items, key, value=lambda x: x):
    out = {}
    for item in items:
        k, v = key(item), value(item)
        if k in out and out[k] != v:
            raise ValueError(f"Conflicting annotations for {k!r}")
        out[k] = v
    return out


def _prf(tp, fp, fn):
    return {
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
        "tp": tp, "fp": fp, "fn": fn,
    }


def _rate(m):
    return {"accuracy": m[0] / m[1] if m[1] else None, "correct": m[0], "N": m[1]}


def _number_key(row):
    return row["metric"], row["unit"], json.dumps(row["conditions"], sort_keys=True, separators=(",", ":"))


def _number_value(row):
    try:
        value = Decimal(str(row["value"]))
    except InvalidOperation as exc:
        raise ValueError("Invalid normalized numeric value") from exc
    if not value.is_finite():
        raise ValueError("Non-finite normalized numeric value")
    return value


def score(rows):
    counts = Counter()
    strata = defaultdict(Counter)
    seen = set()
    pr = [0, 0, 0]
    stance, quote, numeric = [0, 0], [0, 0], [0, 0]
    for row in rows:
        sample_id = row["sample_id"]
        if sample_id in seen:
            raise ValueError(f"Duplicate sample_id: {sample_id}")
        seen.add(sample_id)
        gold = row.get("annotation")
        pred = row.get("prediction")
        cells = [(d, row["document"]["disclosure_tier"]) for d in row["domain_strata"]]
        for cell in cells:
            strata[cell]["samples"] += 1
            strata[cell]["prefilled"] += int(pred is not None)
        if not isinstance(gold, dict) or gold.get("status") != "reviewed":
            counts["pending"] += 1
            continue
        if not gold.get("reviewer") or gold.get("match_scope_complete") is not True:
            raise ValueError(f"Reviewed annotation needs reviewer and complete scoped reference: {sample_id}")
        if pred is None:
            counts["reviewed_without_prediction"] += 1
            continue
        counts["scored"] += 1
        for cell in cells:
            strata[cell]["scored"] += 1
        # Full gold concept lists (including any misses) are required; an explicit
        # empty list is a legitimate reviewed negative, but missing keys are not.
        pc, gc = (_map_unique(m["concepts"], lambda c: c["concept_id"], lambda c: Stance(c["stance"]))
                  for m in (pred, gold))
        common = pc.keys() & gc.keys()
        pr[0] += len(common)
        pr[1] += len(pc.keys() - gc.keys())
        pr[2] += len(gc.keys() - pc.keys())
        stance[0] += sum(pc[i] == gc[i] for i in common)
        stance[1] += len(common)
        pq = _map_unique(pred["quotes"], lambda q: q["evidence_id"])
        gq = _map_unique(gold["quotes"], lambda q: q["evidence_id"])
        if set(pq) != set(gq):
            raise ValueError(f"Each proposed quote requires a verdict: {sample_id}")
        for eid, p in pq.items():
            label = gq[eid]
            if type(label.get("valid")) is not bool:
                raise ValueError("Quote verdict must be Boolean")
            fields = ("doc_id", "source_sha256", "source_url", "section_path", "page_or_anchor", "verbatim_quote")
            quote[0] += label["valid"] is True and all(k in label and label[k] == p[k] for k in fields)
            quote[1] += 1
        pn, gn = (_map_unique(m["numerics"], _number_key, _number_value) for m in (pred, gold))
        # Union denominator charges both hallucinated and missed observables.
        numeric[0] += sum(pn[k] == gn[k] for k in pn.keys() & gn.keys())
        numeric[1] += len(pn.keys() | gn.keys())
    coverage = {}
    for domain in Domain:
        for tier in ("tier_1_full_report", TIER2, TIER3):
            d = strata[(str(domain), tier)]
            coverage[f"{domain}/{tier}"] = {k: d[k] for k in ("samples", "prefilled", "scored")}
    return {
        "sample_count": len(seen),
        "counts": {k: counts[k] for k in ("pending", "reviewed_without_prediction", "scored")},
        "coverage": coverage, "concept": _prf(*pr), "stance": _rate(stance),
        "quote_provenance": _rate(quote), "numeric_parsing": _rate(numeric),
        "methodology": "Exploratory Phase 2 review scopes; not population estimates. Unlabelled or review-only items "
                       "are not scored. Stance denominator is concept matches; quote denominator is independently "
                       "reviewed candidate excerpts; numeric denominator is the union of normalized scoped fields.",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=TEMPLATE, help="JSONL template or separately reviewed copy")
    parser.add_argument("--generate", type=Path, help="Write a new blank review template; refuses to overwrite")
    args = parser.parse_args()
    if args.generate:
        args.generate.parent.mkdir(parents=True, exist_ok=True)
        with args.generate.open("x", encoding="utf-8") as out:
            for row in build_review_rows():
                out.write(json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
    else:
        print(json.dumps(score(jsonl(args.input)), indent=2, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
