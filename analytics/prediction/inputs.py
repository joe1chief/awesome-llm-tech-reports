"""Assemble Phase 3 from separately admitted Phase 2 cohorts without rewriting them."""

from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from analytics.extraction.taxonomy import SEED_PATH, sealed_taxonomy


BASE_PATH = Path("data/extracted/manifest.json")
SUPPLEMENT = Path("data/phase3_inputs/phase2-resume-48114757855")
BASE_OBSERVED_AT = "2026-12-08T17:08:12Z"
DATASETS = {
    "facts": "data/extracted/facts.jsonl",
    "evidence": "data/extracted/evidence.jsonl",
    "experiments": "data/extracted/experiments.jsonl",
    "candidates": "data/staging/candidate_concepts.jsonl",
    "rejected": "data/quarantine/rejected.jsonl",
}


def file_hash(path):
    return sha256(path.read_bytes()).hexdigest()


def jsonl(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def read_cohort(root, manifest):
    if set(DATASETS.values()) != set(manifest["output_sha256"]):
        raise ValueError("Unexpected Phase 2 file allowlist")
    results = {}
    eligible = {row["doc_id"] for row in manifest["documents"] if row.get("extraction") == "complete"}
    for label, name in DATASETS.items():
        if file_hash(root / name) != manifest["output_sha256"][name]:
            raise ValueError("Phase 2 digest mismatch: " + name)
        rows = jsonl(root / name)
        if len(rows) != manifest["counts"][label]:
            raise ValueError("Phase 2 count mismatch: " + name)
        if label in {"evidence", "facts", "experiments", "candidates"} and any(
            row.get("doc_id") not in eligible for row in rows
        ):
            raise ValueError("Admitted record points to an incomplete document")
        results[label] = rows
    return results


def canonical_line(row):
    return json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"


@contextmanager
def prepared_inputs(root: Path, *, as_of: str, include_resume=True):
    prior_path = root / BASE_PATH
    prior = json.loads(prior_path.read_bytes())
    if as_of < BASE_OBSERVED_AT[:10]:
        raise ValueError("Cannot observe Phase 2 evidence before its recorded availability")
    prior_rows = read_cohort(root, prior)
    receipts = [{"kind": "original_phase2", "manifest_sha256": file_hash(prior_path), "observed_at": BASE_OBSERVED_AT}]
    if not include_resume:
        yield root, receipts
        return
    taxonomy, _ = sealed_taxonomy(root, prior)
    extra = root / SUPPLEMENT
    note = json.loads((extra / "receipt.json").read_bytes())
    if as_of < note["observed_at"][:10]:
        raise ValueError("Resume evidence is not available at this cutoff")
    for name in {*DATASETS.values(), str(BASE_PATH), "reports/phase2_extraction_report.md"}:
        if file_hash(extra / name) != note["files"].get(name):
            raise ValueError("Resume artifact receipt digest mismatch")
    resume = json.loads((extra / BASE_PATH).read_bytes())
    if resume["resumed_from_manifest_sha256"] != file_hash(prior_path) or any(
        resume[key] != prior[key] for key in ("catalog_sha256", "taxonomy_sha256", "model")
    ):
        raise ValueError("Resume does not bind to the same frozen prior pilot")
    pending = {row["doc_id"]:row for row in prior["documents"] if row.get("extraction") != "complete"}
    replacement = {row["doc_id"]:row for row in resume["documents"]}
    if set(pending) != set(replacement) or len(replacement) != len(resume["documents"]) or any(
        pending[did]["source_sha256"] != row["source_sha256"] for did,row in replacement.items()
    ):
        raise ValueError("Resume changed the frozen pending cohort or a parsed source")
    additions = read_cohort(extra, resume)
    receipts.append({"kind":"phase2_resume", **note, "manifest_sha256": file_hash(extra / BASE_PATH)})
    manifest = {**prior, "documents": [replacement.get(row["doc_id"],row) for row in prior["documents"]],
                "cohort_sources": receipts,
                "counts": {label:len(prior_rows[label])+len(additions[label]) for label in DATASETS}}
    cache = root / ".cache"
    cache.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="phase3-input-", dir=cache) as target:
        staged = Path(target)
        for name in ("data/normalized","data/taxonomy"):
            shutil.copytree(root / name, staged / name)
        shutil.copyfile(taxonomy, staged / SEED_PATH)
        digests = {}
        for label,name in DATASETS.items():
            path = staged / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("".join(canonical_line(row) for row in (prior_rows[label]+additions[label])))
            digests[name] = file_hash(path)
        manifest["output_sha256"] = digests
        (staged / BASE_PATH).write_text(canonical_line(manifest))
        yield staged, receipts
