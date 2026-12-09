"""Audit Git changes or export and explicitly publish a sealed research dataset."""

from __future__ import annotations

import argparse
from datetime import date
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import zipfile

from analytics.prediction.build_phase3 import json_text


ROOT = Path(__file__).resolve().parents[2]
ATLAS = Path("docs/observatory/atlas/data.json")
SNAPSHOTS = Path("data/snapshots")
ARCHIVE = "observatory-dataset.zip"
MANIFEST = "manifest.json"
DATASET_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}/[A-Za-z0-9][A-Za-z0-9._-]{0,95}")
GIT_TAG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}")
FILES = {
    "README.md",
    "release_units.parquet",
    "model_variants.parquet",
    "documents.parquet",
    "facts.parquet",
    "evidence.parquet",
    "experiments.parquet",
    "snapshot_artifacts.parquet",
}
COLD_EXTENSIONS = (".pdf", ".duckdb", ".duckdb.wal", ".parquet", ".sqlite", ".sqlite3", ".sqlite-shm",
                   ".sqlite-wal", ".env")
HOT_DATA_DIRS = {"normalized", "taxonomy", "extracted", "graph", "hypotheses", "quarantine", "snapshots"}
HOT_DATA_LIMIT = 2 * 1024 * 1024


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def file_digest(path: Path) -> str:
    with path.open("rb") as handle:
        h = sha256()
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            h.update(chunk)
        return h.hexdigest()


def cold_path(path: str) -> bool:
    parts = PurePosixPath(path.casefold()).parts
    return bool(parts and (
        any(part in {".cache", "parsed_docs"} for part in parts)
        or parts[-1] == ".env" or parts[-1].startswith(".env.")
        or parts[-1].endswith(COLD_EXTENSIONS)
    ))


def _git(root: Path, *args: str) -> bytes:
    return subprocess.check_output(["git", "-C", str(root), *args], stderr=subprocess.PIPE)


def audit(root: Path, base: str, *, staged: bool = False) -> list[str]:
    """Existing assets are grandfathered, not new or modified copies or secrets."""
    # Resolve revision as data, not a Git flag; compare against the index or HEAD,
    # with no rename detection so a moved raw asset is still a prohibited addition.
    base_commit = _git(root, "rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}").decode().strip()
    end = ("--cached", base_commit) if staged else (base_commit, "HEAD")
    paths = _git(root, "diff", "-z", "--name-only", "--no-renames", "--diff-filter=AMT", *end, "--")
    messages = []
    for path in [os.fsdecode(p) for p in paths.split(b"\0") if p]:
        if cold_path(path):
            messages.append(f"Cold or secret artifact: {path}")
            continue
        parts = PurePosixPath(path).parts
        if len(parts) <= 2 or parts[0] != "data" or parts[1] not in HOT_DATA_DIRS:
            continue
        if PurePosixPath(path).suffix.casefold() not in {".json", ".jsonl", ".yaml", ".yml"}:
            messages.append(f"Non-structured hot data: {path}")
            continue
        object_name = f":{path}" if staged else f"HEAD:{path}"
        size = int(_git(root, "cat-file", "-s", object_name))
        if size > HOT_DATA_LIMIT:
            messages.append(f"Hot data exceeds {HOT_DATA_LIMIT} bytes: {path}")
    return messages


def as_day(value: str) -> date:
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError("Expected YYYY-MM-DD")
    return day


