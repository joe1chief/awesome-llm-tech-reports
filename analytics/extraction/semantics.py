"""Final semantic checks on source-gated records; no model calls or new evidence."""

from collections import defaultdict
import re
import unicodedata

from analytics.extraction.llm_extractor import digest


EXPANSION = re.compile(r"(?P<long>[A-Z][A-Za-z]+(?:[ -][A-Z][A-Za-z]+){2,7})\s*\((?P<short>[A-Z]{3,8})\)")


def label(text):
    ascii_fold = unicodedata.normalize("NFKC", text).casefold()
    return " ".join(re.findall(r"[\w]+", ascii_fold))


def reconcile_document_facts(facts, evidence, concepts):
    """Quarantine mismatched explicit expansions; merge same scoped claim within a document."""
    sources = {row["evidence_id"]: row for row in evidence}
    taxonomy = {row["concept_id"]: row for row in concepts}
    accepted, rejected = defaultdict(list), []
    for fact in facts:
        concept = taxonomy[fact["concept_id"]]
        names = [concept["canonical_name"], *concept["aliases"]]
        aliases = {name for name in names if re.fullmatch(r"[A-Z]{3,8}", name)}
        labels = {label(name) for name in names}
        conflict = False
        for ref in fact["evidence_ids"]:
            if ref not in sources:
                conflict = True
                break
            quote = sources[ref]["verbatim_quote"]
            for expansion in EXPANSION.finditer(quote):
                name, short = expansion.group("long", "short")
                words = re.findall(r"[A-Z][a-zA-Z]+", name)
                suffix = words[-len(short):]
                if short in aliases and "".join(word[0] for word in suffix) == short:
                    if label(" ".join(suffix)) not in labels:
                        conflict = True
                        break
            if conflict:
                break
        if conflict:
            rejected.append({"doc_id": fact["doc_id"], "collection": "facts", "index": None,
                             "item_id": fact["fact_id"], "code": "ambiguous_or_missing_acronym_evidence"})
            continue
        key = tuple(fact.get(field) for field in ("release_unit_id", "variant_id", "concept_id", "stance", "doc_id"))
        accepted[key].append(fact)

    result = []
    for key, claims in accepted.items():
        row = min(claims, key=lambda item: item["fact_id"])
        result.append({**row, "fact_id": "fact:" + digest(key)[:24],
                       "evidence_ids": sorted({ref for claim in claims for ref in claim["evidence_ids"]})})
    return sorted(result, key=lambda row: row["fact_id"]), sorted(rejected, key=lambda row: row["item_id"])
