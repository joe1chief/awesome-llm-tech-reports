"""Opt-in Phase 2 structured preview; only the existing gates can admit facts."""

from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re

from analytics.extraction.llm_extractor import BudgetExceeded, ProviderError, canonical, digest
from analytics.extraction.pipeline import SYSTEM, chunks, empty_result, grouped_taxonomy
from analytics.extraction.taxonomy import normalize_label
from analytics.extraction.validators import (
    CUES, METRICS, PDF_WRAP, RELATED, Reject, _dimension, _find_quote, _metric_name, _quote_index, _term, _values,
    reconcile_conflicts, validate_response,
)
from analytics.normalization.institutions import indexes, load_institutions, publisher_reference

ROOT = Path(__file__).resolve().parent
STAGES = {
    "stage1": ("stage1_closed_set", ("concept_adoptions",)),
    "stage2": ("stage2_open_and_experiments", ("candidate_concepts", "experiments", "framework_implementations")),
    "repair": ("repair", ()),
}
SPECS = {
    "total_params_b": ("total_params", "billion parameters"),
    "active_params_b": ("active_params", "billion parameters"),
    "context_window_tokens": ("context_length", "tokens"),
    "pretraining_tokens_t": ("training_tokens", "trillion tokens"),
}
UNITS = {
    "percent": "percent", "score": "points", "tokens_per_sec": "tokens/s", "ms": "ms", "seconds": "seconds",
    "speedup_x": "×", "ratio": "ratio",
}
MAX_REPAIR_ITEMS = 12
MAX_REPAIR_SOURCE = 52_000


@dataclass
class Failure:
    collection: str
    index: int | str
    item: dict
    sections: list
    code: str


def wire_schema(stage, taxonomy, organizations):
    wire = json.loads((ROOT / "schemas" / f"{stage}_schema.json").read_bytes())
    props = wire["schema"]["properties"]
    ids = sorted(row["concept_id"] for row in taxonomy["concepts"])
    if stage == "stage1":
        props["organizations"]["items"]["enum"] = sorted({*organizations, "other"})
        props["concept_adoptions"]["items"]["properties"]["concept_id"]["enum"] = ids
    elif stage == "stage2":
        props["experiments"]["items"]["properties"]["related_concept_ids"]["items"]["enum"] = ids
        field = props["framework_implementations"]["items"]["properties"]
        field["target_concept_id"] = {"anyOf": [{"type": "string", "enum": ids}, {"type": "null"}]}
    return wire


def shape_ok(value, spec, defs):
    """Check the small schema subset used by the three wire contracts, even on cache hits."""
    if "$ref" in spec:
        return shape_ok(value, defs[spec["$ref"].split("/")[-1]], defs)
    if "anyOf" in spec:
        return any(shape_ok(value, option, defs) for option in spec["anyOf"])
    types = spec.get("type")
    types = [types] if isinstance(types, str) else types
    try:
        is_number = type(value) in (int, float) and isfinite(value)
    except OverflowError:
        is_number = False
    actual = {
        "object": isinstance(value, dict), "array": isinstance(value, list), "string": isinstance(value, str),
        "number": is_number, "integer": type(value) is int and is_number,
        "boolean": type(value) is bool, "null": value is None,
    }
    if not types or not any(actual[k] for k in types) or ("enum" in spec and value not in spec["enum"]):
        return False
    if isinstance(value, dict):
        return (spec.get("additionalProperties") is False and set(value) == set(spec["required"])
                and all(shape_ok(v, spec["properties"][k], defs) for k, v in value.items()))
    if isinstance(value, list):
        return len(value) <= 64 and all(shape_ok(v, spec["items"], defs) for v in value)
    return not isinstance(value, str) or len(value) <= 4096


def _context(sections):
    """The input retains the parser anchors without regenerating IDs at chunk boundaries."""
    return [{"section_id": s["section_id"], "section_path": " / ".join(s["section_path"]),
             "page": s.get("page"), "text": s["text"]} for s in sections]


