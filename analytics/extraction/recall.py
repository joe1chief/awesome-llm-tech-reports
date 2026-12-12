"""Bounded, source-only retrieval pass for claims missed in long-context extraction."""

from collections import Counter
import re

from analytics.extraction.llm_extractor import BudgetExceeded, ProviderError, digest
from analytics.extraction.pipeline import SYSTEM, empty_result, verify
from analytics.extraction.table_evidence import table_measurements
from analytics.extraction.validators import CUES, RELATED, Reject, _find_quote, _norm, _quote_index, _score_clauses, extraction_contract

MAX_SECTIONS = 8
MAX_CHARS = 26_000
RESULT = re.compile(r"\b(?:scored|achieved|reached|obtained)\s+(?:an?\s+average\s+of\s+)?\d+(?:\.\d+)?\s*%", re.I)
CONCEPT_INSTRUCTION = (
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
    "In scores focus, inspect each score_clauses entry independently first; it is a literal snippet from "
    "the named section, not a model answer. Return the explicitly stated score with the named effort, if any. "
    "Do not add harness, task counts, versions, or inferred settings from outside the result clause. "
    "Omit ambiguous items. Maximum 20 per array."
)
SCORE_SELECTOR = (
    "Return exactly one JSON object with one key, selected_ids, whose value is an array of distinct candidate IDs. "
    "Select each measured benchmark score or supported context cap of the named subject, "
    "not a hypothetical, comparison-only score of another model, or a generic dataset statistic. "
    "Use only IDs supplied in candidates and copy them literally. Return an empty array if none qualify. "
    "Never output measurements, quotes, conditions, section labels or additional fields."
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
        scored = _score_clauses(text, [scope[0]["name"]])
        tabular = table_measurements(section["text"], [scope[0]["name"]])
        caps = _context_caps(text, scope[0]["name"])
        hits = 10 * len(scored) + min(len(tabular), 6) + 10 * len(caps)
        hits += sum(bool(subject.search(text[max(0, m.start()-90):m.start()])) for m in RESULT.finditer(text))
        if hits:
            scores.append((-hits, pos, section))
        cues = list(CUES["author_use"].finditer(text))
        if "architecture" in heading.casefold() and subject.search(text[:700]):
            cues.extend(re.finditer(r"\bthe architecture\s+(?:incorporates?|uses?|employs?|integrates?)\b", text, re.I))
        if cues:
            term_hits = [
                cid for cid, term in expressions.items()
                if any(term.search(text, verb.end(), min(len(text), verb.end()+150))
                       for verb in cues)
            ]
            if term_hits:
                concepts.append((-len(term_hits), pos, section, sorted(term_hits)))
    return sorted(scores), sorted(concepts)


def _context_caps(text, name):
    pattern = (
        rf"(?<![\w-]){re.escape(name)}(?=\s)(?:\s+series)?"
        r"(?:[\w ,'-]|\.(?=\d)|\([^()]{1,70}\)){0,165}?"
        r"\b(?:supports?|offers?)\s+"
        r"(?:an?\s+)?(?:maximum\s+)?context (?:length|window)\s+(?:of|up to)\s+"
        r"(?P<n>[0-9]+(?:,[0-9]{3})*)(?:\s*(?P<scale>k|m|thousand|million))?\s+tokens?\b"
    )
    scale = {"": 1, "k": 1000, "m": 1000000, "thousand": 1000, "million": 1000000}
    return [(int(m["n"].replace(",", "")) * scale[(m["scale"] or "").casefold()], m.group())
            for m in re.finditer(pattern, text, re.I)]


def _score_candidates(document, sections, subject):
    """Bind values before the model call, retaining only literal source spans."""
    candidates, contexts = {}, {}
    for section in sections:
        sid, raw = section["section_id"], section["text"]
        if RELATED.search(" / ".join(section["section_path"])):
            continue
        anchors = [
            (number, benchmark, effort, span, metric, "percent", False)
            for number, benchmark, effort, span, metric in _score_clauses(raw, [subject["name"]])
        ] + [
            (number, None, None, span, "context_length", "tokens", False)
            for number, span in _context_caps(_norm(raw), subject["name"])
        ] + [
            (number, benchmark, None, span, metric, "percent", True)
            for number, benchmark, metric, span in table_measurements(raw, [subject["name"]])
        ]
        if not anchors:
            continue
        index = _quote_index(raw)
        for number, benchmark, effort, span, metric, unit, in_table in anchors[:24]:
            try:
                quote, context = _find_quote(span, raw, index)
            except Reject:
                continue
            if in_table:
                context = quote  # Column and row are validated independently against the exact source section.
            if len(context) > 2000 or len(candidates) >= 36:
                continue
            candidate_id = "s-" + digest([document["source_sha256"], sid, span])[:16]
            conditions = {"benchmark": benchmark} if benchmark else {}
            if effort:
                conditions["configuration"] = effort
            candidates[candidate_id] = {
                "release_unit_id": subject["release_unit_id"], "section_id": sid,
                "metric": metric, "unit": unit, "value": float(number),
                "conditions": conditions, "verbatim_quote": quote,
            }
            contexts[candidate_id] = context
    return candidates, contexts


def _select_scores(extractor, document, sections, scope, taxonomy):
    out = empty_result()
    candidates, contexts = _score_candidates(document, sections, scope[0])
    metrics = {
        "scores_sections": len(sections),
        "scores_section_ids": [section["section_id"] for section in sections],
        "scores_candidate_by_section": dict(Counter(row["section_id"] for row in candidates.values())),
    }
    if not candidates:
        return out, metrics, None
    request = {"subject": scope[0]["name"], "candidates": [
        {"id": cid, "section_id": row["section_id"], "source_span": row["verbatim_quote"],
         "source_context": contexts[cid], "bound_value": row["value"],
         "bound_unit": row["unit"], "bound_metric": row["metric"], "bound_conditions": row["conditions"]}
        for cid, row in candidates.items()
    ]}
    try:
        response, error = extractor.call(document, digest(taxonomy), SCORE_SELECTOR, request,
                                         stage="focused_score_selector", attempt=0)
    except (BudgetExceeded, ProviderError) as exc:
        return out, metrics, str(exc)
    selected_ids = response.get("selected_ids") if isinstance(response, dict) else None
    if (error or not isinstance(selected_ids, list) or set(response) != {"selected_ids"}
            or len(selected_ids) > len(candidates)
            or any(not isinstance(cid, str) or cid not in candidates for cid in selected_ids)
            or len(set(selected_ids)) != len(selected_ids)):
        code = error or "invalid_score_selection"
        out["rejected"].append({"doc_id": document["doc_id"], "collection": "response",
                                "code": code, "stage": "focused_score_selector", "attempt": 0})
        return out, metrics, code

    rows = [candidates[cid] for cid in selected_ids]
    subset = {**document, "sections": sections}
    checked = verify(subset, {"experiments": rows}, ("experiments",), taxonomy["concepts"], scope)
    for r in checked["rejected"]:
        r.update(stage="focused_score_selector", attempt=0)
    evidence_sections = {e["evidence_id"]: e["section_id"] for e in checked["evidence"]}
    for e in checked["evidence"]:
        e["extraction_method"] = "llm_selected_source_clause"
    metrics.update(
        scores_selected_by_section=dict(Counter(row["section_id"] for row in rows)),
        scores_verified_by_section=dict(Counter(
            evidence_sections[eid] for row in checked["experiments"] for eid in row["evidence_ids"]
        )),
        scores_experiments=len(checked["experiments"]), scores_rejected=len(checked["rejected"]),
    )
    return checked, metrics, None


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
        if mode == "scores":
            checked, score_metrics, error = _select_scores(extractor, document, sections, scope, taxonomy)
            metrics.update(score_metrics)
        else:
            relevant = [
                {k: row[k] for k in ("concept_id", "canonical_name", "aliases")}
                for row in taxonomy["concepts"] if row["concept_id"] in concept_ids
            ]
            keys = ("facts", "experiments")
            request = {"subjects": scope, "sections": sections, "candidate_concepts": relevant,
                       "focus": mode, "score_clauses": [], "output_contract": extraction_contract(keys)}
            try:
                response, error = extractor.call(document, digest(taxonomy), SYSTEM + "\n" + CONCEPT_INSTRUCTION,
                                                 request, stage="focused_concepts", attempt=0)
            except (BudgetExceeded, ProviderError) as exc:
                return out, metrics, str(exc)
            checked = verify({**document, "sections": sections}, response, keys, taxonomy["concepts"], scope)
            if error:
                checked["rejected"] = [{"doc_id": document["doc_id"], "collection": "response", "code": error}]
            for r in checked["rejected"]:
                r.update(stage="focused_concepts", attempt=0)
            metrics.update(concepts_sections=len(sections), concepts_facts=len(checked["facts"]),
                           concepts_experiments=len(checked["experiments"]), concepts_rejected=len(checked["rejected"]))
        for key in out:
            out[key].extend(checked[key])
        if error:
            return out, metrics, error
    return out, metrics, None
