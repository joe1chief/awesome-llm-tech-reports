"""Build the static Observatory atlas from a verified, internally consistent Phase 3 snapshot."""
from __future__ import annotations

import argparse
from contextlib import nullcontext
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
from tempfile import NamedTemporaryFile

from analytics.extraction.taxonomy import load_taxonomy
from analytics.normalization.institutions import PATH as INSTITUTIONS, indexes, load_institutions, publisher_reference
from analytics.operations.state import ACTIVE, active_workspace
from analytics.prediction.build_phase3 import assert_layer_boundaries, json_text
from analytics.prediction.inputs import BASE_PATH, DATASETS, file_hash, jsonl, prepared_inputs

ROOT = Path(__file__).resolve().parents[1]
DEST = Path("docs/observatory/atlas/data.json")
PHASE3 = {
    "cooccurrence": "data/graph/cooccurrence.json",
    "technical_kg": "data/graph/technical_kg.json",
    "statistics": "data/graph/statistics.json",
    "gap_diagnostics": "data/graph/gap_diagnostics.json",
    "hypotheses": "data/hypotheses/latest.json",
}
NORMALIZED = {
    "units": "data/normalized/release_units.jsonl",
    "variants": "data/normalized/model_variants.jsonl",
    "documents": "data/normalized/documents.jsonl",
}
TEMPLATES = Path("configs/observatory-atlas-briefs.json")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def build_atlas(root=ROOT, *, prepared=False):
    if not prepared and (root / ACTIVE).is_file():
        with active_workspace(root) as (work, _):
            return build_atlas(work, prepared=True)
    as_of = date.fromisoformat(read_json(root / PHASE3["cooccurrence"])["as_of"]).isoformat()
    manifest_path = root / "data/snapshots" / as_of / "manifest.json"
    manifest = read_json(manifest_path)
    if manifest["snapshot_date"] != as_of or not set(PHASE3.values()) <= manifest["output_sha256"].keys():
        raise ValueError("Phase 3 output manifest is incomplete")
    data = {}
    for key, path in PHASE3.items():
        if file_hash(root / path) != manifest["output_sha256"][path]:
            raise ValueError(f"Phase 3 output changed without a matching snapshot: {path}")
        data[key] = read_json(root / path)
    sources = nullcontext((root, [])) if prepared else prepared_inputs(root, as_of=as_of)
    with sources as (inputs, _):
        source_paths = {
            BASE_PATH.as_posix(), DATASETS["facts"], DATASETS["evidence"], DATASETS["experiments"],
            *NORMALIZED.values(), "data/normalized/manifest.json", "data/taxonomy/seed_taxonomy.yaml",
        }
        for path in source_paths:
            if file_hash(inputs / path) != manifest["input_sha256"].get(path):
                raise ValueError(f"Phase 3 input changed without a matching snapshot: {path}")
        for key, path in NORMALIZED.items():
            data[key] = jsonl(inputs / path)
        for key in ("facts", "experiments", "evidence"):
            data[key] = jsonl(inputs / DATASETS[key])
        data["taxonomy"] = load_taxonomy(inputs / "data/taxonomy/seed_taxonomy.yaml")["concepts"]
        normalized = read_json(inputs / "data/normalized/manifest.json")
    data["evidence"] = [e for e in data["evidence"] if e.get("verified_in_source") is True]
    # Expose only records whose full evidence chain is available in the atlas.
    refs = {e["evidence_id"] for e in data["evidence"]}
    for key in ("facts", "experiments"):
        data[key] = [row for row in data[key] if row.get("evidence_ids") and set(row["evidence_ids"]) <= refs]
    unit_ids = {u["release_unit_id"] for u in data["units"]}
    concept_ids = {c["concept_id"] for c in data["taxonomy"]}
    doc_ids = {d["doc_id"] for d in data["documents"]}
    assert_layer_boundaries({"layer1": data["cooccurrence"], "layer2": data["technical_kg"]}, data["evidence"], unit_ids)
    if any(e["doc_id"] not in doc_ids for e in data["evidence"]):
        raise ValueError("Evidence document does not resolve")
    for row in [*data["cooccurrence"]["nodes"], *data["gap_diagnostics"]["gaps"], *data["hypotheses"]["hypotheses"]]:
        if (not set(row.get("evidence_ids", ())) <= refs
                or not set(row.get("release_unit_ids", ())) <= unit_ids
                or not set(row.get("concept_ids", ())) <= concept_ids):
            raise ValueError("Invalid atlas evidence or subject reference")
    data["briefTemplates"] = read_json(root / TEMPLATES)
    data["metadata"] = {
        "schema_version": 1, "as_of": as_of, "snapshot_sha256": file_hash(manifest_path),
        "catalog_sha256": normalized["catalog_sha256"], "normalized_counts": normalized["counts"],
        "coverage": manifest["coverage"], "availability_basis": manifest["availability_basis"],
    }
    return data


def write_atlas(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=".atlas-", delete=False) as output:
        temporary = Path(output.name)
        output.write(payload)
    try:
        temporary.chmod(0o644)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def institution_display(root, atlas):
    aliases = indexes(load_institutions(root / INSTITUTIONS))
    publishers = {u["publisher"] for u in atlas["units"]}
    publishers.update(r["organization"] for r in atlas["statistics"]["disclosure_matrix"])
    return {
        "registry_sha256": sha256((root / INSTITUTIONS).read_bytes()).hexdigest(),
        "publishers": {name: publisher_reference(name, aliases) for name in sorted(publishers)},
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, default=ROOT / DEST)
    p.add_argument("--check", action="store_true")
    opts = p.parse_args()
    data = build_atlas()
    output = json_text(data)
    display = opts.output.with_name("institution-display.json")
    for path, content in ((opts.output, output), (display, json_text(institution_display(ROOT, data)))):
        current = path.read_bytes() if path.exists() else None
        if opts.check and current != content.encode():
            p.exit(1, f"{path.name} out of date. Run make atlas-build.\n")
        if not opts.check and current != content.encode():
            write_atlas(path, content)
    print(f"Atlas: {len(data['units'])} release units, {len(data['documents'])} source documents, "
          f"snapshot {data['metadata']['as_of']}; {len(output.encode()):,} bytes")


if __name__ == "__main__":
    main()