def _anchor(item, sections):
    anchor = item.get("evidence") or {}
    quote = anchor.get("verbatim_quote")
    if not isinstance(quote, str) or not 15 <= len(quote) <= 320 or re.search(r"\.\.\.|…", quote):
        raise Reject("invalid_quote_format")
    section = next((s for s in sections if s["section_id"] == anchor.get("section_id")), None)
    if section is None:
        raise Reject("unknown_section")
    if anchor["section_path"] != " / ".join(section["section_path"]) or anchor["page"] != section.get("page"):
        raise Reject("incorrect_section_metadata")
    pdf_layout = section.get("page") is not None
    raw, sentence = _find_quote(quote, section["text"], _quote_index(section["text"], pdf_layout=pdf_layout),
                                pdf_layout=pdf_layout)
    return section, raw, sentence


def _projection(document, taxonomy, scope, collection, item, sections):
    """Map a strictly typed proposal to the existing evidence gate or to review only."""
    unit = scope[0]["release_unit_id"]
    if collection == "model_specs" and item["source_type"] == "unknown":
        if any(v is not None for key, v in item.items() if key not in {"source_type", "_spec"}):
            raise Reject("unknown_spec_has_claim")
        return None, None
    section, raw, context = _anchor(item, sections)
    semantics = PDF_WRAP.sub("", raw) if section.get("page") is not None else raw
    source = item.get("source_type")
    if source == "conflict":
        raise Reject("explicit_source_conflict")
    if source == "unknown":
        raise Reject("unknown_source_has_claim")
    anchor = {**item["evidence"], "verbatim_quote": raw}
    projection = {"release_unit_id": unit, "section_id": section["section_id"],
                  "section_path": section["section_path"], "verbatim_quote": raw}
    review = {"doc_id": document["doc_id"], "source_sha256": document["source_sha256"],
              "release_unit_id": unit, "collection": collection, "status": "review_only",
              "proposal": {**item, "evidence": anchor}}
    field = None
    if collection == "concept_adoptions":
        if source != "explicit_disclosure" and item["stance"] in {"adopted_production", "ablated_rejected", "not_disclosed"}:
            raise Reject("non_primary_adoption_claim")
        # Always validate concept and stance, even when conditions prevent formal admission.
        field = "facts"
        projection.update(concept_id=item["concept_id"], stance=item["stance"])
    elif collection == "model_specs":
        spec = item["_spec"]
        if item["value"] is None:
            raise Reject("reported_spec_missing_value")
        if spec in SPECS:
            if item["value"] <= 0:
                raise Reject("numeric_bounds")
            if not item.get("raw_value") or not _term(semantics, item["raw_value"]):
                raise Reject("numeric_raw_value_not_in_quote")
            if spec == "context_window_tokens" and re.search(r"\d[ \t]*[km]\b", item["raw_value"], re.I):
                explicit = (str(item["value"]), f"{item['value']:,}")
                if not any(re.search(rf"(?<![\d,.]){re.escape(v)}\s+tokens?\b", semantics, re.I) for v in explicit):
                    raise Reject("numeric_context_suffix_ambiguous")
            field = "experiments"
            metric, unit = SPECS[spec]
            projection.update(metric=metric, value=item["value"], unit=unit)
        elif spec in {"architecture_family", "training_precision"} and not _term(semantics, item["value"]):
            raise Reject("spec_value_not_in_quote")
        # A boolean assertion is intentionally not a published release fact.
    elif collection == "candidate_concepts":
        known = {normalize_label(term) for row in taxonomy["concepts"] for term in [row["canonical_name"], *row["aliases"]]}
        if known & {normalize_label(v) for v in [item["proposed_canonical_name"], *item["observed_aliases"]]}:
            raise Reject("candidate_already_in_taxonomy")
        named = {normalize_label(row["name"]) for row in scope}
        if normalize_label(item["proposed_canonical_name"]) in named or re.search(r"\d+(?:\.\d+)?[bm]\b", item["proposed_canonical_name"], re.I):
            raise Reject("model_name_as_candidate")
        if item["nearest_problem_group"] not in {None, *(r["problem_group"] for r in taxonomy["concepts"])}:
            raise Reject("unknown_problem_group")
        if not item["domains"] or len(set(item["domains"])) != len(item["domains"]):
            raise Reject("invalid_candidate_domains")
        field = "candidates"
        projection.update(canonical_name=item["proposed_canonical_name"], reason=item["why_not_in_seed"])
    elif collection == "experiments":
        metric, normalized_unit = _metric_name(item["metric_name"]), UNITS.get(item["metric_unit"])
        subject = item["subject_variant"]
        if subject == scope[0]["release_unit_id"] and len(scope) > 1 and not re.search(
                r"\b(?:all|every) (?:released |model )?variants?\b", semantics, re.I):
            raise Reject("experiment_release_scope_ambiguous")
        if subject != scope[0]["release_unit_id"]:
            matched = [v for v in scope if normalize_label(v["name"]) == normalize_label(subject)]
            if len(matched) != 1 or not _term(semantics, matched[0]["name"]):
                raise Reject("experiment_subject_not_in_quote")
            projection["variant_id"] = matched[0]["variant_id"]
        if not item["benchmark_or_task"] or not _term(semantics, item["benchmark_or_task"]):
            raise Reject("experiment_benchmark_not_in_quote")
        if bool(item["baseline_name"]) != (item["baseline_value"] is not None):
            raise Reject("incomplete_baseline")
        if item["baseline_name"] and not _term(semantics, item["baseline_name"]):
            raise Reject("experiment_baseline_not_in_quote")
        # Only fully supported metrics in the existing gate can reach canonical-shaped preview outputs.
        if metric not in METRICS or not normalized_unit:
            return None, {**review, "status": "review_only_numeric_unverified"}
        dim, _ = _dimension(normalized_unit)
        kind = METRICS[metric][1]
        if kind in {"score", "time", "throughput", "factor"} and len(_values(semantics, kind, dim, metric)) > 1:
            if item["baseline_name"]:
                return None, {**review, "status": "review_only_multi_value_comparison"}
            raise Reject("numeric_experiment_role_ambiguous")
        field = "experiments"
        conditions = {k: v for k, v in {"benchmark": item["benchmark_or_task"], "protocol": item["eval_protocol"],
                                        "configuration": item["limitations_or_conditions"]}.items() if v}
        projection.update(metric=metric, value=item["metric_value"], unit=normalized_unit, conditions=conditions)
    elif collection == "framework_implementations":
        if RELATED.search(" / ".join(section["section_path"])) or not _term(semantics, item["framework_name"]):
            raise Reject("framework_not_supported_by_quote")
        cue = {
            "supports_model": r"\bsupports?\b|\bcompatible with\b",
            "implements_mechanism": r"\bimplements?\b|\bimplementation\b",
            "used_for_training": r"\btrain\w*\b",
        }[item["relation"]]
        if not re.search(cue, semantics, re.I) or CUES["negated_adoption"].search(context):
            raise Reject("framework_relation_not_supported")
        if item["relation"] in {"supports_model", "used_for_training"} and not any(_term(semantics, v["name"]) for v in scope):
            raise Reject("framework_model_not_in_quote")
        if item["target_concept_id"]:
            target = next(c for c in taxonomy["concepts"] if c["concept_id"] == item["target_concept_id"])
            if not any(_term(semantics, term) for term in [target["canonical_name"], *target["aliases"]]):
                raise Reject("framework_target_not_in_quote")
        elif item["relation"] == "implements_mechanism":
            raise Reject("framework_target_required")
        return None, review
    if field is None:
        return None, review
    checked = validate_response({**document, "sections": [section]}, {field: [projection]}, taxonomy["concepts"],
                                {scope[0]["release_unit_id"]},
                                allowed_variant_ids={v["variant_id"] for v in scope}, numeric_anchors=True, normalize_pdf_layout=True)
    if checked["rejected"]:
        raise Reject(checked["rejected"][0]["code"])
    if (source not in {None, "explicit_disclosure"} or item.get("scope_or_condition")
            or (collection in {"model_specs", "concept_adoptions"} and len(scope) != 1)
            or item.get("baseline_name")):
        return None, review
    return {k: checked[k] for k in (field, "evidence")}, review


