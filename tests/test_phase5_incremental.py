from hashlib import sha256
import json
from pathlib import Path
import shutil

import pytest

from analytics.operations.incremental import run_incremental


ROOT = Path(__file__).resolve().parents[1]
DAY = "2026-12-09"


def create_source(root, docs=(("a", "tier_1_full_report"), ("b", "tier_2_system_card_or_blog"),
                             ("c", "tier_3_model_card")), *, revision="01"):
    base = root / "data/normalized"
    base.mkdir(parents=True)
    source = root / "data/taxonomy"
    source.mkdir()
    shutil.copy(ROOT / "data/taxonomy/seed_taxonomy.yaml", source)
    catalog = root / "data/catalog.json"
    catalog.write_text(json.dumps({"version": 1, "revision": revision}))
    records = {
        "documents": [
            {"doc_id": identifier, "url": f"https://example.org/{identifier}", "disclosure_tier": tier}
            for identifier, tier in docs
        ],
        "release_units": [{"release_unit_id": identifier, "variant_ids": [identifier]} for identifier, _ in docs],
        "model_variants": [
            {"document_id": identifier, "variant_id": identifier, "release_unit_id": identifier,
             "name": identifier, "publisher": "Author", "variant_role": "flagship"}
            for identifier, _ in docs
        ],
    }
    hashes = {}
    for name, members in records.items():
        p = base / f"{name}.jsonl"
        p.write_text("".join(json.dumps(row) + "\n" for row in members))
        hashes[p.name] = sha256(p.read_bytes()).hexdigest()
    (base / "manifest.json").write_text(json.dumps({
        "catalog_sha256": sha256(catalog.read_bytes()).hexdigest(), "output_sha256": hashes,
    }))


def parse(_root, doc, *, offline=False, version="1"):
    did = doc["doc_id"]
    return {
        "doc_id": did, "sections": [{"text": "A verified model paragraph."}], "parser_version": "test-v1",
        "source_sha256": sha256((did + version).encode()).hexdigest(), "source_kind": "publisher",
    }


def call(*args):
    return {"facts": [], "experiments": [], "evidence": [], "candidates": [], "rejected": []}, {}, None


def live(root, previous, *, max_docs=2, as_of=DAY, parser=parse, extract=call):
    return run_incremental(root, root, previous, as_of=as_of, max_docs=max_docs, max_cost_usd="1",
                           dry_run=False, parse_fn=parser, extract_fn=extract,
                           extractor_factory=lambda *args: object())


def test_dry_run_plans_only_tiers_one_two_without_config_or_writes(tmp_path, monkeypatch):
    create_source(tmp_path)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("LLM_BASE_URL", "not even a URL")
    def never(*args, **kwargs):
        pytest.fail("dry run must not contact parser or load an extractor")
    out = run_incremental(tmp_path, tmp_path, None, as_of=DAY, max_docs=1, max_cost_usd=None,
                          dry_run=True, parse_fn=never, extractor_factory=never, extract_fn=never)
    assert (out["eligible"], out["selected"], out["deferred"], out["api_calls"]) == (2, 1, 1, 0)
    assert out["selected_doc_ids"] == ["a"]
    assert not (tmp_path / "data/extracted").exists()


def test_live_rechecks_old_mutable_bytes_without_model_and_only_versions_changed(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "unit-test-placeholder")
    before, same, revised = [tmp_path / d for d in ("before", "same", "revised")]
    for i, root in enumerate((before, same, revised)):
        create_source(root, revision=str(i))
    assert live(before, None)["extracted"] == 2
    def never(*args):
        pytest.fail("unchanged bytes must not invoke the model")
    out = live(same, before, as_of="2026-12-17", extract=never)
    assert (out["scanned"], out["reused"], out["api_calls"], out["retained_completed"]) == (2, 2, 0, 2)
    called = []
    def tracked(extractor, parsed, scope, taxonomy):
        called.append(parsed["doc_id"])
        return call()
    out = live(revised, same, as_of="2026-12-25",
               parser=lambda root, doc, **kwargs: parse(root, doc, version="2" if doc["doc_id"] == "b" else "1"),
               extract=tracked)
    assert (out["scanned"], out["extracted"], out["reused"]) == (2, 1, 1)
    assert called == ["b"]


