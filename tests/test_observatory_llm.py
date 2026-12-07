from copy import deepcopy

import pytest

from report_observatory_llm import validate_response


@pytest.fixture
def example():
    req = {
        "request_sha256": "demo",
        "input": {
            "catalog_id": "release1", "document_id": "doc1", "document_sha256": "pdfsha",
            "concepts": [{"id": "kv-cache"}],
            "pages": [{"page": 2, "text": "These deployments reuse a KV cache."}],
        },
    }
    resp = {"request_sha256": "demo", "candidates": [
        {"concept_id": "kv-cache", "page": 2, "quote": "reuse a KV cache", "proposed_relation": "adopts"}
    ]}
    return req, resp


def test_accept_candidate_but_do_not_publish_fact(example):
    req, resp = example
    [candidate] = validate_response(req, resp, "mock")
    assert candidate["review_status"] == "unreviewed" and candidate["proposed_relation"] == "adopts"
    assert candidate["document_sha256"] == "pdfsha" and "relation" not in candidate
    assert validate_response(req, resp, "mock") == [candidate]


@pytest.mark.parametrize(("edit", "message"), [
    ({"page": 5}, "outside request"), ({"concept_id": "new-concept"}, "outside request"),
    ({"quote": "monkeys made this up"}, "quote not found"),
    ({"review_status": "human_reviewed"}, "unexpected or missing"),
])
def test_reject_invalid_model_output(example, edit, message):
    req, resp = example
    bad = deepcopy(resp)
    bad["candidates"][0].update(edit)
    with pytest.raises(ValueError, match=message):
        validate_response(req, bad, "mock")


def test_reject_replayed_request_and_duplicate_candidates(example):
    req, resp = example
    with pytest.raises(ValueError, match="request digest"):
        validate_response(req, {**resp, "request_sha256": "other"}, "mock")
    with pytest.raises(ValueError, match="duplicate"):
        validate_response(req, {**resp, "candidates": resp["candidates"] * 2}, "mock")
