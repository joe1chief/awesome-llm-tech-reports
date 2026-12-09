"""Optional evidence registrations for relation types absent from Phase 2's pilot schema."""

from datetime import date
from hashlib import sha256
import json
import re

from analytics.extraction.taxonomy import normalize_label


DIRECT = {
    "trained_on": r"(?:was |is )?(?:pretrained|trained|fine tuned) on",
    "derived_from": r"(?:was |is )?(?:derived from|initialized from|distilled from)",
    "implements": r"(?:natively )?(?:implements|supports)",
    "addresses": r"(?:directly )?(?:addresses|mitigates|reduces)",
}
FIELDS = {"relation", "release_unit_id", "source", "source_label", "target", "target_label",
          "evidence_ids", "observed_on"}
EXCLUDED = re.compile(r"\b(?:not|never|without|future|candidate|might|may|baseline|related work)\b")
ENTITY = re.compile(r"(?:dataset|framework):[a-z0-9][a-z0-9_-]{1,79}\Z")


def _known_concept(identifier, label, taxonomy, *, kind=None):
    if identifier not in taxonomy:
        return False
    row = taxonomy[identifier]
    allowed = {normalize_label(x) for x in [row["canonical_name"], *row["aliases"]]}
    return label in allowed and (kind is None or row["node_type"] == kind)


def attach_exact_relations(graph, records, *, evidence, units, variants, concepts, as_of, first_observed_date):
    """Only explicit, typed, quote-bound relations can join; unknowns fail closed."""
    known = {r["release_unit_id"]: r for r in units}
    labels = {k: {normalize_label(v["name"])} for k, v in known.items()}
    bindings = set()
    for row in variants:
        labels[row["release_unit_id"]].add(normalize_label(row["name"]))
        bindings.add((row["document_id"], row["release_unit_id"]))
    quotes = {e["evidence_id"]: e for e in evidence if e.get("verified_in_source") is True and
              e.get("source_type") == "explicit_disclosure"}
    taxonomy = {c["concept_id"]: c for c in concepts}
    added = []
    for row in records:
        if not isinstance(row, dict) or set(row) != FIELDS:
            raise ValueError("Typed relation registration has unknown fields")
        kind, uid = row["relation"], row["release_unit_id"]
        observed = date.fromisoformat(row["observed_on"])
        if kind not in DIRECT or uid not in known or not (date.fromisoformat(first_observed_date) <= observed <= date.fromisoformat(as_of)):
            raise ValueError("Unsupported relationship, unknown release, or unavailable timestamp")
        src, dst = row["source"], row["target"]
        sl, dl = (normalize_label(row[n]) for n in ("source_label", "target_label"))
        if not (2 <= len(sl) <= 120 and 2 <= len(dl) <= 120):
            raise ValueError("Typed relation needs exact source and target labels")
        shape = {
            "trained_on": src == uid and sl in labels[uid] and bool(ENTITY.fullmatch(dst)) and dst.startswith("dataset:"),
            "derived_from": src == uid and sl in labels[uid] and dst in known and dst != uid and dl in labels[dst],
            "implements": bool(ENTITY.fullmatch(src)) and src.startswith("framework:") and _known_concept(dst, dl, taxonomy),
            "addresses": _known_concept(src, sl, taxonomy, kind="mechanism") and _known_concept(dst, dl, taxonomy, kind="problem"),
        }[kind]
        refs = row["evidence_ids"]
        if (not shape or not isinstance(refs,list) or not refs or len(set(refs)) != len(refs)
                or not set(refs) <= quotes.keys()):
            raise ValueError("Typed relation has an invalid entity or evidence binding")
        phrase = re.compile(r"(?<!\w)" + re.escape(sl) + r"\s+(?:" + DIRECT[kind] + r")\s+" + re.escape(dl) + r"(?!\w)")
        for ref in refs:
            e = quotes[ref]
            if (e["doc_id"], uid) not in bindings:
                raise ValueError("Typed relation quote is outside its release scope")
            sentences = re.split(r"[.!?;]\s+|\n\s*\n", e["verbatim_quote"])
            if not any(phrase.search(normalize_label(sentence)) and not EXCLUDED.search(normalize_label(sentence))
                       for sentence in sentences):
                raise ValueError("Typed relation is not an explicit affirmative statement in the quote")
        identity = sha256(json.dumps([kind,uid,src,dst],separators=(",",":")).encode()).hexdigest()[:24]
        added.append({"edge_id":"typed:"+identity, "relation":kind, "release_unit_id":uid, "source":src,
                      "target":dst, "source_label":row["source_label"], "target_label":row["target_label"],
                      "explicit_relation_registration": True, "org":known[uid]["publisher"], "observed_on":observed.isoformat(),
                      "month":observed.isoformat()[:7], "date_proxy":False, "evidence_ids":sorted(refs),
                      **({"concept_id":dst} if kind == "implements" else {})})
    if added:
        graph["layer2"]["edges"].extend(added)
        graph["layer2"]["edges"].sort(key=lambda e:(e["relation"],e["source"],e["target"]))
        for e in added:
            kind=e["relation"]
            graph["layer2"]["relation_counts"][kind] = 1 + graph["layer2"]["relation_counts"].get(kind,0)