def _hint(item, sections):
    """Find a bounded repair target; candidates are never evidence admissions."""
    anchor = item.get("evidence") or {}
    quote = anchor.get("verbatim_quote")
    if not isinstance(quote, str) or not 15 <= len(quote) <= 320:
        quote = None
    if quote:
        exact = []
        for section in sections:
            try:
                pdf_layout = section.get("page") is not None
                _find_quote(quote, section["text"], _quote_index(section["text"], pdf_layout=pdf_layout),
                            pdf_layout=pdf_layout)
            except Reject:
                continue
            exact.append(section)
        if len(exact) == 1:
            return exact[0]
    return next((s for s in sections if s["section_id"] == anchor.get("section_id")), None)


def _similarity_hint(item, section):
    quote = (item.get("evidence") or {}).get("verbatim_quote")
    if not isinstance(quote, str) or not 15 <= len(quote) <= 320:
        return None

    def normalized(text):
        joined = re.sub(r"(?<=\w)-[ \t]*\n[ \t]*(?=\w)", "", text)
        return normalize_label(joined)

    target = normalized(quote)
    if not target:
        return None
    spans = re.split(r"(?<=[.!?])\s+|\n", section["text"][:30_000])
    candidates = (normalized(s) for s in spans if 0.65 * len(quote) <= len(s) <= 1.4 * len(quote))
    best = max((SequenceMatcher(None, target, v).ratio() for v in candidates), default=0.0)
    return round(best, 3) if best >= 0.88 else None


