from report_observatory_matrix import evidence_state, matrix, render


def test_draft_cannot_create_adoption_and_unknown_is_not_absence():
    rows = [{"id": key, "model": key, "released_on": "2026-01"} for key in ("sample", "draft", "unseen")]
    concepts = {
        "a": {"id": "a", "label": "Cache <test>", "domains": ["algorithm", "infrastructure"]},
        "b": {"id": "b", "label": "Route", "domains": ["infrastructure"]},
    }
    docs = {"a": {"id": "a", "catalog_id": "sample", "source_url": "https://example.org/report"}}
    fact = {"id": "checked", "document_id": "a", "concept_id": "a", "relation": "implements",
            "status": "publisher_disclosed", "review_status": "source_checked", "claim": "Checked <text>",
            "scope": {"variant": "sample", "conditions": "prefill only"},
            "evidence": {"quote": "exact words", "page": 3, "section": "Methods"}}
    candidates = [
        {"id": "draft-a", "catalog_id": "draft", "concept_id": "a", "proposed_relation": "adopts"},
        {"id": "draft-b", "catalog_id": "sample", "concept_id": "b", "proposed_relation": "adopts"},
    ]
    data = matrix(rows, concepts, docs, [fact], candidates, b"catalog")
    assert data["domain_release_counts"]["algorithm"] == {
        "checked": 1, "mentioned": 0, "candidate": 1, "uncertain": 0, "unknown": 1,
    }
    assert data["domain_release_counts"]["infrastructure"]["candidate"] == 2
    assert data["domain_release_counts"]["infrastructure"]["unknown"] == 1
    assert data["counts"] == {"source_checked_facts": 1, "unreviewed_llm_candidates": 2, "sampled_releases": 2}
    assert "proposed_relation" not in data["unreviewed_candidates"][0]
    assert matrix(rows[::-1], concepts, docs, [fact], candidates[::-1], b"catalog") == data
    refreshed = matrix(rows + [{"id": "new", "model": "new", "released_on": "2027-01"}],
                       concepts, docs, [fact], candidates, b"new catalog bytes")
    assert refreshed["domain_release_counts"]["algorithm"]["unknown"] == 2
    assert refreshed["audit"]["by_release_year"]["2027"]["releases"] == 1
    assert refreshed["counts"] == data["counts"]
    html = render(data)
    assert "Checked &lt;text&gt;" in html and "Cache &lt;test&gt;" in html
    assert "Unknown does not mean not used" in html and 'href="#checked"' in html


def test_reviewed_mentions_and_source_conflicts_are_not_declarations():
    base = {"relation": "mentions", "review_status": "source_checked", "status": "publisher_disclosed"}
    assert evidence_state(base) == "mentioned"
    assert evidence_state({**base, "status": "conflicting"}) == "uncertain"
