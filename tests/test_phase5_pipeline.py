from hashlib import sha256
from pathlib import Path
import os
import shutil
import subprocess

import pytest
import yaml

from analytics.normalization.build_release_units import CATALOG, OVERRIDES, ROOT
from analytics.operations.deep_track import apply_delta, commit, make_delta, run, stage_snapshot
from analytics.operations.fast_track import LIVE, project
from analytics.operations.state import ACTIVE, read
from analytics.prediction.inputs import prepared_inputs
from analytics.publish_atlas import DEST, build_atlas


def test_fast_matches_catalog_and_unchanged_projection_is_not_rewritten(tmp_path):
    for path in (CATALOG, OVERRIDES):
        dest = tmp_path / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, dest)
    # Existing source pointers are verified from the checkout, not fetched.
    for directory in ("2025", "2026", "pdf"):
        def clone(src, dest):
            try:
                os.link(src, dest)
            except OSError:
                shutil.copyfile(src, dest)
        shutil.copytree(ROOT / directory, tmp_path / directory, copy_function=clone)
    first = project(tmp_path)
    assert first["changed"]
    assert first["release_units"] <= first["model_variants"]
    report = tmp_path / LIVE / "manifest.json"
    stamp = report.stat().st_mtime_ns
    assert read(report)["catalog_sha256"] == sha256((tmp_path / CATALOG).read_bytes()).hexdigest()
    assert not project(tmp_path)["changed"]
    assert report.stat().st_mtime_ns == stamp


def test_dry_run_reuses_pilot_without_output_or_api(tmp_path, monkeypatch):
    from analytics.operations import incremental

    monkeypatch.setattr(incremental.Config, "from_env", lambda **_: pytest.fail("Dry-run loaded LLM credentials"))
    receipt = run(ROOT, as_of="2026-12-09", dry_run=True, max_docs=4,
                  max_cost_usd=None, output=tmp_path / "not-created")
    assert receipt["api_calls"] == receipt["scanned"] == receipt["extracted"] == 0
    assert receipt["selected"] <= 4
    assert receipt["graph_edges_checked"] > 0
    assert not (tmp_path / "not-created").exists()


def test_sealed_stage_full_atlas_rebuild_and_verified_apply(tmp_path):
    # Transport-free test seeded by the original verified results; never published as history.
    day = "2026-12-09"
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "-c", "user.email=test@example.org", "-c", "user.name=fixture",
                    "commit", "--quiet", "--allow-empty", "-m", "test base"], cwd=repo, check=True)
    cfg = Path("configs/observatory-atlas-briefs.json")
    (repo / cfg).parent.mkdir(parents=True)
    shutil.copyfile(ROOT / cfg, repo / cfg)
    delta = tmp_path / "delta"
    with prepared_inputs(ROOT, as_of=day) as (work, _):
        (work / cfg).parent.mkdir()
        shutil.copyfile(ROOT / cfg, work / cfg)
        stage_snapshot(work, day, captured_at=f"{day}T10:00:00Z")
        make_delta(work, delta, day, commit(repo))
    asset = delta / DEST
    original = asset.read_bytes()
    asset.write_bytes(original + b" ")
    with pytest.raises(ValueError, match="Sealed file changed"):
        apply_delta(repo, delta)
    assert not (repo / ACTIVE).exists()
    asset.write_bytes(original)
    apply_delta(repo, delta)
    assert (repo / DEST).read_bytes() == original
    assert build_atlas(repo)["metadata"]["as_of"] == day
    with pytest.raises(ValueError, match="not newer"):
        apply_delta(repo, delta)


def test_fast_and_deep_auth_paths_are_disjoint():
    def load(name):
        return yaml.load((ROOT / ".github/workflows" / name).read_text(), Loader=yaml.BaseLoader)

    raw = load("refresh-reports.yml")
    assert raw["on"]["schedule"] == [{"cron": "23 */8 * * *"}]
    fast = str(raw["jobs"]["refresh"])
    assert "--no-mirror" in fast and "analytics.operations.fast_track" in fast
    assert "LLM_API_KEY" not in fast and "--live" not in fast
    deep = load("deep-track.yml")
    assert len(deep["on"]["schedule"]) == 1
    assert deep["permissions"] == {"contents": "read"}
    assert deep["jobs"]["publish"]["needs"] == "extract"
    blocks = deep["jobs"]["extract"]["steps"]
    offline = next(x for x in blocks if x.get("name") == "Run offline dry-run")
    assert "--dry-run" in offline["run"] and "LLM_API_KEY" not in str(offline)
    assert deep["jobs"]["deploy"]["with"]["require_current"] == "true"
