"""Bounded, source-only retrieval pass for claims missed in long-context extraction."""

import re

from analytics.extraction.llm_extractor import BudgetExceeded, ProviderError, digest
from analytics.extraction.pipeline import SYSTEM, empty_result, verify
from analytics.extraction.validators import CUES, RELATED, _norm, extraction_contract

MAX_SECTIONS = 8
MAX_CHARS = 26_000
RESULT = re.compile(r"\b(?:scored|achieved|reached|obtained)\s+(?:an?\s+average\s+of\s+)?\d+(?:\.\d+)?\s*%", re.I)
INSTRUCTION = (
    "Independently inspect the short source sections. For every clearly attributed benchmark result or explicit "
    "use of a listed technical concept, propose the applicable experiment or fact. Do not copy competitors' scores, "
    "mix effort settings, invent conditions, or infer adoption from comparisons. "
    "Return a JSON object with facts and experiments arrays using only the specified fields. "
    "Copy a contiguous verbatim_quote from a supplied section, with its section_id and section_path. "
    "For benchmark scores use metric score, a numeric value, unit percent, and conditions.benchmark. "
    "If several scores are reported for distinct conditions, keep each score with its own local condition, "
    "using conditions.configuration for stated effort. Prefer a short span that contains only one value "
    "and its condition. Use the release_unit_id from subjects. Use concept_id only when the quote contains "
    "the supplied concept or alias and an explicit stance, e.g. the authors themselves employ the method. "
    "Evidence hints are retrieval cues, not accepted findings. Omit ambiguous items. Maximum 20 per array."
)


def _matcher(terms):
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True)) + r")(?!\w)", re.I)


def evidence_windows(document, scope, taxonomy):
    """Retrieve source sections, never inspect gold data or other run outputs."""
    if len(scope) != 1 or len(scope[0].get("name", "").split()) == 0:
        return []
    words = _norm(scope[0]["name"]).split()
    names = {" ".join(words), " ".join(words[-2:])} if len(words) >= 3 else {" ".join(words)}
    subject = _matcher(names)
    expressions = {}
    for row in taxonomy["concepts"]:
        terms = {_norm(t) for t in (row["canonical_name"], *row["aliases"]) if len(_norm(t)) >= 3}
        if terms:
            expressions[row["concept_id"]] = _matcher(terms)
    scores, concepts = [], []
    for pos, section in enumerate(document["sections"]):
        heading = " / ".join(section["section_path"])
        text = _norm(section["text"])
        if not 20 <= len(text) <= 8000 or RELATED.search(heading):
            continue
        # Count results in which the named model appears nearby, ignoring rows with numbers alone.
        hits = sum(bool(subject.search(text[max(0, m.start()-90):m.start()])) for m in RESULT.finditer(text))
        if hits:
            scores.append((-hits, pos, section))
        cue = CUES["author_use"].search(text)
        if cue:
            term_hits = [
                cid for cid, term in expressions.items()
                if any(term.search(text, verb.end(), min(len(text), verb.end()+150))
                       for verb in CUES["author_use"].finditer(text))
            ]
            if term_hits:
                concepts.append((-len(term_hits), pos, section, sorted(term_hits)))
    return sorted(scores), sorted(concepts)


def focused_extract(extractor, document, scope, taxonomy):
    """Add at most two requests per singleton document; reapply the unchanged verifier."""
    selected = evidence_windows(document, scope, taxonomy)
    if not selected:
        return empty_result(), {}, None
    out, metrics = empty_result(), {}
    for mode, ranked in zip(("scores", "concepts"), selected, strict=True):
        sections, concept_ids, size = [], set(), 0
        for _, _, section, *found in ranked:
            chars = len(section["text"])
            if size + chars > MAX_CHARS:
                continue
            sections.append(section)
            size += chars
            if found:
                concept_ids.update(found[0])
            if len(sections) == MAX_SECTIONS:
                break
        if not sections:
            continue
        relevant = [
            {k: row[k] for k in ("concept_id", "canonical_name", "aliases")}
            for row in taxonomy["concepts"] if row["concept_id"] in concept_ids
        ]
        keys = ("facts", "experiments")
        request = {"subjects": scope, "sections": sections, "candidate_concepts": relevant,
                   "focus": mode, "output_contract": extraction_contract(keys)}
        try:
            response, error = extractor.call(document, digest(taxonomy), SYSTEM + "\n" + INSTRUCTION, request,
                                             stage=f"focused_{mode}", attempt=0)
        except (BudgetExceeded, ProviderError) as exc:
            return out, metrics, str(exc)
        subset = {**document, "sections": sections}
        checked = verify(subset, response, keys, taxonomy["concepts"], scope)
        if error:
            checked["rejected"] = [{"doc_id": document["doc_id"], "collection": "response", "code": error}]
        for r in checked["rejected"]:
            r.update(stage=f"focused_{mode}", attempt=0)
        for key in out:
            out[key].extend(checked[key])
        metrics[f"{mode}_sections"] = len(sections)
        metrics[f"{mode}_facts"] = len(checked["facts"])
        metrics[f"{mode}_experiments"] = len(checked["experiments"])
        metrics[f"{mode}_rejected"] = len(checked["rejected"])
    return out, metrics, None
