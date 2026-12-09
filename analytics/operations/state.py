"""Sealed incremental homes keep the original Phase 1–3 pilot reproducible."""
from contextlib import contextmanager
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory

from analytics.prediction.inputs import BASE_PATH, DATASETS, file_hash

ACTIVE = Path("data/graph/deep/current.json")
SCHEMA = "phase5-deep-v1"
NORMALIZED = ("release_units.jsonl", "documents.jsonl", "model_variants.jsonl", "schema.json", "manifest.json")
ARTIFACTS = ("cooccurrence.json", "technical_kg.json", "gap_diagnostics.json", "statistics.json")
HEX = re.compile("[0-9a-f]{64}")
COMMIT = re.compile("[0-9a-f]{40}")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def current_files():
    result = {f"data/normalized/{name}": f"data/normalized/deep/{name}" for name in NORMALIZED}
    for name in [*DATASETS.values(), str(BASE_PATH)]:
        prefix, filename = name.rsplit("/", 1)
        result[name] = f"{prefix}/deep/{filename}"
    result.update({f"data/graph/{name}": f"data/graph/deep/{name}" for name in ARTIFACTS})
    result["data/hypotheses/latest.json"] = "data/hypotheses/deep/latest.json"
    result["data/taxonomy/seed_taxonomy.yaml"] = "data/graph/deep/taxonomy.yaml"
    return result


def exact_date(day):
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("Expected YYYY-MM-DD")
    return day


def install(root, path, data):
    from tempfile import NamedTemporaryFile

    dest = root / path
    root = root.resolve()
    if not dest.resolve().is_relative_to(root):
        raise ValueError("Output path escapes staging or repository")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.read_bytes() == data:
        return
    with NamedTemporaryFile(dir=dest.parent, delete=False) as stream:
        temp = Path(stream.name)
        stream.write(data)
    try:
        temp.chmod(0o644)
        temp.replace(dest)
    finally:
        temp.unlink(missing_ok=True)


def verified(root, path, digest):
    file = root / path
    if not HEX.fullmatch(digest) or not file.resolve().is_relative_to(root.resolve()) or not file.is_file():
        raise ValueError(f"Missing or invalid sealed file: {path}")
    raw = file.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError(f"Sealed file changed: {path}")
    return raw


@contextmanager
def active_workspace(root, *, templates_root=None):
    """Rehydrate the active snapshot into the unchanged Phase 1–4 input shape."""
    pointer = read(root / ACTIVE)
    day = exact_date(pointer["as_of"])
    source_files = current_files()
    source_files |= {f"data/snapshots/{day}/{name}": f"data/snapshots/{day}/{name}"
                     for name in ("manifest.json", "bundle.json")}
    if pointer["schema"] != SCHEMA or set(pointer["files"]) != set(source_files.values()):
        raise ValueError("Incomplete active Deep snapshot")
    cache = root / ".cache"
    cache.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="active-deep-", dir=cache) as tmp:
        work = Path(tmp)
        for path, sealed in source_files.items():
            install(work, path, verified(root, sealed, pointer["files"][sealed]))
        config = "configs/observatory-atlas-briefs.json"
        (work / config).parent.mkdir(exist_ok=True)
        shutil.copyfile((templates_root or root) / config, work / config)
        yield work, pointer


def build_pointer(root, day):
    paths = set(current_files().values()) | {
        f"data/snapshots/{day}/manifest.json", f"data/snapshots/{day}/bundle.json",
    }
    return {"schema": SCHEMA, "as_of": day, "files": {p: file_hash(root / p) for p in sorted(paths)}}