def test_changed_version_is_not_complete_after_interruption(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "unit-test-placeholder")
    before, after = tmp_path / "before", tmp_path / "after"
    create_source(before)
    create_source(after)
    live(before, None)
    out = live(after, before, as_of="2026-12-17", parser=lambda root, doc, **kwargs: parse(root, doc, version="2"),
               extract=lambda *a: ({"facts": [{"fake": True}]}, {}, "budget reservation would exceed cap"))
    assert (out["failed"], out["extracted"], out["retained_completed"]) == (2, 0, 0)
    assert out["counts"]["facts"] == 0
    manifest = json.loads((after / "data/extracted/manifest.json").read_bytes())
    assert [r["extraction"] for r in manifest["documents"]] == ["budget_exhausted", "extraction_incomplete"]
    assert all(r["source_sha256"] not in (before / "data/extracted/manifest.json").read_text()
               for r in manifest["documents"])


def test_capped_scan_rotates_failed_candidates_and_checks_prior_seal(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "unit-test-placeholder")
    before, after = tmp_path / "before", tmp_path / "after"
    create_source(before)
    create_source(after)
    def fail(*args, **kwargs):
        from analytics.extraction.parser import ParserError
        raise ParserError("fetch failed")
    assert live(before, None, max_docs=1, parser=fail)["selected_doc_ids"] == ["a"]
    assert live(after, before, max_docs=1, as_of="2026-12-10")["selected_doc_ids"] == ["b"]
    (before / "data/extracted/evidence.jsonl").write_text("{}\n")
    with pytest.raises(ValueError, match="digest"):
        live(after, before, max_docs=1)


def test_same_bytes_retains_cursor_and_transient_fallback_preserves_pins(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "unit-test-placeholder")
    before, same, failed = [tmp_path / name for name in ("before", "same", "failed")]
    for root in (before, same, failed):
        create_source(root)
    def preferred(root, doc, **kwargs):
        return {**parse(root, doc), "source_kind": "arxiv_html"}
    live(before, None, parser=preferred)
    check = live(same, before, as_of="2026-12-17", parser=preferred)
    assert check["extracted"] == 0 and check["reused"] == 2 and check["state_changed"]
    def fallback(root, doc, **kwargs):
        return {**parse(root, doc, version="2"), "source_kind": "archived_pdf"}
    def never(*args):
        pytest.fail("downward fallback must not overwrite a checked preferred source")
    check = live(failed, same, as_of="2026-12-25", parser=fallback, extract=never)
    assert check["invalidated"] == 0 and check["failed"] == 2 and check["retained_completed"] == 2
    ledger = json.loads((failed / "data/extracted/manifest.json").read_bytes())["documents"]
    assert {row["source_kind"] for row in ledger} == {"arxiv_html"}
    assert {row["last_check_status"] for row in ledger} == {"parse_failed"}


def test_reviewed_migration_rescans_same_bytes_even_before_revalidation_interval(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "unit-test-placeholder")
    before, failed, after = [tmp_path / d for d in ("before", "failed", "after")]
    for root in (before, failed, after):
        create_source(root, docs=(("a", "tier_1_full_report"),))
    assert live(before, None)["extracted"] == 1
    manifest_path = before / "data/extracted/manifest.json"
    prior = json.loads(manifest_path.read_bytes())
    prior["documents"][0]["vocabulary_rescan_required"] = True
    manifest_path.write_text(json.dumps(prior))
    attempts = []

    def failure(*args):
        attempts.append("attempt")
        return {}, {}, "provider failed"

    out = live(failed, before, as_of="2026-12-10", extract=failure)
    assert (out["scanned"], out["reused"], out["failed"], out["retained_completed"]) == (1, 0, 1, 1)
    assert attempts == ["attempt"]
    assert json.loads((failed / "data/extracted/manifest.json").read_bytes())["documents"][0][
        "vocabulary_rescan_required"] is True
    out = live(after, failed, as_of="2026-12-11")
    assert (out["reused"], out["extracted"]) == (0, 1)
    assert "vocabulary_rescan_required" not in json.loads(
        (after / "data/extracted/manifest.json").read_bytes())["documents"][0]
