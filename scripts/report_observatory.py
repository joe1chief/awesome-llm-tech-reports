"""Phase 1: validate independent evidence, audit the catalog, or export candidate mentions."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import unicodedata
from collections import Counter
from datetime import date

from report_catalog import CATALOG, ROOT, https_url, read_catalog

DATA = ROOT / "data/observatory"
DOMAINS = ("data", "algorithm", "infrastructure", "evaluation")
RELATIONS = {"adopts", "implements", "evaluated_on", "mentions"}
STATUSES = {"publisher_disclosed", "external_estimate", "independent_measurement", "unknown", "conflicting"}
REVIEWS = {"source_checked", "human_reviewed", "unreviewed"}
STAGES = {"pretraining", "post-training", "inference", "evaluation"}
SOURCES = {"publisher", "independent", "third_party"}
MAX_PDF_BYTES = 25 * 1024 * 1024
MAX_CANDIDATE_PAGES = 24


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def need(condition, message):
    if not condition:
        raise ValueError(message)


def shape(value, keys, where):
    need(type(value) is dict and value.keys() == set(keys.split()), f"{where}: unexpected or missing fields")


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def normalized(value):
    return " ".join(unicodedata.normalize("NFKC", value).split()).casefold()


def unique(rows, field, name):
    result = {}
    for row in rows:
        key = row.get(field)
        need(isinstance(key, str) and bool(re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", key)), f"{name}: invalid ID {key}")
        need(key not in result, f"{name}: duplicate ID {key}")
        result[key] = row
    return result


def validate_taxonomy(bundle):
    shape(bundle, "version domains concepts", "taxonomy")
    need(bundle["version"] == 1 and tuple(bundle["domains"]) == DOMAINS, "taxonomy: unexpected schema or domains")
    concepts = unique(bundle["concepts"], "id", "taxonomy")
    aliases = {}
    for key, item in concepts.items():
        shape(item, "id label aliases domains definition", key)
        groups = item["domains"]
        need(isinstance(groups, list) and len(groups) == len(set(groups)) and groups
             and set(groups) <= set(DOMAINS), f"{key}: invalid domains")
        need(nonempty(item["definition"]) and nonempty(item["label"]) and isinstance(item["aliases"], list),
             f"{key}: invalid concept metadata")
        for name in [item["label"], *item["aliases"]]:
            need(nonempty(name), f"{key}: blank alias")
            tag = normalized(name)
            need(tag not in aliases, f"{key}: ambiguous or repeated alias {name}")
            aliases[tag] = key
    return concepts, aliases


def day(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return date.fromisoformat(value)
    raise ValueError(f"Invalid date {value!r}")


def archive_for(document, catalog, root):
    row = catalog.get(document["catalog_id"])
    need(row is not None, f"{document['id']}: unknown catalog release")
    path = (row.get("report") or {}).get("file")
    need(path and path == document["archive_path"], f"{document['id']}: not the bound release's archive")
    file = (root / path).resolve()
    need(file.is_relative_to(root.resolve()) and file.suffix.lower() == ".pdf" and file.is_file()
         and file.stat().st_size <= MAX_PDF_BYTES, f"{document['id']}: unavailable or excessive archive")
    need(hashlib.sha256(file.read_bytes()).hexdigest() == document["sha256"], f"{document['id']}: archive hash mismatch")
    return file


def check_evidence(bundle, rows, concepts, root=ROOT, *, verify_quotes=True):
    from pypdf import PdfReader

    shape(bundle, "version documents facts", "evidence")
    need(bundle["version"] == 1, "evidence: unexpected schema version")
    documents = unique(bundle["documents"], "id", "documents")
    catalog = {row["id"]: row for row in rows}
    archives = {}
    excerpts = {}
    for key, doc in documents.items():
        shape(doc, "id catalog_id title kind source_url archive_path sha256 published_on source_type checked_on", key)
        need(nonempty(doc["title"]) and doc["kind"] in {"technical report", "system card", "model card"}
             and doc["source_type"] in SOURCES and https_url(doc["source_url"]), f"{key}: invalid document metadata")
        checked = day(doc["checked_on"])
        need(doc["published_on"] is None or day(doc["published_on"]) <= checked, f"{key}: date after evidence check")
        archives[key] = archive_for(doc, catalog, root)
    for key, fact in unique(bundle["facts"], "id", "facts").items():
        shape(fact, "id document_id concept_id relation status review_status extraction scope claim evidence measurement", key)
        doc_key = fact["document_id"]
        need(doc_key in documents and fact["concept_id"] in concepts, f"{key}: unknown document or concept")
        need(fact["relation"] in RELATIONS and fact["status"] in STATUSES and fact["review_status"] in REVIEWS,
             f"{key}: invalid evidence classification")
        need(nonempty(fact["claim"]) and fact["extraction"] == "manual_source_check", f"{key}: missing manual attribution")
        scope, evidence = fact["scope"], fact["evidence"]
        shape(scope, "variant stage conditions", key)
        shape(evidence, "page section quote", key)
        need(scope["stage"] in STAGES and nonempty(scope["variant"]) and nonempty(scope["conditions"]),
             f"{key}: missing scope")
        need(type(evidence["page"]) is int and evidence["page"] >= 1 and nonempty(evidence["section"])
             and nonempty(evidence["quote"]) and len(evidence["quote"].split()) <= 12, f"{key}: missing locator")
        status = fact["status"]
        need(status != "publisher_disclosed" or documents[doc_key]["source_type"] == "publisher",
             f"{key}: disclosure must come from publisher")
        need(status != "independent_measurement" or documents[doc_key]["source_type"] == "independent",
             f"{key}: authors' results are not independent measurements")
        if fact["relation"] != "mentions":
            need(status not in {"unknown", "conflicting", "external_estimate"} and fact["review_status"] != "unreviewed",
                 f"{key}: unresolved evidence cannot assert a fact")
        if fact["relation"] == "evaluated_on":
            need(scope["stage"] == "evaluation" and "evaluation" in concepts[fact["concept_id"]]["domains"],
                 f"{key}: evaluation needs evaluation scope and concept")
        if (measurement := fact["measurement"]) is not None:
            shape(measurement, "value unit metric", key)
            value = measurement["value"]
            need(fact["relation"] == "evaluated_on" and type(value) in {int, float} and math.isfinite(value)
                 and nonempty(measurement["unit"]) and nonempty(measurement["metric"]), f"{key}: invalid measurement")
            need(measurement["unit"] != "percent" or 0 <= value <= 100, f"{key}: percentage outside [0, 100]")
            need(str(value) in evidence["quote"], f"{key}: value not present in evidence quote")
        if verify_quotes:
            page_key = (doc_key, evidence["page"])
            if page_key not in excerpts:
                reader = PdfReader(archives[doc_key])
                need(evidence["page"] <= len(reader.pages), f"{key}: invalid PDF page")
                excerpts[page_key] = normalized(reader.pages[evidence["page"] - 1].extract_text() or "")
            need(normalized(evidence["quote"]) in excerpts[page_key], f"{key}: quote not found on the pinned page")
    return documents


def build_audit(rows, catalog_bytes):
    def counts(group):
        reports = [row["report"] for row in group if row.get("report")]
        return {
            "releases": len(group),
            "with_document": len(reports),
            "without_document": len(group) - len(reports),
            "with_total_parameters": sum(bool(row.get("total_parameters")) for row in group),
            "report_kinds": dict(sorted(Counter(r["kind"] for r in reports).items())),
            "unique_catalog_document_ids": len({r.get("id") or r["url"] for r in reports}),
            "local_pdf_paths": len({r["file"] for r in reports if r.get("file")}),
        }
    years = sorted({row["released_on"][:4] for row in rows})
    return {
        "version": 1, "catalog_sha256": hashlib.sha256(catalog_bytes).hexdigest(),
        "unit": "catalog release row; secondary release events excluded",
        "interpretation": "Metadata coverage only; no inference about adoption, live URL health, or unobserved models.",
        "all": counts(rows), "by_release_year": {year: counts([r for r in rows if r["released_on"].startswith(year)])
                                                  for year in years},
    }


def mention_candidates(text, aliases):
    text = normalized(text)
    result = {}
    for phrase, key in sorted(aliases.items(), key=lambda pair: (-len(pair[0]), pair[0])):
        if key not in result and re.search(r"(?<!\w)" + re.escape(phrase) + r"(?!\w)", text):
            result[key] = phrase
    return sorted(result.items())


def candidate_pages(document, archive, aliases, limit):
    from pypdf import PdfReader

    need(1 <= limit <= MAX_CANDIDATE_PAGES, f"page limit must be 1–{MAX_CANDIDATE_PAGES}")
    pages = PdfReader(archive).pages
    for i in range(min(limit, len(pages))):
        for key, match in mention_candidates(pages[i].extract_text() or "", aliases):
            yield {"document_id": document["id"], "document_sha256": document["sha256"], "page": i + 1,
                   "concept_id": key, "matched_alias": match, "relation": "mentions", "review_status": "unreviewed"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("audit")
    commands.add_parser("check")
    candidate = commands.add_parser("candidates")
    candidate.add_argument("document_id")
    candidate.add_argument("--max-pages", type=int, default=8)
    args = parser.parse_args()
    rows = read_catalog()
    if args.command == "audit":
        print(json.dumps(build_audit(rows, (ROOT / CATALOG).read_bytes()), indent=2, sort_keys=True))
        return
    concepts, aliases = validate_taxonomy(load(DATA / "taxonomy.json"))
    bundle = load(DATA / "evidence.json")
    documents = check_evidence(bundle, rows, concepts, verify_quotes=args.command == "check")
    if args.command == "check":
        print(f"Observatory: {len(concepts)} concepts; {len(documents)} pinned PDFs; {len(bundle['facts'])} evidence records")
        return
    need(args.document_id in documents, "unknown sample document")
    doc = documents[args.document_id]
    archive = archive_for(doc, {row["id"]: row for row in rows}, ROOT)
    print(json.dumps(list(candidate_pages(doc, archive, aliases, args.max_pages)), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
