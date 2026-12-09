"""Fast Track metadata projection: re-evaluate grouping only when catalog or overrides change."""
from hashlib import sha256
import json
from pathlib import Path

from analytics.normalization.build_release_units import CATALOG, OUT, OVERRIDES, ROOT, outputs
from analytics.operations.state import NORMALIZED, install, read

LIVE = OUT / "live"
PUBLIC_GROUPING = Path("docs/data/release-units.json")


def publish_grouping(root, catalog_hash, variants):
    """Only export release identity and role, never source text or draft verifications."""
    groups = {
        row["variant_id"]: [row["release_unit_id"], row["variant_role"]]
        for row in variants
    }
    payload = {"version": 1, "catalog_sha256": catalog_hash, "variants": groups}
    install(root, PUBLIC_GROUPING, (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode())


def live_variants(root):
    return (json.loads(line) for line in (root / LIVE / "model_variants.jsonl").read_text().splitlines())


def project(root=ROOT):
    manifest = root / LIVE / "manifest.json"
    catalog_hash = sha256((root / CATALOG).read_bytes()).hexdigest()
    config_hash = sha256((root / OVERRIDES).read_bytes()).hexdigest()
    if manifest.exists():
        data = read(manifest)
        if data["catalog_sha256"] == catalog_hash and data["overrides_sha256"] == config_hash:
            if all((root / LIVE / name).is_file() and
                   sha256((root / LIVE / name).read_bytes()).hexdigest() == data["output_sha256"].get(name)
                   for name in NORMALIZED if name != "manifest.json"):
                publish_grouping(root, catalog_hash, live_variants(root))
                return {"changed": False, **data["counts"]}
    generated, snapshot = outputs(root)
    for name in NORMALIZED:
        install(root, LIVE / name, generated[OUT / name].encode())
    publish_grouping(root, catalog_hash, live_variants(root))
    return {"changed": True, "release_units": len(snapshot.release_units),
            "model_variants": len(snapshot.model_variants), "documents": len(snapshot.documents)}


if __name__ == "__main__":
    print("Fast Track metadata:", project())