def _snapshot_rows(root: Path, first: date | None, last: date | None) -> tuple[list[dict], list[dict]]:
    rows, receipts = [], []
    for folder in sorted((root / SNAPSHOTS).iterdir()):
        if not folder.is_dir() or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", folder.name):
            continue
        if folder.is_symlink():
            raise ValueError(f"Snapshot cannot be a symlink: {folder.name}")
        day = as_day(folder.name)
        if (first and day < first) or (last and day > last):
            continue
        manifest_path, bundle_path = folder / "manifest.json", folder / "bundle.json"
        manifest = read_json(manifest_path)
        bundle_path_payload = read_json(bundle_path) if bundle_path.is_file() else None
        if bundle_path_payload is None:
            # Minimal snapshots may use individual JSON + manifest rather than a
            # redundant full copy; only read the exact Phase 3 registered logical artifacts.
            candidates = {
                "data/graph/cooccurrence.json", "data/graph/technical_kg.json",
                "data/graph/gap_diagnostics.json", "data/graph/statistics.json",
                "data/hypotheses/latest.json",
            }
            if set(manifest.get("output_sha256", {})) != candidates:
                raise ValueError(f"Unexpected snapshot artifact allowlist at {day}")
            bundle_path_payload = {
                "snapshot_date": folder.name,
                "artifacts": {key: read_json(folder / PurePosixPath(key).name) for key in sorted(candidates)},
            }
        bundle = bundle_path_payload
        if manifest.get("snapshot_date") != folder.name or bundle.get("snapshot_date") != folder.name:
            raise ValueError(f"Mismatched snapshot date at {day}")
        artifact_names = set(manifest.get("output_sha256", {}))
        expected = {
            "data/graph/cooccurrence.json", "data/graph/technical_kg.json",
            "data/graph/gap_diagnostics.json", "data/graph/statistics.json", "data/hypotheses/latest.json",
        }
        if artifact_names != expected or artifact_names != set(bundle.get("artifacts", {})):
            raise ValueError(f"Snapshot dataset incomplete at {day}")
        manifest_hash = file_digest(manifest_path)
        for name, value in sorted(bundle["artifacts"].items()):
            artifact = json_text(value)
            fingerprint = digest(artifact.encode())
            if fingerprint != manifest["output_sha256"][name]:
                raise ValueError(f"Snapshot hash mismatch: {day} {name}")
            rows.append({
                "snapshot_date": folder.name,
                "cutoff_exclusive_utc": manifest.get("cutoff_exclusive_utc"),
                "artifact": name,
                "artifact_sha256": fingerprint,
                "manifest_sha256": manifest_hash,
                "artifact_json": artifact,
            })
        receipts.append({
            "snapshot_date": folder.name,
            "manifest_sha256": manifest_hash,
            "cutoff_exclusive_utc": manifest.get("cutoff_exclusive_utc"),
        })
    return rows, receipts


def _sealed_current(root: Path) -> dict:
    # Rebuild the public evidence bundle instead of exporting arbitrary files or
    # trusting stale, hand-edited phase outputs.
    from analytics.publish_atlas import build_atlas

    data = build_atlas(root)
    if (root / ATLAS).read_bytes() != json_text(data).encode():
        raise ValueError("Atlas artifact is stale or modified; rebuild it before cold export")
    return data


def _parquet(path: Path, rows: list[dict], empty_schema=None, overrides=None):
    import polars as pl

    if rows:
        table = pl.from_dicts(rows, infer_schema_length=None, schema_overrides=overrides)
    else:
        table = pl.DataFrame(schema=empty_schema or {})
    table.write_parquet(path, compression="zstd", statistics=True)


def _dataset_card(counts: dict, first: date | None, last: date | None) -> str:
    files = [item for item in sorted(FILES) if item.endswith(".parquet")]
    config = "\n".join(f"  - config_name: {item.removesuffix('.parquet')}\n"
                       f"    data_files: {item}" for item in files)
    summary = "\n".join(f"- `{k}`: {v}" for k, v in counts.items())
    return f"""---
configs:
{config}
---

# Technical Observatory: structured evidence dataset

A versioned export of the public Phase 3 evidence atlas. It contains normalized release units,
variants, source document metadata, checked quote evidence, observed facts and experiments,
and historical graph artifacts. It does not contain original PDFs, full parsed text, or secrets.
The dataset does not change the upstream license or reuse conditions of quoted documents.
Evidence preserves page numbers and string anchors in separate fields. Experiment conditions are
serialized in `conditions_json` to preserve the original keys across dataset versions.

## Scope and limits

Historic snapshot filter: {first or 'unbounded'} through {last or 'unbounded'}, inclusive.
The date records when evidence was observed in this project, not necessarily when facts first
became public. Release units are not checkpoints; missing evidence is not a negative outcome.
Hypothesis and gap artifact rows are candidates; they cannot be used as evidence-backed facts.

{summary}

Use `manifest.json` for file SHA-256 digests, source snapshot identifiers, and coverage.
"""