def _proposals(stage, payload):
    for collection in STAGES[stage][1]:
        for index, item in enumerate(payload[collection]):
            yield collection, index, item
    if stage == "stage1":
        for name, item in payload["model_specs"].items():
            if isinstance(item, dict):
                yield "model_specs", name, {**item, "_spec": name}


def _conflicted(accepted):
    facts = [row for _, (checked, _) in accepted for row in (checked or {}).get("facts", [])]
    experiments = [row for _, (checked, _) in accepted for row in (checked or {}).get("experiments", [])]
    _, _, quarantine = reconcile_conflicts(facts, experiments)
    return {row["item_id"]: row["code"] for row in quarantine if row.get("item_id")}


def _evict_conflicts(accepted, failures):
    blocked = _conflicted(accepted)
    kept = []
    for origin, result in accepted:
        checked, _ = result
        hit = next((blocked[rid] for key in ("facts", "experiments")
                    for row in (checked or {}).get(key, ())
                    if (rid := row.get("fact_id") or row.get("experiment_id")) in blocked), None)
        if hit:
            failures.append(Failure(origin.collection, origin.index, origin.item, origin.sections, hit))
        else:
            kept.append((origin, result))
    return kept


def _receipt(document, origin, stage, status="unresolved"):
    return {"doc_id": document["doc_id"], "collection": origin.collection, "index": origin.index,
            "stage": stage, "code": origin.code, "status": status}


