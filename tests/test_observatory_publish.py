import json
from pathlib import Path

import pytest

from report_observatory_publish import DATA_FILES, HTML_FILES, SnapshotError, publish_snapshot, snapshot_hash


OLD, NEW = "1" * 64, "2" * 64


def build_pages(path, digest, *, other=None):
    path.mkdir(exist_ok=True, parents=True)
    for name in HTML_FILES:
        (path / name).write_text(f"<!doctype html><p>{digest}</p>")
    (path / DATA_FILES[0]).write_text(json.dumps({"audit": {"catalog_sha256": digest}}))
    (path / DATA_FILES[1]).write_text(json.dumps({"catalog_sha256": other or digest}))
    (path / DATA_FILES[2]).write_text(json.dumps({"catalog_sha256": digest}))
    (path / DATA_FILES[3]).write_text(json.dumps({"catalog_sha256": digest}))


def fail_after_matrix(stage):
    (stage / "matrix.json").write_text("partial")
    raise SnapshotError("archive")


def test_isolation_preserves_previous_snapshot_and_marks_it_stale(tmp_path):
    publish_snapshot(tmp_path, OLD, lambda out: build_pages(out, OLD), strict=True)
    before = {name: (tmp_path / name).read_bytes() for name in HTML_FILES + DATA_FILES}
    state = publish_snapshot(tmp_path, NEW, fail_after_matrix, strict=False)
    assert state["state"] == "stale" and state["failure_stage"] == "archive"
    assert state["catalog_sha256_current"] == NEW and state["published_catalog_sha256"] == OLD
    assert {name: (tmp_path / name).read_bytes() for name in before} == before
    assert "Showing the last verified snapshot" in (tmp_path / "status.html").read_text()
    fixed = publish_snapshot(tmp_path, NEW, lambda out: build_pages(out, NEW), strict=False)
    assert fixed["state"] == "current" and snapshot_hash(tmp_path) == NEW


def test_bad_or_missing_first_bundle_does_not_publish_partial_data(tmp_path):
    state = publish_snapshot(tmp_path, NEW, lambda out: build_pages(out, OLD, other=NEW), strict=False)
    assert state["state"] == "unavailable" and state["failure_stage"] == "verify_bundle"
    assert state["published_catalog_sha256"] is None
    assert all(not (tmp_path / name).exists() for name in DATA_FILES)
    assert all("No verified" in (tmp_path / name).read_text() for name in HTML_FILES)


def test_strict_preview_never_silently_falls_back(tmp_path):
    build_pages(tmp_path, OLD)
    with pytest.raises(SnapshotError, match="archive"):
        publish_snapshot(tmp_path, NEW, fail_after_matrix, strict=True)
    assert snapshot_hash(tmp_path) == OLD
    assert not (tmp_path / "status.json").exists()


def test_catalog_commit_precedes_optional_observatory_step_and_deploy_has_fallback():
    root = Path(__file__).resolve().parents[1]
    refresh = (root / ".github/workflows/refresh-reports.yml").read_text()
    catalog, observatory = refresh.split("- name: Publish Observatory snapshot or status", 1)
    step = observatory.split("  deploy:", 1)[0]
    assert "git push" in catalog and "report_observatory_publish.py" not in catalog
    assert "if: steps.publish.outcome == 'success'" in step and "continue-on-error: true" in step
    assert "report_observatory_publish.py isolate" in step
    assert "steps.observatory.outputs.ref || steps.publish.outputs.ref" in refresh
    manual = (root / ".github/workflows/observatory-preview.yml").read_text()
    assert "workflow_dispatch:" in manual and "contents: read" in manual
    assert "persist-credentials: false" in manual and "git push" not in manual and "deploy-pages" not in manual


def test_topics_failure_preserves_an_existing_pre_topics_snapshot(tmp_path):
    build_pages(tmp_path, OLD)
    (tmp_path / "topics.html").unlink()
    (tmp_path / "topics.json").unlink()
    before = (tmp_path / "corpus.json").read_bytes()

    def fail(stage):
        raise SnapshotError("topics")

    state = publish_snapshot(tmp_path, NEW, fail, strict=False)
    assert state["state"] == "stale"
    assert state["published_catalog_sha256"] == OLD
    assert (tmp_path / "corpus.json").read_bytes() == before
    assert not (tmp_path / "topics.json").exists()
    with pytest.raises(SnapshotError, match="verify_bundle"):
        snapshot_hash(tmp_path)


def test_topics_must_share_the_published_catalog_digest(tmp_path):
    build_pages(tmp_path, OLD)
    (tmp_path / "topics.json").write_text(json.dumps({"catalog_sha256": NEW}))
    with pytest.raises(SnapshotError, match="verify_bundle"):
        snapshot_hash(tmp_path)
