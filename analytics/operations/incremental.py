"""Bounded, incremental Phase 2 extraction for a sealed staging workspace."""

from collections import Counter, defaultdict
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re

from analytics.extraction.llm_extractor import Budget, Config, Extractor, atomic_json, canonical, digest
from analytics.extraction.parser import ParserError, parse_document
from analytics.extraction.pipeline import distinct, extract_document, write_text
from analytics.extraction.semantics import reconcile_document_facts
from analytics.extraction.taxonomy import load_taxonomy
from analytics.extraction.validators import reconcile_conflicts
from analytics.prediction.inputs import BASE_PATH, DATASETS, file_hash, jsonl, read_cohort

NORMALIZED = Path("data/normalized")
TAXONOMY = Path("data/taxonomy/seed_taxonomy.yaml")
CATALOG = Path("data/catalog.json")
TIERS = {"tier_1_full_report", "tier_2_system_card_or_blog"}
SHA = re.compile(r"[a-f0-9]{64}")
SUBJECT_FIELDS = ("release_unit_id", "variant_id", "name", "publisher", "variant_role")
SOURCE_PRIORITY = {name: i for i, name in enumerate(
    ("arxiv_html", "archived_pdf", "arxiv_pdf", "publisher_pdf", "publisher")
)}
SOURCE_FIELDS = ("url", "arxiv_id", "archive_path", "pdf_url", "content_sha256", "source_revision")


def _json(path):
    return json.loads(path.read_bytes())


def _inventory(root, *, require_catalog=True):
    """Read only hash-bound normalized inputs, with no ambiguous subject guesses."""
    manifest = _json(root / NORMALIZED / "manifest.json")
    if require_catalog and manifest["catalog_sha256"] != file_hash(root / CATALOG):
        raise ValueError("Normalized inventory does not match the live catalog")
    rows = {}
    for name in ("release_units.jsonl", "documents.jsonl", "model_variants.jsonl"):
        p = root / NORMALIZED / name
        if file_hash(p) != manifest["output_sha256"][name]:
            raise ValueError(f"Normalized inventory digest mismatch: {name}")
        rows[name] = jsonl(p)
    scopes = defaultdict(list)
    for var in rows["model_variants.jsonl"]:
        if var.get("document_id"):
            scopes[var["document_id"]].append({k: var[k] for k in SUBJECT_FIELDS})
    eligible, seen = {}, set()
    ambiguous = 0
    for doc in rows["documents.jsonl"]:
        identifier = doc["doc_id"]
        if identifier in seen:
            raise ValueError("Duplicate normalized document identity")
        seen.add(identifier)
        if doc["disclosure_tier"] not in TIERS or not doc.get("url"):
            continue
        scope = sorted(scopes[identifier], key=lambda x: x["variant_id"])
        if len({r["release_unit_id"] for r in scope}) != 1:
            ambiguous += 1
            continue
        key = digest([[doc.get(k) for k in SOURCE_FIELDS], scope])
        eligible[identifier] = (doc, scope, key)
    return manifest, eligible, ambiguous


def _prior(root, taxonomy_hash):
    result = {k: [] for k in DATASETS}
    if root is None:
        return {}, {}, result
    manifest = _json(root / BASE_PATH)
    normalized, docs, _ = _inventory(root, require_catalog=False)
    if manifest["catalog_sha256"] != normalized["catalog_sha256"]:
        raise ValueError("Previous normalized and extraction snapshots do not align")
    result = read_cohort(root, manifest)
    if manifest["taxonomy_sha256"] != taxonomy_hash:
        # Old explicit claims depended on a different reviewed vocabulary.
        return {}, {}, {k: [] for k in DATASETS}
    days = {}
    for row in manifest["documents"]:
        identifier = row["doc_id"]
        if identifier in days:
            raise ValueError("Duplicate previous ledger document")
        days[identifier] = row
    return days, docs, result


def _immutable(doc, prior):
    """Only individually pinned sources can skip periodic revalidation."""
    arxiv = str(doc.get("arxiv_id") or "")
    if re.fullmatch(r"\d{4}\.\d{4,5}v[1-9]\d*", arxiv):
        return prior.get("source_kind") in {"arxiv_html", "arxiv_pdf"}
    if arxiv:
        return False
    return bool(doc.get("archive_path") and prior.get("source_kind") == "archived_pdf"
                and SHA.fullmatch(str(doc.get("content_sha256") or ""))
                and doc["content_sha256"] == prior.get("source_sha256"))


