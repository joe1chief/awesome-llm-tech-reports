import copy
from pathlib import Path

import pytest

import report_observatory as obs


def test_dataset_audit_distinguishes_missing_shared_and_archived():
    rows = [
        {"released_on": "2025-03", "report": None},
        {"released_on": "2026-01-02", "total_parameters": 7, "report": {"id": "same", "kind": "archive", "file": "one"}},
        {"released_on": "2026-02", "report": {"id": "same", "kind": "archive", "file": "one"}},
        {"released_on": "2026-03", "report": {"url": "other", "kind": "model card"},
         "release_events": [{"released_on": "2026-04"}]},
    ]
    audit = obs.build_audit(rows, b"snapshot")
    assert audit["all"] == {
        "releases": 4, "with_document": 3, "without_document": 1, "with_total_parameters": 1,
        "report_kinds": {"archive": 2, "model card": 1}, "unique_catalog_document_ids": 2, "local_pdf_paths": 1,
    }
    assert audit["by_release_year"]["2025"]["without_document"] == 1
    assert obs.build_audit(rows, b"other")["catalog_sha256"] != audit["catalog_sha256"]


def test_taxonomy_resolves_aliases_without_substring_or_cross_domain_duplicates():
    sample = obs.load(obs.DATA / "taxonomy.json")
    concepts, aliases = obs.validate_taxonomy(sample)
    assert set(concepts["speculative-decoding"]["domains"]) == {"algorithm", "infrastructure"}
    mentions = dict(obs.mention_candidates("We discuss MXFP4, SFT-like, NOTTFT or MLAX.", aliases))
    assert mentions == {"mxfp4": "mxfp4", "supervised-fine-tuning": "sft"}
    sample["concepts"][1]["aliases"].append("Synthetic DATA")
    with pytest.raises(ValueError, match="ambiguous"):
        obs.validate_taxonomy(sample)


def test_evidence_guard_rejects_misattribution_hidden_by_shared_report(tmp_path):
    bundle = obs.load(obs.DATA / "evidence.json")
    concepts, _ = obs.validate_taxonomy(obs.load(obs.DATA / "taxonomy.json"))
    docs = bundle["documents"]
    catalog = [{"id": d["catalog_id"], "report": {"file": d["archive_path"]}} for d in docs]
    for doc in docs:
        path = Path(doc["archive_path"])
        file = tmp_path / path
        file.parent.mkdir(exist_ok=True, parents=True)
        pdf = (obs.ROOT / path).read_bytes()
        file.write_bytes(pdf)
    invalid = copy.deepcopy(bundle)
    invalid["documents"][0]["archive_path"] = docs[1]["archive_path"]
    with pytest.raises(ValueError, match="not the bound release"):
        obs.check_evidence(invalid, catalog, concepts, tmp_path)
    invalid = copy.deepcopy(bundle)
    invalid["facts"][0]["status"] = "unknown"
    with pytest.raises(ValueError, match="cannot assert"):
        obs.check_evidence(invalid, catalog, concepts, tmp_path)
    invalid = copy.deepcopy(bundle)
    invalid["facts"][0]["status"] = "independent_measurement"
    with pytest.raises(ValueError, match="not independent"):
        obs.check_evidence(invalid, catalog, concepts, tmp_path)
    invalid = copy.deepcopy(bundle)
    invalid["facts"][0]["evidence"]["page"] = 1
    with pytest.raises(ValueError, match="quote not found"):
        obs.check_evidence(invalid, catalog, concepts, tmp_path)
