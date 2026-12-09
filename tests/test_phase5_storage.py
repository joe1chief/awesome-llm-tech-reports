from datetime import date
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
import zipfile

import polars as pl
import pytest

from analytics.storage import sync_artifacts as storage


def test_forced_new_cold_asset_is_rejected_but_legacy_pdf_is_unchanged(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], stderr=subprocess.PIPE)

    git("init", "--quiet")
    legacy = tmp_path / "legacy.pdf"
    legacy.write_bytes(b"prior archive")
    git("add", "legacy.pdf")
    git("-c", "user.name=test", "-c", "user.email=t@example.com", "commit", "-qm", "existing archive")
    (tmp_path / ".gitignore").write_text("*.pdf\n", encoding="utf-8")
    (tmp_path / "new.pdf").write_bytes(b"new PDF")
    (tmp_path / ".env.local").write_text("not a real token", encoding="utf-8")
    hot = tmp_path / "data/extracted"
    hot.mkdir(parents=True)
    (hot / "facts.jsonl").write_text("{}\n", encoding="utf-8")
    git("add", "--force", "new.pdf", ".env.local", "data")
    findings = storage.audit(tmp_path, "HEAD", staged=True)
    assert findings == ["Cold or secret artifact: .env.local", "Cold or secret artifact: new.pdf"]
    assert legacy.read_bytes() == b"prior archive"


@pytest.fixture
def bundle(tmp_path):
    out = tmp_path / "bundle"
    result = storage.export(storage.ROOT, out, first=date(2026, 12, 8), last=date(2026, 12, 8))
    return out, result


def test_exports_verified_structured_rows_and_only_dated_snapshot(bundle):
    out, manifest = bundle
    assert manifest["source_catalog_sha256"]
    assert [row["snapshot_date"] for row in manifest["history"]] == ["2026-12-08"]
    assert set(storage.verify_bundle(out)) == storage.FILES | {storage.MANIFEST}
    for table, count in manifest["counts"].items():
        assert pl.read_parquet(out / f"{table}.parquet").height == count
    assert manifest["counts"]["release_units"] > 0
    assert manifest["counts"]["snapshot_artifacts"] == 5


def test_export_rejects_bad_window_without_writing_anything(tmp_path):
    target = tmp_path / "missing"
    with pytest.raises(ValueError, match="Invalid snapshot date window"):
        storage.export(storage.ROOT, target, first=date(2026, 12, 9), last=date(2026, 12, 8))
    assert not target.exists()


def test_tampered_file_and_symlink_rejected(bundle, tmp_path):
    out, _ = bundle
    (out / "README.md").write_text("tampered", encoding="utf-8")
    with pytest.raises(ValueError, match="Dataset file hash mismatch"):
        storage.verify_bundle(out)
    link = tmp_path / "alias"
    link.symlink_to(out, target_is_directory=True)
    with pytest.raises(ValueError, match="non-symlink"):
        storage.verify_bundle(link)


def test_hugging_face_explicit_dataset_destination_and_only_allowlisted_files(bundle, monkeypatch):
    out, _ = bundle
    seen = {}

    class API:
        def __init__(self, **kwargs):
            seen["auth"] = kwargs

        def upload_folder(self, **kwargs):
            seen["upload"] = kwargs
            return SimpleNamespace(commit_url="https://huggingface.co/datasets/owner/atlas/commit/0")

    monkeypatch.setitem(sys.modules, "huggingface_hub", SimpleNamespace(HfApi=API))
    monkeypatch.setenv("HF_TOKEN", "mock-token")
    with pytest.raises(ValueError, match="owner/name"):
        storage.publish_hf(out, "https://untrusted.example/elsewhere")
    assert not seen
    assert storage.publish_hf(out, "owner/atlas").endswith("/commit/0")
    assert seen["auth"] == {"endpoint": "https://huggingface.co", "token": "mock-token"}
    assert seen["upload"]["repo_type"] == "dataset"
    assert seen["upload"]["repo_id"] == "owner/atlas"
    assert set(seen["upload"]["allow_patterns"]) == storage.FILES | {storage.MANIFEST}


def test_github_release_upload_pins_existing_release_and_never_overwrites(bundle, monkeypatch):
    out, _ = bundle
    seen = {}
    monkeypatch.setenv("GH_TOKEN", "mock-token")
    monkeypatch.setattr(storage.shutil, "which", lambda _: "/usr/bin/gh")

    def cli(cmd, **kwargs):
        seen["cmd"] = cmd
        assert kwargs["env"]["GH_HOST"] == "github.com"
        zip_path = Path(cmd[4])
        with zipfile.ZipFile(zip_path) as z:
            assert set(z.namelist()) == storage.FILES | {storage.MANIFEST}
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(storage.subprocess, "run", cli)
    assert storage.publish_github(out, "owner/atlas", "evidence-v1") == (
        "https://github.com/owner/atlas/releases/tag/evidence-v1"
    )
    assert seen["cmd"][:4] == ["/usr/bin/gh", "release", "upload", "evidence-v1"]
    assert seen["cmd"][-2:] == ["--repo", "github.com/owner/atlas"]
    assert "--clobber" not in seen["cmd"]