def export(root: Path, out: Path, *, first: date | None = None, last: date | None = None):
    import polars as pl

    if out.exists() or out.is_symlink():
        raise ValueError("Export must target a new directory; existing bundles are not overwritten")
    if first and last and first > last:
        raise ValueError("Invalid snapshot date window")
    root, out = root.resolve(), out.resolve()
    if out.is_relative_to(root) and not out.is_relative_to(root / ".cache"):
        raise ValueError("Keep cold exports outside Git or below .cache/")
    current = _sealed_current(root)
    snapshots, receipts = _snapshot_rows(root, first, last)
    if not snapshots:
        raise ValueError("No verified snapshots in that window; choose another window")
    units = {u["release_unit_id"] for u in current["units"]}
    evidence = {r["evidence_id"] for r in current["evidence"] if r.get("verified_in_source") is True}
    for row in current["facts"] + current["experiments"]:
        if not row.get("evidence_ids") or not set(row["evidence_ids"]) <= evidence or row["release_unit_id"] not in units:
            raise ValueError("Export encountered an unverified fact or experiment")

    # Preserve the locator union without allowing Parquet inference to erase its
    # type. Conditions are open-key JSON maps, not version-varying nested schemas.
    evidence_rows = []
    for row in current["evidence"]:
        copied = dict(row)
        location = copied.pop("page_or_anchor", None)
        copied["source_page"] = location if type(location) is int else None
        copied["source_anchor"] = location if isinstance(location, str) else None
        evidence_rows.append(copied)
    experiment_rows = []
    for row in current["experiments"]:
        copied = dict(row)
        copied["conditions_json"] = json_text(copied.pop("conditions", {})).strip()
        experiment_rows.append(copied)

    tables = {
        "release_units": (current["units"], {"release_unit_id": pl.String}),
        "model_variants": (current["variants"], {"variant_id": pl.String, "release_unit_id": pl.String}),
        "documents": (current["documents"], {"doc_id": pl.String}),
        "facts": (current["facts"], {"fact_id": pl.String, "release_unit_id": pl.String,
                                    "evidence_ids": pl.List(pl.String)}),
        "evidence": (evidence_rows, {"evidence_id": pl.String, "doc_id": pl.String,
                                     "verbatim_quote": pl.String, "source_page": pl.Int64,
                                     "source_anchor": pl.String}),
        "experiments": (experiment_rows, {"experiment_id": pl.String, "release_unit_id": pl.String,
                                          "evidence_ids": pl.List(pl.String), "conditions_json": pl.String}),
        "snapshot_artifacts": (snapshots, {"snapshot_date": pl.String, "artifact": pl.String}),
    }
    overrides = {
        "documents": {"published_date": pl.String, "fetched_date": pl.String, "arxiv_id": pl.String,
                      "content_sha256": pl.String, "archive_path": pl.String},
        "evidence": {"source_page": pl.Int64, "source_anchor": pl.String, "section_path": pl.List(pl.String)},
    }
    counts = {table: len(rows) for table, (rows, _) in tables.items()}
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent, prefix=".observatory-export-") as tmp:
        staged = Path(tmp) / "bundle"
        staged.mkdir()
        for table, (rows, empty_schema) in tables.items():
            _parquet(staged / f"{table}.parquet", rows, empty_schema, overrides.get(table))
        (staged / "README.md").write_text(_dataset_card(counts, first, last), encoding="utf-8")
        manifest = {
            "schema_version": 1,
            "source_snapshot": current["metadata"]["as_of"],
            "source_snapshot_sha256": current["metadata"]["snapshot_sha256"],
            "source_catalog_sha256": current["metadata"]["catalog_sha256"],
            "history": receipts,
            "counts": counts,
            "files": {name: file_digest(staged / name) for name in sorted(FILES)},
        }
        (staged / MANIFEST).write_text(json_text(manifest), encoding="utf-8")
        # Publish into a new directory, and preserve the source files untouched.
        # os.mkdir is an atomic no-overwrite claim on the output name.
        out.mkdir()
        try:
            for entry in staged.iterdir():
                entry.replace(out / entry.name)
        except OSError:
            shutil.rmtree(out)
            raise
    return manifest


def verify_bundle(bundle: Path) -> list[str]:
    if not bundle.is_dir() or bundle.is_symlink():
        raise ValueError("Expected an exported, non-symlink bundle")
    paths = list(bundle.iterdir())
    if {p.name for p in paths} != FILES | {MANIFEST} or any(not p.is_file() or p.is_symlink() for p in paths):
        raise ValueError("Bundle files must exactly match the structured dataset allowlist")
    manifest = read_json(bundle / MANIFEST)
    if manifest.get("schema_version") != 1 or set(manifest.get("files", ())) != FILES:
        raise ValueError("Invalid dataset manifest")
    for p in paths:
        if p.name != MANIFEST and file_digest(p) != manifest["files"][p.name]:
            raise ValueError(f"Dataset file hash mismatch: {p.name}")
        if p.suffix == ".parquet":
            with p.open("rb") as f:
                magic = f.read(4)
            if magic != b"PAR1":
                raise ValueError(f"Invalid Parquet: {p.name}")
    return sorted(FILES | {MANIFEST})


