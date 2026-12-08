from copy import deepcopy
import json
from pathlib import Path

import pytest

from report_observatory import DATA, load
from report_observatory_time import build, receipt_from_api


def seeds():
    authored = load(DATA / "archive-receipts.json")
    corpus = load(DATA / "corpus.json")
    inventory = authored["checkpoints"][-1]["blobs"]
    return authored, corpus, lambda row, _: inventory[row["catalog_id"]]


def test_no_future_receipt_and_missing_is_not_zero():
    authored, corpus, fingerprint = seeds()
    data = build(authored, corpus, Path.cwd(), fingerprint=fingerprint)
    early, first, *later = data["slices"]
    assert early["counts"] is None and early["membership"] is None
    assert first["checkpoint"]["run_created_at"] == "2026-11-12T22:16:34Z"
    assert all(s["counts"]["exact_archive"] == 48 for s in [first, *later])
    assert data["historical_prediction_ready"] is False
    assert len(data["first_verified_checkpoint_by_document"]) == 48


def test_different_blob_and_absent_path_are_distinct_not_negative_evidence():
    authored, corpus, fingerprint = seeds()
    cp = deepcopy(authored["checkpoints"][0])
    a, b = list(cp["blobs"])[:2]
    cp["blobs"][a], cp["blobs"][b] = "f" * 40, None
    authored["checkpoints"][0] = cp
    assert build(authored, corpus, Path.cwd(), fingerprint=fingerprint)["slices"][1]["counts"] == {
        "exact_archive": 46, "different_blob": 1, "path_not_in_tree": 1,
    }
    cp["blobs"].pop(a)
    with pytest.raises(ValueError, match="expected archive paths"):
        build(authored, corpus, Path.cwd(), fingerprint=fingerprint)


def test_receipts_use_exact_commit_tree_and_reject_partial_api_responses():
    base = "joe1chief/awesome-llm-tech-reports"
    run = dict(id=1, repository={"full_name": base, "private": False}, head_repository={"full_name": base},
               workflow_id=415840469, head_branch="main", event="schedule", status="completed",
               conclusion="success", head_sha="a"*40, created_at="2026-11-12T22:16:34Z")
    commit = {"sha": "a"*40, "tree": {"sha": "b"*40}}
    tree = {"sha": "b"*40, "truncated": False, "tree": [{"type": "blob", "path": "some.pdf", "sha": "c"*40}]}
    assert receipt_from_api(run, commit, tree, [{"catalog_id": "r", "archive_path": "some.pdf"}])["blobs"] == {"r": "c"*40}
    for key, value, message in [("truncated", True, "Truncated"), ("sha", "4"*40, "Unbound")]:
        bad = json.loads(json.dumps(tree))
        bad[key] = value
        with pytest.raises(ValueError, match=message):
            receipt_from_api(run, commit, bad, [])