def _repair(model_call, document, taxonomy, scope, failures):
    batch, by_index, pending, receipts, accepted = [], {}, [], [], []
    input_bytes = 0
    for index, bad in enumerate(failures):
        section = _hint(bad.item, bad.sections)
        if section is None or len(batch) >= MAX_REPAIR_ITEMS:
            pending.append(bad)
            continue
        suggestion = _similarity_hint(bad.item, section)
        candidate = (bad.item.get("evidence") or {}).get("verbatim_quote") or ""
        literal_at = section["text"].find(candidate)
        start = max(0, literal_at - 4500)
        excerpt = {**section, "text": section["text"][start:start + 10_000]}
        entry = {"item_index": index, "collection": bad.collection, "error": bad.code,
                 "item": bad.item, "source_section": _context([excerpt])[0],
                 **({"similarity_hint_only": suggestion} if suggestion is not None else {})}
        size = len(canonical(entry).encode())
        if input_bytes + size > MAX_REPAIR_SOURCE:
            pending.append(bad)
            continue
        input_bytes += size
        by_index[index] = bad, section
        batch.append(entry)
    if not batch:
        return accepted, failures, receipts, False
    result, error = model_call("repair", {"failed_items": batch}, attempt=1)
    if error:
        return accepted, failures, receipts, True
    fixes = result["repairs"]
    ids = [r["item_index"] for r in fixes]
    if len(ids) != len(set(ids)) or any(i not in by_index for i in ids):
        return accepted, failures, receipts, True
    fixer = {r["item_index"]: r for r in fixes}
    for index, (bad, section) in by_index.items():
        row = fixer.get(index)
        if row is None:
            pending.append(bad)
            continue
        if row["action"] == "drop":
            receipts.append(_receipt(document, bad, "repair", "dropped_not_admitted"))
            continue
        modified = {**bad.item}
        quote = row["fixed_verbatim_quote"]
        sid = row["fixed_section_id"]
        numeric, stance = row["fixed_numeric_value"], row["fixed_stance"]
        if (sid not in {None, section["section_id"]}
                or (modified.get("evidence") or {}).get("section_id") != section["section_id"] and sid is None):
            pending.append(bad)
            continue
        if quote is not None or sid is not None:
            if not modified.get("evidence") and quote is None:
                pending.append(bad)
                continue
            modified["evidence"] = {
                "section_id": section["section_id"], "section_path": " / ".join(section["section_path"]),
                "page": section.get("page"), "verbatim_quote": quote if quote is not None else modified["evidence"]["verbatim_quote"],
            }
        if numeric is not None:
            field = {"model_specs": "value", "experiments": "metric_value"}.get(bad.collection)
            if not field or not re.search(r"numeric|params|metric|bounds", bad.code):
                pending.append(bad)
                continue
            modified[field] = numeric
        if stance is not None:
            if bad.collection != "concept_adoptions" or not re.search(r"stance|adoption|ablation", bad.code):
                pending.append(bad)
                continue
            modified["stance"] = stance
        try:
            fixed = _projection(document, taxonomy, scope, bad.collection, modified, [section])
        except Reject as exc:
            pending.append(Failure(bad.collection, bad.index, modified, [section], str(exc)))
        else:
            accepted.append((Failure(bad.collection, bad.index, modified, [section], bad.code), fixed))
    return accepted, pending, receipts, True


