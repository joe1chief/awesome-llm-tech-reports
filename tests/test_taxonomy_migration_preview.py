from pathlib import Path
import shutil
import subprocess

import pytest

from analytics.operations import taxonomy_migration_preview as migration
from analytics.operations.state import read
from analytics.prediction.inputs import DATASETS, file_hash, jsonl


ROOT = Path(__file__).resolve().parents[1]


def test_concept_mapping_requires_direct_quote_and_does_not_promote_generic_moe():
    assert migration.target_for("group_relative_policy_optimization", ["We use GRPO."]) == "grpo_group_relative_rl"
    assert migration.target_for("context_parallelism", ["We employ context\nparallelism."]) == "context_sequence_parallelism"
    assert migration.target_for("context_parallelism", ["We run training."]) is None
    assert migration.target_for("sparse_mixture_of_experts", ["We use sparse MoE."]) is None
    assert migration.target_for("multi_token_prediction", ["SomeMTPSuffix"]) is None


def test_pinned_preview_conserves_claims_and_keeps_existing_snapshot_untouched(monkeypatch):
    def no_network(*args, **kwargs):
        pytest.fail("offline migration attempted a network connection")

    monkeypatch.setattr("socket.socket.connect", no_network)
    monkeypatch.setattr("socket.create_connection", no_network)
    paths = [ROOT / p for p in ("data/extracted/manifest.json", *DATASETS.values(),
                                  "docs/observatory/atlas/data.json", migration.SEED)]
    original = {p: file_hash(p) for p in paths}
    before = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT)
    output = ROOT / ".cache" / "migration-pytest-output"
    if output.exists():
        pytest.fail("test output already exists")
    try:
        report = migration.preview(ROOT, output, "2026-12-11")
        assert report["api_calls"] == 0
        assert report["status"] == {"retained": 11, "quarantined": 4}
        assert len(report["decisions"]) == report["before"]["facts"] == 15
        assert report["after"] == {"facts": 11, "evidence": 13, "experiments": 3, "candidates": 0, "rejected": 4}
        assert report["graph_layer2_edges"] == 11
        assert {p: file_hash(p) for p in paths} == original
        assert subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT) == before
        assert all(row["concept_id"] != "fine_grained_moe" for row in jsonl(output / DATASETS["facts"]))
        assert {row["code"] for row in jsonl(output / DATASETS["rejected"])} == {"no_safe_vocabulary_mapping"}
        assert read(output / "receipt.json")["preview_only"]
        assert not (output / migration.ACTIVE).exists()
        sealed = file_hash(output / "receipt.json")
        with pytest.raises(ValueError, match="new directory"):
            migration.preview(ROOT, output, "2026-12-11")
        assert file_hash(output / "receipt.json") == sealed
    finally:
        if output.exists():
            shutil.rmtree(output)


def test_preview_refuses_unreviewed_taxonomy(monkeypatch):
    monkeypatch.setattr(migration, "TO", "0" * 64)
    output = ROOT / ".cache" / "reject-unreviewed-taxonomy"
    with pytest.raises(ValueError, match="Target vocabulary digest"):
        migration.preview(ROOT, output, "2026-12-11")
    assert not output.exists()


def test_deep_track_verified_migration_and_zero_success_stages_nothing(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from analytics.operations import deep_track

    day = datetime.now(timezone.utc).date().isoformat()
    real_incremental = deep_track.run_incremental
    monkeypatch.setenv("LLM_API_KEY", "mock-test-only")
    isolated = tmp_path / "delta"

    def parse_fails(*args, **kwargs):
        from analytics.extraction.parser import ParserError
        raise ParserError("fixture source unavailable")

    def wrapped(work, root, previous, **kwargs):
        manifest = read(previous / migration.BASE_PATH)
        assert manifest["taxonomy_sha256"] == migration.TO
        assert all(row["vocabulary_rescan_required"] for row in manifest["documents"])
        return real_incremental(work, root, previous, **kwargs, parse_fn=parse_fails)

    monkeypatch.setattr(deep_track, "run_incremental", wrapped)
    out = deep_track.run(ROOT, as_of=day, dry_run=False, max_docs=5,
                         max_cost_usd="0", output=isolated, reviewed_migration=True)
    assert (out["selected"], out["failed"], out["extracted"], out["migrated_facts"]) == (5, 5, 0, 11)
    assert out["api_calls"] == 0 and not out["published_stage"] and not isolated.exists()
    with pytest.raises(ValueError, match="at most five"):
        deep_track.run(ROOT, as_of=day, dry_run=True, max_docs=6,
                       max_cost_usd="0", output=None, reviewed_migration=True)


def test_deep_track_migration_seals_receipt_with_mocked_fresh_extraction(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    from analytics.operations import deep_track

    day = datetime.now(timezone.utc).date().isoformat()
    real_incremental = deep_track.run_incremental
    monkeypatch.setenv("LLM_API_KEY", "mock-test-only")

    def parse(_root, document, **_opts):
        return {"source_sha256": "a" * 64, "parser_version": "fixture", "source_kind": "publisher",
                "sections": [{"text": "Synthetic source used only to exercise the gate."}],
                "doc_id": document["doc_id"]}

    def mocked(*args):
        return {key: [] for key in DATASETS}, {}, None

    def wrapped(work, root, previous, **kwargs):
        return real_incremental(work, root, previous, **kwargs, parse_fn=parse, extract_fn=mocked,
                                extractor_factory=lambda *_: object())

    monkeypatch.setattr(deep_track, "run_incremental", wrapped)
    output = tmp_path / "delta"
    result = deep_track.run(ROOT, as_of=day, dry_run=False, max_docs=1,
                            max_cost_usd="0", output=output, reviewed_migration=True)
    assert result["extracted"] == 1 and result["api_calls"] == 0 and result["published_stage"]
    sealed = read(output / "delta.json")
    assert sealed["base"] == deep_track.commit(ROOT)
    manifest = read(output / "data/extracted/deep/manifest.json")
    assert manifest["incremental"]["extracted"] == 1
    assert manifest["reviewed_vocabulary_migration"]["after"]["facts"] == 11
    assert len([d for d in manifest["documents"] if d.get("vocabulary_rescan_required") is True]) > 0
    assert read(output / deep_track.DEST)["metadata"]["coverage"]["complete_current_vocabulary_documents"] == 1
