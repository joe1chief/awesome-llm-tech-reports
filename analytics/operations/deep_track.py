"""Plan or stage the daily Deep Track without changing the production checkout."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import os
import subprocess
from tempfile import TemporaryDirectory

from analytics.evaluation.backtest_prediction import capture, load_snapshot
from analytics.extraction.taxonomy import load_taxonomy, taxonomy_digest
from analytics.graph.build_graph import build_graph
from analytics.normalization.build_release_units import CATALOG, OUT, ROOT, outputs
from analytics.operations.incremental import run_incremental
from analytics.operations.state import (
    ACTIVE, COMMIT, NORMALIZED, active_workspace, build_pointer, current_files, exact_date, install, read, verified,
)
from analytics.prediction.build_phase3 import assert_layer_boundaries, json_text
from analytics.prediction.gap_detectors import detect_gaps
from analytics.prediction.hypothesis_generator import generate_hypotheses
from analytics.prediction.inputs import file_hash, jsonl, prepared_inputs
from analytics.publish_atlas import DEST, build_atlas
from analytics.statistics.build_stats import build_stats

SNAPSHOT_FILES = ("manifest.json", "bundle.json", "backtest_input.json")
DELTA = "delta.json"


def commit(root):
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


def delta_paths(day):
    return set(current_files().values()) | {str(ACTIVE), str(DEST)} | {
        f"data/snapshots/{day}/{name}" for name in SNAPSHOT_FILES
    }


def stage_snapshot(work, as_of, *, captured_at):
    graph = build_graph(work, as_of)
    evidence = jsonl(work / "data/extracted/evidence.jsonl")
    units = {r["release_unit_id"] for r in jsonl(work / "data/normalized/release_units.jsonl")}
    concepts = load_taxonomy(work / "data/taxonomy/seed_taxonomy.yaml")["concepts"]
    assert_layer_boundaries(graph, evidence, units)
    gaps = detect_gaps(graph["layer1"], graph["layer2"], as_of=as_of)
    values = {
        "data/graph/cooccurrence.json": graph["layer1"],
        "data/graph/technical_kg.json": graph["layer2"],
        "data/graph/gap_diagnostics.json": gaps,
        "data/graph/statistics.json": build_stats(work, layer2=graph["layer2"], as_of=as_of),
        "data/hypotheses/latest.json": generate_hypotheses(work, gaps, concepts, evidence, units, as_of=as_of),
    }
    for path, value in values.items():
        install(work, path, json_text(value).encode())
    snap = f"data/snapshots/{as_of}"
    ledger = work / "data/extracted/manifest.json"
    meta = {
        "schema_version": 1, "snapshot_date": as_of,
        "cutoff_exclusive_utc": (date.fromisoformat(as_of) + timedelta(days=1)).isoformat() + "T00:00:00Z",
        "availability_basis": "prospective_first_observation; descriptive release month is not an observation date",
        "input_receipts": [{"kind": "deep_track", "manifest_sha256": file_hash(ledger), "observed_at": captured_at}],
        "input_sha256": graph["input_sha256"], "coverage": graph["coverage"],
        "output_sha256": {path: file_hash(work / path) for path in values},
    }
    install(work, f"{snap}/manifest.json", json_text(meta).encode())
    install(work, f"{snap}/bundle.json", json_text({"schema_version": 1, "snapshot_date": as_of,
                                                   "artifacts": values}).encode())
    capture(work / snap, work, captured_at=captured_at)
    atlas = build_atlas(work, prepared=True)
    install(work, DEST, json_text(atlas).encode())
    return meta


def make_delta(work, output, as_of, base):
    if output.exists() and any(output.iterdir()):
        raise ValueError("Deep staging directory must be empty")
    for src, dest in current_files().items():
        install(output, dest, (work / src).read_bytes())
    for name in SNAPSHOT_FILES:
        path = f"data/snapshots/{as_of}/{name}"
        install(output, path, (work / path).read_bytes())
    install(output, DEST, (work / DEST).read_bytes())
    install(output, ACTIVE, json_text(build_pointer(output, as_of)).encode())
    digests = {p: file_hash(output / p) for p in sorted(delta_paths(as_of))}
    install(output, DELTA, json_text({"schema": 1, "base": base, "as_of": as_of, "files": digests}).encode())


def apply_delta(root, delta):
    meta = read(delta / DELTA)
    day = exact_date(meta["as_of"])
    files = meta["files"]
    if (meta["schema"] != 1 or not COMMIT.fullmatch(meta["base"]) or commit(root) != meta["base"]
            or set(files) != delta_paths(day)):
        raise ValueError("Deep delta does not match checkout or the publication allowlist")
    current = root / ACTIVE
    if current.exists() and read(current)["as_of"] >= day:
        raise ValueError("Deep snapshot is not newer than the active release")
    if (root / "data/snapshots" / day).exists():
        raise ValueError("Cannot rewrite a dated snapshot")
    # Check the whole payload before writing even one tracked file.
    checked = {path: verified(delta, path, digest) for path, digest in files.items()}
    load_snapshot(delta / "data/snapshots" / day)
    with active_workspace(delta, templates_root=root) as (work, pointer):
        if pointer["as_of"] != day:
            raise ValueError("Delta and active snapshot dates differ")
        expected = json_text(build_atlas(work, prepared=True)).encode()
        if expected != checked[str(DEST)]:
            raise ValueError("Atlas does not reproduce from the sealed Deep bundle")
    for path, raw in checked.items():
        if path != str(ACTIVE):
            install(root, path, raw)
    install(root, ACTIVE, checked[str(ACTIVE)])
    return meta


def run(root, *, as_of, dry_run, max_docs, max_cost_usd, output, reviewed_migration=False):
    exact_date(as_of)
    if not 1 <= max_docs <= 100:
        raise ValueError("max_docs must be between 1 and 100")
    current = root / ACTIVE
    if not dry_run and ((root / "data/snapshots" / as_of).exists()
                        or current.exists() and read(current)["as_of"] >= as_of):
        raise ValueError("A snapshot already exists at or after this cutoff; no API calls issued")
    if not dry_run and as_of != datetime.now(timezone.utc).date().isoformat():
        raise ValueError("Live observations must use the current UTC day")
    if not dry_run and (not output or output.exists() and any(output.iterdir())):
        raise ValueError("Live mode needs an empty staging destination before any API call")
    if reviewed_migration and max_docs > 5:
        raise ValueError("The reviewed migration pilot permits at most five document checks")
    with ExitStack() as stack:
        cache = root / ".cache"
        cache.mkdir(exist_ok=True)
        work = Path(stack.enter_context(TemporaryDirectory(prefix="deep-work-", dir=cache)))
        migration_receipt = None
        if reviewed_migration:
            from analytics.operations.taxonomy_migration_preview import preview

            prior_dir = Path(stack.enter_context(TemporaryDirectory(prefix="deep-migration-", dir=cache)))
            previous = prior_dir / "reviewed"
            migration_receipt = preview(root, previous, as_of)
        elif current.is_file():
            previous, _ = stack.enter_context(active_workspace(root))
        else:
            # Phase 2–3 baseline is admitted unchanged; it is not a Phase 5 historical replay.
            previous, _ = stack.enter_context(prepared_inputs(root, as_of=as_of))
        old_extraction = read(previous / "data/extracted/manifest.json")
        active_seed = load_taxonomy(root / "data/taxonomy/seed_taxonomy.yaml")
        if (not dry_run and any(row.get("extraction") == "complete" for row in old_extraction["documents"])
                and old_extraction["taxonomy_sha256"] != taxonomy_digest(active_seed)):
            raise ValueError("Seed taxonomy changed; stage an explicit cohort migration before live Deep Track")
        fresh, _ = outputs(root)
        for name in NORMALIZED:
            install(work, OUT / name, fresh[OUT / name].encode())
        for path in (str(CATALOG), "data/taxonomy/seed_taxonomy.yaml", "configs/observatory-atlas-briefs.json"):
            install(work, path, (root / path).read_bytes())
        base = commit(root)
        receipt = run_incremental(work, root, previous, as_of=as_of, max_docs=max_docs,
                                  max_cost_usd=max_cost_usd, dry_run=dry_run)
        if migration_receipt:
            receipt["migrated_facts"] = migration_receipt["after"]["facts"]
            receipt["migration_quarantined"] = migration_receipt["after"]["rejected"]
            receipt["migration_source_taxonomy"] = migration_receipt["source_taxonomy_sha256"]
            receipt["migration_target_taxonomy"] = migration_receipt["target_taxonomy_sha256"]
        if dry_run:
            # Exercise pinned graph/atlas integrity without live reads or producing a fake observation.
            atlas = build_atlas(root)
            receipt["validated_snapshot"] = atlas["metadata"]["as_of"]
            receipt["graph_edges_checked"] = len(atlas["technical_kg"]["edges"])
            return receipt
        if migration_receipt:
            # Do not stage a replacement snapshot from migration-only or failed extraction.
            if not receipt.get("extracted"):
                return {**receipt, "published_stage": False}
            manifest = work / "data/extracted/manifest.json"
            install(work, manifest.relative_to(work), json_text({
                **read(manifest), "reviewed_vocabulary_migration": migration_receipt,
            }).encode())
        if not receipt.get("state_changed"):
            return {**receipt, "published_stage": False}
        stamp = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        if stamp[:10] != as_of:
            raise ValueError("Run crossed the UTC cutoff; no artifact is eligible for publication")
        stage_snapshot(work, as_of, captured_at=stamp)
        make_delta(work, output, as_of, base)
        return {**receipt, "published_stage": True}


def summary(receipt):
    counts = receipt.get("counts", {})
    fields = {k: receipt[k] for k in ("mode", "eligible", "due", "selected", "scanned", "reused", "extracted", "failed", "deferred",
              "validated_snapshot", "graph_edges_checked", "migrated_facts", "migration_quarantined", "api_calls", "input_tokens", "output_tokens",
              "estimated_billed_usd", "unreported_usage_reserve_usd", "published_stage") if k in receipt}
    budget = receipt.get("budget", {})
    for k in ("api_calls", "input_tokens", "output_tokens", "estimated_billed_usd", "unreported_usage_reserve_usd"):
        if k not in fields and k in budget:
            fields[k] = budget[k]
    fields["quarantined"] = counts.get("rejected", 0)
    note = "".join(f"- {k}: {v}\n" for k, v in fields.items())
    if fields["quarantined"]:
        note += "\n⚠ Quarantine entries require human review. Dry-run counts describe the existing ledger.\n"
    return "### Deep Track\n\n" + note


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", default=datetime.now(timezone.utc).date().isoformat())
    parser.add_argument("--max-docs", type=int, default=5)
    parser.add_argument("--max-cost-usd")
    parser.add_argument("--no-cost-cap", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--reviewed-taxonomy-migration", action="store_true",
                        help="Rebuild the exact audited legacy migration before a bounded manual pilot")
    parser.add_argument("--apply-delta", type=Path)
    args = parser.parse_args()
    if args.apply_delta:
        meta = apply_delta(ROOT, args.apply_delta.resolve())
        print("\n".join(meta["files"]))
        return
    if args.live and (args.dry_run or bool(args.max_cost_usd) == bool(args.no_cost_cap)):
        parser.error("Live mode requires exactly one explicit cost policy and cannot be combined with dry-run.")
    if args.live and (not args.output or args.output.exists() and any(args.output.iterdir())):
        parser.error("Live mode needs an empty staging destination.")
    if args.max_cost_usd:
        try:
            cap = Decimal(args.max_cost_usd)
            if not cap.is_finite() or cap < 0:
                raise ValueError
        except (ArithmeticError, ValueError):
            parser.error("Cost cap must be finite and non-negative.")
    receipt = run(ROOT, as_of=args.as_of, dry_run=not args.live, max_docs=args.max_docs,
                  max_cost_usd=args.max_cost_usd, output=args.output,
                  reviewed_migration=args.reviewed_taxonomy_migration)
    report = summary(receipt)
    print(report, end="")
    if filename := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(filename).open("a", encoding="utf-8") as out:
            out.write(report)
    if filename := os.environ.get("GITHUB_OUTPUT"):
        with Path(filename).open("a", encoding="utf-8") as out:
            out.write(f"staged={'true' if receipt.get('published_stage') else 'false'}\n")


if __name__ == "__main__":
    main()