def _repo(repo: str) -> str:
    if not DATASET_ID.fullmatch(repo) or any(part in {".", ".."} or part.endswith(".git") for part in repo.split("/")):
        raise ValueError("Destination must be an explicit owner/name repository ID")
    return repo


def publish_hf(bundle: Path, repo: str):
    repo = _repo(repo)
    files = verify_bundle(bundle)
    token = os.getenv("HF_TOKEN")
    if not token:
        raise ValueError("Set HF_TOKEN for this explicit dataset publish")
    try:
        from huggingface_hub import HfApi
    except ImportError as exc:
        raise ValueError("Hugging Face publishing needs the optional huggingface_hub package") from exc
    try:
        with TemporaryDirectory(prefix="observatory-hf-") as tmp:
            staged = Path(tmp)
            for name in files:
                shutil.copyfile(bundle / name, staged / name)
            verify_bundle(staged)
            info = HfApi(endpoint="https://huggingface.co", token=token).upload_folder(
                folder_path=str(staged), repo_id=repo, repo_type="dataset", allow_patterns=files,
                commit_message="Publish verified Technical Observatory dataset",
            )
    except Exception:
        raise RuntimeError(f"Hugging Face dataset upload failed for {repo}; verify the repo and token scope") from None
    return getattr(info, "commit_url", None) or f"https://huggingface.co/datasets/{repo}"


def pack_bundle(bundle: Path, archive: Path):
    files = verify_bundle(bundle)
    with zipfile.ZipFile(archive, "x", compression=zipfile.ZIP_STORED) as output:
        for name in files:
            entry = zipfile.ZipInfo(name)
            entry.external_attr = 0o100644 << 16
            with output.open(entry, "w", force_zip64=True) as f, (bundle / name).open("rb") as original:
                shutil.copyfileobj(original, f)


def publish_github(bundle: Path, repo: str, tag: str):
    repo = _repo(repo)
    if not GIT_TAG.fullmatch(tag) or ".." in tag or tag.endswith(("/", ".")) or "//" in tag:
        raise ValueError("Expected an explicit existing release tag")
    if not os.getenv("GH_TOKEN") and not os.getenv("GITHUB_TOKEN"):
        raise ValueError("Set GH_TOKEN or GITHUB_TOKEN for this explicit release publish")
    gh = shutil.which("gh")
    if not gh:
        raise ValueError("GitHub publication needs the GitHub CLI (gh)")
    with TemporaryDirectory(prefix="observatory-release-") as tmp:
        archive = Path(tmp) / ARCHIVE
        pack_bundle(bundle, archive)
        # No clobber, implicit tag creation, release creation or target inference.
        env = {**os.environ, "GH_HOST": "github.com", "GH_PROMPT_DISABLED": "1"}
        result = subprocess.run(
            [gh, "release", "upload", tag, str(archive), "--repo", f"github.com/{repo}"],
            env=env, capture_output=True, check=False, text=True, timeout=180,
        )
        if result.returncode:
            raise RuntimeError(f"Release upload failed for {repo} at {tag}; verify that the release exists") from None
    return f"https://github.com/{repo}/releases/tag/{tag}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command", required=True)
    audit_cmd = commands.add_parser("audit", help="reject new Git additions of cold assets and secrets")
    audit_cmd.add_argument("--base", default="HEAD")
    audit_cmd.add_argument("--staged", action="store_true")
    export_cmd = commands.add_parser("export", help="build a local-only, immutable dataset bundle")
    export_cmd.add_argument("--output", type=Path, required=True)
    export_cmd.add_argument("--snapshot-from", type=as_day)
    export_cmd.add_argument("--snapshot-through", type=as_day)
    for name in ("publish-hf", "publish-github"):
        pub = commands.add_parser(name, help="explicit outward publication; no default destination")
        pub.add_argument("--bundle", type=Path, required=True)
        pub.add_argument("--repo", required=True)
        if name == "publish-github":
            pub.add_argument("--tag", required=True)
    args = parser.parse_args()
    try:
        if args.command == "audit":
            failures = audit(args.root, args.base, staged=args.staged)
            if failures:
                parser.exit(1, "\n".join(failures) + "\n")
            print("Cold storage audit passed")
        elif args.command == "export":
            m = export(args.root, args.output, first=args.snapshot_from, last=args.snapshot_through)
            print(json_text(m), end="")
        elif args.command == "publish-hf":
            print(publish_hf(args.bundle, args.repo))
        else:
            print(publish_github(args.bundle, args.repo, args.tag))
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
