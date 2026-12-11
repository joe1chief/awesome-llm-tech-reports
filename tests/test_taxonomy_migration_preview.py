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
