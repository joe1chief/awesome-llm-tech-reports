"""Fast Track metadata projection: re-evaluate grouping only when catalog or overrides change."""
from hashlib import sha256

from analytics.normalization.build_release_units import CATALOG, OUT, OVERRIDES, ROOT, outputs
from analytics.operations.state import NORMALIZED, install, read

LIVE = OUT / "live"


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
                return {"changed": False, **data["counts"]}
    generated, snapshot = outputs(root)
    for name in NORMALIZED:
        install(root, LIVE / name, generated[OUT / name].encode())
    return {"changed": True, "release_units": len(snapshot.release_units),
            "model_variants": len(snapshot.model_variants), "documents": len(snapshot.documents)}


if __name__ == "__main__":
    print("Fast Track metadata:", project())