def extract_structured(extractor, document, scope, taxonomy, registry_file):
    """Return canonical-shaped preview rows, local review rows and audit; never publish here."""
    outputs, review, metrics = empty_result(), [], Counter()
    if not scope or len({v["release_unit_id"] for v in scope}) != 1:
        return outputs, review, metrics, "ambiguous_release_scope"
    registry = load_institutions(registry_file)
    organization_index = indexes(registry)
    organization_ids = [row.institution_id for row in registry]
    organization_names = [{"institution_id": row.institution_id, "name": row.label,
                           "name_aliases": list(row.openalex_display_names), "model_families": list(row.model_families)}
                          for row in registry]
    unit = scope[0]["release_unit_id"]
    signature = digest([taxonomy, sha256(registry_file.read_bytes()).hexdigest()])
    scopes = chunks(document["sections"])
    if not scopes:
        return outputs, review, metrics, "no_parseable_sections"

    def model_call(stage, user, attempt=0):
        wire = wire_schema(stage, taxonomy, organization_ids)
        prompt = (ROOT / "prompts" / (STAGES[stage][0] + ".md")).read_text(encoding="utf-8")
        try:
            payload, error = extractor.call(document, signature, SYSTEM + "\n" + prompt, user,
                                            stage=f"structured-{stage}", attempt=attempt, response_schema=wire)
        except ValueError as exc:
            if str(exc) != "Request is too large for the short-context budget policy":
                raise
            return None, "structured_request_too_large"
        spec = wire["schema"]
        if error or not shape_ok(payload, spec, spec.get("$defs", {})):
            return None, error or "strict_schema_invalid"
        return payload, None

    accepted_total, stages_used, repair_used = [], {}, False
    organization_candidates, unmapped = set(), set()
    for stage in ("stage1", "stage2"):
        accepted, failures = [], []
        for chunk_index, sections in enumerate(scopes):
            prompt = {"doc_id": document["doc_id"], "release_unit_id": unit, "subjects": scope,
                      "frontier_institutions": organization_names,
                      "seed_taxonomy": grouped_taxonomy(taxonomy["concepts"], extended=True),
                      "sections": _context(sections)}
            if stage == "stage2":
                prompt["stage1_concept_ids"] = sorted({row["concept_id"] for _, (actual, _) in accepted_total
                                                       for row in (actual or {}).get("facts", [])})
            try:
                payload, error = model_call(stage, prompt)
            except (BudgetExceeded, ProviderError) as exc:
                return outputs, [], metrics, str(exc)
            if error or payload["doc_id"] != document["doc_id"] or payload["release_unit_id"] != unit:
                outputs["rejected"].append(_receipt(document, Failure("response", chunk_index, {}, [],
                    error or "scope_mismatch"), stage))
                return outputs, [], metrics, f"{stage}_response_rejected"
            if stage == "stage1":
                organization_candidates.update(payload["organizations"])
                unmapped.update(x for x in payload["unmapped_organizations"] if x.strip())
                # These fields have no individual evidence anchors in the supplied wire contract.
                review.append({"doc_id": document["doc_id"], "collection": "model_metadata",
                               "status": "unverified_model_suggestions", "chunk": chunk_index,
                               "disclosure_tier_assessment": payload["disclosure_tier_assessment"],
                               "modalities_in": payload["model_specs"]["modalities_in"],
                               "modalities_out": payload["model_specs"]["modalities_out"]})
            for collection, index, item in _proposals(stage, payload):
                origin = Failure(collection, f"{chunk_index}:{index}", item, sections, "")
                try:
                    value = _projection(document, taxonomy, scope, collection, item, sections)
                except Reject as exc:
                    origin.code = str(exc)
                    failures.append(origin)
                else:
                    accepted.append((origin, value))
        combined = _evict_conflicts(accepted_total + accepted, failures)
        if failures and not repair_used:
            try:
                fixed, failures, dropped, repair_used = _repair(model_call, document, taxonomy, scope, failures)
            except (BudgetExceeded, ProviderError) as exc:
                return outputs, [], metrics, str(exc)
            metrics["repair_calls"] += int(repair_used)
            metrics["repair_recovered_items"] += len(fixed)
            outputs["rejected"].extend(dropped)
            combined = _evict_conflicts(combined + fixed, failures)
        outputs["rejected"].extend(_receipt(document, f, stage) for f in failures)
        stages_used[stage] = len(failures)
        accepted_total = combined
        if stage == "stage1" and failures:
            break
    for _, (checked, extra) in accepted_total:
        for key, rows in (checked or {}).items():
            outputs[key].extend(rows)
        if extra:
            review.append(extra)
    # The catalog publisher is the deterministic source of organization binding.
    review.append({"doc_id": document["doc_id"], "collection": "organization_review",
                   "status": "unverified_model_suggestions", "model_candidates": sorted(organization_candidates),
                   "unmapped_organizations": sorted(unmapped),
                   "catalog_bindings": [publisher_reference(p, organization_index)
                                        for p in sorted({v["publisher"] for v in scope})]})
    metrics["stage1_unresolved"] = stages_used.get("stage1", 0)
    metrics["stage2_unresolved"] = stages_used.get("stage2", 0)
    metrics["stage2_blocked"] = int("stage2" not in stages_used)
    error = "stage1_gate_blocked" if "stage2" not in stages_used else "stage2_items_quarantined" if stages_used["stage2"] else None
    return outputs, review, metrics, error


