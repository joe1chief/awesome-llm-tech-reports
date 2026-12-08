from copy import deepcopy
from pathlib import Path

import pytest

from report_observatory import DATA, load
from report_observatory_corpus import build, render, verify_locator


def test_core_sample_distinguishes_screening_and_claim_review():
    result = build(load(DATA / "corpus.json"), load(DATA / "evidence.json"), b"current catalog",
                   verify=lambda *_: None)
    counts = result["counts"]
    assert counts["screened_documents"] == 48
    assert set(counts["by_stratum"].values()) == {12}
    assert counts["documents_with_checked_claims"] == 15
    assert counts["claims"] == 18
    assert render(result).count("Claim review pending") == 33
    assert f'/blob/{result["archive_commit"]}/' in render(result)


def test_duplicate_bytes_and_missing_anchor_do_not_pass():
    corpus = load(DATA / "corpus.json")
    evidence = load(DATA / "evidence.json")
    changed = deepcopy(corpus)
    changed["documents"][1]["sha256"] = changed["documents"][0]["sha256"]
    with pytest.raises(ValueError, match="duplicate source"):
        build(changed, evidence, b"catalog", verify=lambda *_: None)
    row = deepcopy(corpus["documents"][0])
    row["anchor"]["quote"] = "absent synthetic quote"
    with pytest.raises(ValueError, match="screening title not found"):
        verify_locator(row, Path.cwd())
