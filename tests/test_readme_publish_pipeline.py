from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from report_catalog import CATALOG, ROOT, read_catalog, save_catalog, update_readme


def test_actual_publish_stage_rebuilds_readme_and_site_from_updated_catalog(tmp_path):
    env = {**os.environ, "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]}

    def run(*args, check=True):
        return subprocess.run(args, cwd=tmp_path, env=env, check=check, capture_output=True, text=True)

    def git(*args):
        return run("git", *args).stdout.strip()

    def stage():
        return run("bash", "scripts/stage-report-snapshot.sh").stdout

    def commit():
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "Fixture snapshot")

    def copy(path, source=None):
        dest = tmp_path / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / (source or path), dest)

    for folder in ("scripts", "assets/fonts", "assets/source"):
        shutil.copytree(ROOT / folder, tmp_path / folder, ignore=shutil.ignore_patterns("__pycache__"))
    for path in ("README.md", "configs/report-sources.json", "configs/report-terms.json"):
        copy(path)
    archived = next(row for row in read_catalog() if (row.get("report") or {}).get("file"))
    file = archived["report"]["file"]
    copy(file)
    copy("pdf/" + Path(file).name, file)
    save_catalog([archived], tmp_path)
    git("init", "-q")
    stage()
    commit()
    before = git("show", "HEAD:README.md")

    documented = {
        "key": "example/new-documented",
        "id": "fixture-documented",
        "model": "New documented model",
        "org": "Example",
        "released_on": "2027-01-12",
        "release_url": "https://example.com/release",
        "report": {
            "url": "https://example.com/report",
            "kind": "technical report",
            "highlights": "**Sparse attention** is documented.",
        },
    }
    pending = {
        **documented,
        "key": "example/new-pending",
        "id": "fixture-pending",
        "model": "New pending model",
        "released_on": "2027-01-13",
        "report": None,
    }
    save_catalog([archived, documented, pending], tmp_path)
    stale = run(sys.executable, "scripts/report_catalog.py", "check", check=False)
    assert stale.returncode != 0 and "Generated files are stale" in stale.stderr
    assert "README snapshot rebuilt and staged" in stage()
    staged = set(git("diff", "--cached", "--name-only").splitlines())
    assert {
        "README.md", str(CATALOG), "docs/data/models.json", "docs/data/catalog-version.json",
        "assets/diagrams/banner.svg", "assets/diagrams/release-timeline-2027.svg",
        "assets/diagrams/technical-word-cloud-2027.svg", "docs/timeline.html",
    } <= staged
    readme = git("show", ":README.md")
    assert "**3 model releases** · **2 with a source document** · **1 awaiting documentation**" in readme
    assert "Latest recorded release event: `2027-01-13`" in readme
    assert "| New documented model | Sparse attention is documented. |" in readme
    recent = readme.split("## Latest Documents by Publisher", 1)[1].split("## Release Timeline", 1)[0]
    assert "| `2027-01-12` | Example | New documented model |" in recent
    assert "<details open>" not in readme.split("## Model Index", 1)[1]
    assert "New pending model" not in readme and "New pending model" in git("show", ":docs/timeline.html")
    assert readme.split("## Star History")[1] == before.split("## Star History")[1]
    cover = (tmp_path / "assets/diagrams/banner.svg").read_bytes()
    assert f'src="assets/diagrams/banner.svg?v={hashlib.sha256(cover).hexdigest()[:16]}"' in readme
    version = json.loads(git("show", ":docs/data/catalog-version.json"))
    assert version["catalog_sha256"] == hashlib.sha256((tmp_path / CATALOG).read_bytes()).hexdigest()
    commit()
    assert "README snapshot unchanged." in stage()
    assert not git("diff", "--cached", "--name-only")


def test_readme_generation_refuses_unbalanced_markers():
    with pytest.raises(ValueError, match="exactly one"):
        update_readme("<!-- REPORT-CATALOG:START -->\n", "", [])