def run_preview(root, args, extractor_factory):
    """Operate on an explicit pinned input cohort, with all outputs outside tracked data."""
    from concurrent.futures import ThreadPoolExecutor
    from analytics.extraction.llm_extractor import Budget, Config, atomic_json
    from analytics.extraction.parser import ParserError, parse_document
    from analytics.extraction.pipeline import BUCKETS, distinct, merge, pilot_documents, write_text
    from analytics.extraction.semantics import reconcile_document_facts
    from analytics.extraction.taxonomy import load_taxonomy
    from analytics.normalization.institutions import PATH as REGISTRY

    if args.resume_incomplete or args.recover_pilot:
        raise ValueError("structured preview cannot alter the sealed pilot or its replay")
    registry_file = root / REGISTRY
    taxonomy = load_taxonomy(root / "data/taxonomy/seed_taxonomy.yaml")
    organizations = [r.institution_id for r in load_institutions(registry_file)]
    if taxonomy.get("schema_version") != "2.0":
        raise ValueError("structured preview requires the active extended taxonomy")
    for stage in STAGES:
        wire_schema(stage, taxonomy, organizations)
    frozen_hash = json.loads((root / "data/normalized/manifest.json").read_bytes())["catalog_sha256"]
    selected = pilot_documents(root, args.max_docs, frozen_catalog_hash=frozen_hash)
    offline = args.offline or args.cache_only or args.dry_run
    cfg = Config.from_env(require_key=not (args.dry_run or args.cache_only))
    budget = Budget(0 if args.dry_run or args.cache_only else args.max_cost_usd)
    extractor = extractor_factory(root, cfg, budget)
    target = root / ".cache/phase2_structured"

    def one(pair):
        document, scope = pair
        state = {"doc_id": document["doc_id"]}
        try:
            parsed = parse_document(root, document, offline=offline)
        except ParserError:
            state["status"] = "parse_unavailable"
            return state, empty_result(), [], Counter()
        state.update(source_sha256=parsed["source_sha256"], sections=len(parsed["sections"]))
        if args.dry_run:
            state["status"] = "parsed_without_api"
            return state, empty_result(), [], Counter()
        accepted, review, stats, error = extract_structured(extractor, parsed, scope, taxonomy, registry_file)
        state["status"] = error or "complete"
        return state, accepted, review, stats

    outputs, review, receipts, metrics = empty_result(), [], [], Counter()
    with ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        for state, accepted, extra, stats in pool.map(one, selected):
            receipts.append(state)
            merge(outputs, accepted)
            review.extend(extra)
            metrics.update(stats)
    facts, semantic_rejections = reconcile_document_facts(
        distinct(outputs["facts"]), distinct(outputs["evidence"]), taxonomy["concepts"])
    outputs["facts"], outputs["experiments"], quarantine = reconcile_conflicts(facts, distinct(outputs["experiments"]))
    outputs["rejected"].extend(semantic_rejections + quarantine)
    refs = {ref for key in ("facts", "experiments", "candidates") for row in outputs[key] for ref in row["evidence_ids"]}
    outputs["evidence"] = [r for r in outputs["evidence"] if r["evidence_id"] in refs]
    summary = {**budget.receipt(), "cohort_catalog_sha256": frozen_hash, "taxonomy_sha256": digest(taxonomy),
               "registry_sha256": sha256(registry_file.read_bytes()).hexdigest(), "mode": "dry-run" if args.dry_run
               else "cache-only" if args.cache_only else "explicit-live-preview", "documents": receipts,
               "counts": {k: len(distinct(outputs[k])) for k in BUCKETS}, "review_items": len(review), "gates": dict(metrics)}
    if args.dry_run:
        atomic_json(target / "dry-run.json", summary)
    else:
        names = {"rejected": "quarantine.jsonl"}
        for key in BUCKETS:
            write_text(target / names.get(key, f"{key}.jsonl"), "".join(canonical(r) + "\n" for r in distinct(outputs[key])))
        write_text(target / "structured-review.jsonl", "".join(canonical(r) + "\n" for r in distinct(review)))
        atomic_json(target / "receipt.json", summary)
    for state in receipts:
        print(canonical(state), flush=True)
    return receipts, summary