def _iso(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return date.min


def _ordered(inventory, previous, prev_docs, today, interval):
    retained = {}
    due = []
    for identifier, (doc, _scope, fingerprint) in inventory.items():
        old = previous.get(identifier, {})
        metadata_unchanged = identifier in prev_docs and fingerprint == prev_docs[identifier][2]
        current = old if metadata_unchanged else {}
        if current and current.get("last_attempt_on") and _iso(current["last_attempt_on"]) > today:
            raise ValueError("Prior extraction cannot be carried backward in time")
        if current:
            retained[identifier] = current
        last = _iso(current.get("last_attempt_on"))
        complete = current.get("extraction") == "complete"
        if (not complete or current.get("vocabulary_rescan_required") is True
                or current.get("last_check_status") == "parse_failed"
                or (not _immutable(doc, current) and today - last >= interval)):
            # Untouched entries first; a retry never blocks every subsequent document.
            due.append((last, complete, identifier))
    return retained, [x[2] for x in sorted(due)]


def _admit_rows(rows, kept, concepts):
    """Reapply cross-document gates, retaining only referenced evidence."""
    for bucket in DATASETS:
        rows[bucket] = distinct(row for row in rows[bucket] if row["doc_id"] in kept or bucket == "rejected")
    merged, semantic = reconcile_document_facts(rows["facts"], rows["evidence"], concepts)
    rows["facts"], rows["experiments"], conflicts = reconcile_conflicts(merged, rows["experiments"])
    refs = {ref for bucket in ("facts", "experiments", "candidates") for row in rows[bucket]
            for ref in row["evidence_ids"]}
    rows["evidence"] = [r for r in rows["evidence"] if r["evidence_id"] in refs]
    rows["rejected"] = distinct(rows["rejected"] + semantic + conflicts)


def run_incremental(
    work: Path, source_root: Path, previous: Path | None, *, as_of: str, max_docs: int,
    max_cost_usd: str | None, dry_run: bool, revalidate_days: int = 7,
    parse_fn=parse_document, extract_fn=extract_document, extractor_factory=Extractor,
) -> dict:
    """Plan or process at most max_docs source checks; only changed bytes invoke extraction.

    Previous complete records remain attached to their exact source digest after a
    failed fetch, but are not carried over a metadata, binding, or byte change.
    Cache and source paths live in source_root, never in the staged warm export.
    """
    today = date.fromisoformat(as_of)
    if today.isoformat() != as_of or type(max_docs) is not int or not 1 <= max_docs <= 500:
        raise ValueError("Use an exact date and 1–500 document checks")
    if type(revalidate_days) is not int or not 1 <= revalidate_days <= 365:
        raise ValueError("Revalidation interval must be 1–365 days")
    work, source_root = Path(work).resolve(), Path(source_root).resolve()
    if previous is not None and work == Path(previous).resolve():
        raise ValueError("Previous state cannot be overwritten in place")
    manifest, inventory, ambiguous = _inventory(work)
    taxonomy = load_taxonomy(work / TAXONOMY)
    t_hash = digest(taxonomy)
    previous = Path(previous) if previous is not None else None
    history, old_docs, old_rows = _prior(previous, t_hash)
    last = _json(previous / BASE_PATH) if previous else {}
    prior_done = {row["doc_id"] for row in last.get("documents", []) if row.get("extraction") == "complete"}
    retained, due = _ordered(inventory, history, old_docs, today, timedelta(days=revalidate_days))
    candidates = due[:max_docs]
    budget = Budget(0 if dry_run else max_cost_usd)
    stats = {
        "mode": "dry-run" if dry_run else "live",
        "eligible": len(inventory), "ambiguous_scope_skipped": ambiguous, "due": len(due),
        "selected": len(candidates), "deferred": len(due) - len(candidates),
        "scanned": 0, "reused": 0, "extracted": 0, "failed": 0, "provider_deferred": 0,
        "invalidated": len(prior_done - retained.keys()),
        "selected_doc_ids": candidates,
    }
    if dry_run:
        return {**stats, **budget.receipt(), "counts": {k: len(v) for k, v in old_rows.items()}}
    metrics = Counter()
    ledger = {did: dict(r) for did, r in retained.items()}
    preserved = {did for did, row in ledger.items() if row.get("extraction") == "complete"}
    # Keep durable, redacted quarantine records from the same active inventory.
    rows = {key: [] for key in DATASETS}
    touched = set()
    extractor = None
    provider_blocked = False
    for did in candidates:
        doc, scope, fingerprint = inventory[did]
        prior = ledger.get(did, {})
        stats["scanned"] += 1
        try:
            parsed = parse_fn(source_root, doc, offline=False)
            source_sha = parsed.get("source_sha256")
            earlier_source = SOURCE_PRIORITY.get(prior.get("source_kind"))
            current_source = SOURCE_PRIORITY.get(parsed.get("source_kind"))
            if (did in preserved and earlier_source is not None and current_source is not None
                    and current_source > earlier_source):
                raise ParserError("preferred verified source was unavailable")
            if not SHA.fullmatch(str(source_sha or "")) or not parsed.get("sections"):
                raise ParserError("incomplete source")
        except (ParserError, OSError, ValueError):
            stats["failed"] += 1
            # Preserve old attested evidence if only revalidation failed.
            ledger[did] = {**({"doc_id": did, "parser": "failed", "extraction": "not_attempted"} | prior),
                           "last_attempt_on": as_of, "last_check_status": "parse_failed",
                           "source_fingerprint": fingerprint}
            rows["rejected"].append({"doc_id": did, "collection": "document", "code": "parse_failed"})
            continue
        seen = parsed["source_sha256"]
        same_verified_source = (did in preserved and prior.get("source_sha256") == seen
                                and prior.get("parser_version") == parsed["parser_version"])
        if same_verified_source and prior.get("vocabulary_rescan_required") is not True:
            ledger[did] = {**prior, "last_attempt_on": as_of, "last_check_status": "unchanged",
                           "source_fingerprint": fingerprint}
            stats["reused"] += 1
            continue
        if did in preserved and not same_verified_source:
            stats["invalidated"] += 1
            preserved.discard(did)
            touched.add(did)
        entry = {
            "doc_id": did, "parser": "parsed", "parser_version": parsed["parser_version"],
            "source_sha256": seen, "source_kind": parsed.get("source_kind"),
            "last_attempt_on": as_of, "source_fingerprint": fingerprint,
            "sections": len(parsed["sections"]),
        }
        if extractor is None:
            config = Config.from_env(require_key=True)
            extractor = extractor_factory(source_root, config, budget)
        if provider_blocked:
            stats["provider_deferred"] += 1
            checked, receipt, failure = {}, {}, "deferred_after_provider_failure"
        else:
            checked, receipt, failure = extract_fn(extractor, parsed, scope, taxonomy)
        metrics.update(receipt)
        if failure:
            stats["failed"] += 1
            failure_code = ("budget_exhausted" if str(failure).startswith("budget")
                            else "extraction_incomplete")
            if same_verified_source:
                # Previously verified evidence remains valid, but still needs a new-vocabulary scan.
                ledger[did] = {**prior, "last_attempt_on": as_of, "last_check_status": failure_code,
                               "source_fingerprint": fingerprint}
            else:
                ledger[did] = {**entry, "extraction": failure_code, "last_check_status": failure_code}
            rows["rejected"].append({"doc_id": did, "collection": "document", "code": failure_code})
            # Still observe selected source revisions. Never retry charged requests
            # after a failed provider or exhausted budget within the same run.
            provider_blocked = True
            continue
        stats["extracted"] += 1
        preserved.discard(did)
        touched.add(did)
        ledger[did] = {**entry, "extraction": "complete", "first_observed_on": as_of,
                       "last_check_status": "extracted"}
        for key in DATASETS:
            rows[key].extend(checked[key])
    for key in DATASETS:
        rows[key].extend(
            row for row in old_rows[key]
            if row["doc_id"] in (preserved if key != "rejected" else set(inventory) - touched)
        )
    complete = {did for did, row in ledger.items() if row.get("extraction") == "complete"}
    _admit_rows(rows, complete, taxonomy["concepts"])
    hashes = {}
    counts = {key: len(value) for key, value in rows.items()}
    for key, filename in DATASETS.items():
        content = "".join(canonical(row) + "\n" for row in rows[key])
        write_text(work / filename, content)
        hashes[filename] = sha256(content.encode()).hexdigest()
    run = {**stats, **budget.receipt(), "counts": counts, "retained_completed": len(complete),
           "state_changed": bool(stats["scanned"] or stats["invalidated"]
                                 or manifest["catalog_sha256"] != last.get("catalog_sha256")
                                 or t_hash != last.get("taxonomy_sha256"))}
    atomic_json(work / BASE_PATH, {
        **budget.receipt(), "catalog_sha256": manifest["catalog_sha256"], "taxonomy_sha256": t_hash,
        "documents": [ledger[did] for did in sorted(ledger)], "counts": counts,
        "as_of": as_of, "quality": dict(metrics), "output_sha256": hashes, "incremental": stats,
    })
    return run
