from datetime import date
import io
import json
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pytest

from analytics.signals.ingest_infra_releases import DEFAULTS, collect, signals
from analytics.signals.ingest_openalex import Client, ProviderError, enrich, ingest, match_work

NOW = "2026-12-09T04:00:00Z"
PAPER = {
    "arxiv_id": "2501.01234",
    "published_v1_date": "2025-01-03",
    "title": "An exact example about autoregressive model inference",
    "abstract": "Implementation at https://github.com/open/example.",
    "version": 2,
}
ROW = {
    "id": "https://openalex.org/W1234",
    "doi": "https://doi.org/10.48550/arxiv.2501.01234",
    "display_name": PAPER["title"],
    "counts_by_year": [{"year": 2025, "cited_by_count": 7}],
    "cited_by_count": 999999,
    "authorships": [{
        "institutions": [{"id": "https://openalex.org/I4210161460", "display_name": "OpenAI", "type": "company"}],
    }],
    "primary_location": {"landing_page_url": "https://arxiv.org/abs/2501.01234"},
    "referenced_works_count": 12,
}
TAXO = [
    {"concept_id": "sparse_attention", "canonical_name": "Sparse attention", "aliases": ["DSA"]},
    {"concept_id": "quant", "canonical_name": "Quantization scheme", "aliases": []},
]


def response(value):
    return io.BytesIO(json.dumps(value).encode())


def rate(prepaid=0):
    return {"api_key": "must-not-leak", "rate_limit": {
        "prepaid_balance_usd": prepaid, "daily_used_usd": .04, "daily_remaining_usd": .96,
        "endpoint_costs_usd": {"list": .0001, "search": .001},
    }}


def test_openalex_paginates_and_auth_not_in_report():
    calls = []

    def mock(req, *, timeout):
        url = urlsplit(req.full_url)
        query = parse_qs(url.query)
        calls.append((url.path, query))
        assert url.netloc == "api.openalex.org"
        assert "mailto" not in query
        assert query["api_key"] == ["configured-test-credential"]
        if url.path.endswith("rate-limit"):
            return response(rate())
        assert "cited_by_count" not in query["select"][0]
        assert "counts_by_year" in query["select"][0]
        if query["cursor"] == ["*"]:
            return response({"results": [ROW], "meta": {"count": 2, "next_cursor": "cursor2"}})
        return response({"results": [{**ROW, "id": "https://openalex.org/W1235"}],
                         "meta": {"count": 2, "next_cursor": None}})

    c = Client(api_key="configured-test-credential", mailto="private@example.org", transport=mock,
               pause=lambda _: None)
    rows, complete = c.works({"filter": "doi:10.48550/arxiv.2501.01234"}, max_pages=2)
    assert len(rows) == 2 and complete and len(calls) == 3
    with pytest.raises(ProviderError, match="prepaid_key_not_allowed"):
        Client(api_key="key", transport=lambda *_a, **_kw: response(rate(1))).works({}, max_pages=1)


def test_redirect_failure_has_no_credential():
    def fake(req, *, timeout):
        raise HTTPError(req.full_url, 302, "redirect", {}, io.BytesIO())

    c = Client(api_key="do-not-leak", transport=fake, pause=lambda _: None)
    with pytest.raises(ProviderError, match="^http_302$"):
        c.works({}, max_pages=1)


def test_identity_conflicts_and_exact_unique_title():
    assert match_work(PAPER, [ROW], title_unique=False) == (ROW, "arxiv_id")
    identical = {**ROW, "id": "W5678"}
    assert match_work(PAPER, [ROW, identical], title_unique=True)[0] is None
    wrong = {**ROW, "doi": "https://doi.org/10.48550/arxiv.2501.00001", "primary_location": None}
    assert match_work(PAPER, [wrong], title_unique=True) == (None, "conflicting_identity")
    no_id = {**ROW, "doi": None, "primary_location": None}
    assert match_work(PAPER, [no_id], title_unique=True) == (no_id, "title_exact_unique")
    assert match_work(PAPER, [no_id], title_unique=False)[0] is None


def test_enrichment_preserves_only_annual_citations_and_source_observation():
    row = enrich(PAPER, ROW, "arxiv_id", ({"I4210161460": "OpenAI"}, {}), observed_at=NOW)
    assert row["counts_by_year"] == [{"year": 2025, "cited_by_count": 7}]
    assert "cited_by_count" not in row
    assert row["institutions"][0]["frontier_label"] == "OpenAI"
    assert row["code_links"] == ["https://github.com/open/example"]
    assert row["observed_at"] == NOW and row["arxiv_version"] == 2
    bad = {**ROW, "counts_by_year": [{"year": 2027, "cited_by_count": 3}]}
    assert enrich(PAPER, bad, "arxiv_id", ({}, {}), observed_at=NOW)["counts_by_year"] is None


def test_ingest_keeps_previous_observation_and_skips_fresh_cache():
    client = Client(transport=lambda *_a, **_kw: response({"results": [ROW], "meta": {"count": 1}}))
    days = {"since": date(2025, 1, 1), "until": date(2026, 12, 9)}
    rows, info = ingest([PAPER], [], ({}, {}), client, **days, now=lambda: NOW)
    assert len(rows) == 1 and info["counts"] == {"arxiv_id": 1}
    again, info = ingest([PAPER], rows, ({}, {}), client, **days, now=lambda: NOW)
    assert again == rows and info["pending"] == 0 and client.requests == 1


def test_infra_support_requires_explicit_own_clause_and_remains_observation():
    assert signals("", "Adds support for sparse attention", TAXO)[0]["kind"] == "release_note_support"
    for ambiguous in ("Fix benchmark for sparse attention", "Does not support sparse attention",
                      "We plan to implement sparse attention", "Docs: supports sparse attention",
                      "Add experimental support for sparse attention", "Mentions sparse attention"):
        assert signals("", ambiguous, TAXO)[0]["kind"] == "mention"
    assert signals("", "Adds support for DSA", TAXO) == []
    repo = DEFAULTS[0]
    rel = {"id": 8, "tag_name": "v1", "published_at": "2026-12-01T00:00:00Z",
           "draft": False, "prerelease": False, "name": "Stable",
           "body": "Adds support for sparse attention", "html_url": f"https://github.com/{repo}/releases/tag/v1"}

    class Stub:
        requests = 0

        def page(self, _repo, _n):
            return [rel]

    args = dict(since=date(2026, 11, 1), until=date(2026, 12, 9), repos=[repo], now=lambda: NOW)
    rows, receipt = collect(Stub(), [], TAXO, **args)
    assert receipt["complete"] and len(rows) == 1
    assert rows[0]["observed_at"] == NOW and rows[0]["published_at"] != NOW
    assert rows[0]["signals"][0]["quote"] in rows[0]["body"]
    assert collect(Stub(), rows, TAXO, **args)[1]["new_observations"] == 0
