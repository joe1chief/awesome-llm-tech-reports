from datetime import date, datetime, timezone
import json
from urllib.error import HTTPError
from email.message import Message

import pytest

from analytics.signals import ingest_arxiv as arxiv

ON = datetime(2026, 12, 9, tzinfo=timezone.utc)
LO, HI = date(2024, 1, 1), ON.date()


def entry(identifier="2401.01234v3", published="2024-01-02T01:00:00Z",
          updated="2025-03-01T05:00:00+01:00"):
    return f"""
    <entry><id>http://arxiv.org/abs/{identifier}</id>
      <published>{published}</published><updated>{updated}</updated>
      <title>  Fast inference </title><summary>First paragraph.   Second paragraph.</summary>
      <category term="cs.CL"/><arxiv:doi>https://doi.org/10.8888/Foo</arxiv:doi>
    </entry>"""


def feed(entries, total, offset=0):
    return f"""<feed xmlns="{arxiv.NS['a']}" xmlns:arxiv="{arxiv.NS['arxiv']}" xmlns:o="{arxiv.NS['o']}">
       <o:totalResults>{total}</o:totalResults><o:startIndex>{offset}</o:startIndex>
       {''.join(entries)}
    </feed>""".encode()


def test_arxiv_uses_true_first_version_date_without_backdating_snapshot():
    result = arxiv.parse_feed(feed([entry(), entry(
        "2501.01234v1", updated="2027-01-02T01:00:00Z"), entry("attacker")], 3), ON, LO, HI)
    assert result["received"] == 3
    assert result["rows"] == [{
        "arxiv_id": "2401.01234", "title": "Fast inference",
        "abstract": "First paragraph. Second paragraph.", "published_v1_date": "2024-01-02",
        "updated_at": "2025-03-01T04:00:00Z", "observed_at": "2026-12-09T00:00:00Z", "version": 3,
        "url": "https://arxiv.org/abs/2401.01234v3", "doi": "10.8888/foo", "categories": ["cs.CL"],
    }]


def test_arxiv_rejects_entities_and_atom_errors():
    with pytest.raises(arxiv.ArxivError, match="XML"):
        arxiv.parse_feed(b'<!DOCTYPE foo [<!ENTITY part "an entity">]><foo/>', ON, LO, HI)
    with pytest.raises(arxiv.ArxivError, match="Atom error"):
        arxiv.parse_feed(feed(["<entry><id>http://arxiv.org/api/errors#incorrect</id></entry>"], 1), ON, LO, HI)


def test_seed_queries_include_all_concepts_and_exact_categories():
    taxonomy = arxiv.load_taxonomy(arxiv.ROOT / arxiv.TAXONOMY)
    batches = arxiv.query_batches(taxonomy)
    assert {d for d, _ in batches} == set(arxiv.DOMAINS)
    joined = " ".join(p for _, p in batches).casefold()
    for concept in taxonomy["concepts"]:
        assert f'ti:"{arxiv._term(concept["canonical_name"])}"'.casefold() in joined
    q = arxiv.search_expression(batches[0][1], LO, date(2024, 1, 2))
    assert set(arxiv.CATEGORIES) == {"cs.CL", "cs.LG", "cs.AI", "cs.DC", "cs.PF", "cs.AR"}
    assert all(f"cat:{c}" in q for c in arxiv.CATEGORIES)
    assert "submittedDate:[202401010000 TO 202401022359]" in q


class FakeTime:
    def __init__(self):
        self.t = 100

    def now(self):
        return self.t

    def sleep(self, amount):
        self.t += amount


def test_minimum_rate_and_retry_after_are_observed_across_calls(tmp_path):
    f = FakeTime()
    attempts = []
    def fetch(_q, _o, _s):
        attempts.append(f.now())
        if len(attempts) in (1, 3):
            hdr = Message()
            hdr["Retry-After"] = "7"
            raise HTTPError(arxiv.API, 429, "retry", hdr, None)
        return b"ok"
    requester = arxiv.Requester(4, tmp_path / "rate", wall=f.now, sleep=f.sleep, fetch=fetch)
    assert requester.page("query", 0, 1) == b"ok"
    assert requester.page("query", 1, 1) == b"ok"
    assert attempts == [100, 107, 110, 117]
    with pytest.raises(arxiv.RequestLimit):
        requester.page("query", 1, 1)


def test_page_resume_and_cross_batch_dedup(tmp_path, monkeypatch):
    f = FakeTime()
    p = tmp_path / arxiv.TAXONOMY
    p.parent.mkdir(parents=True)
    p.write_text("fake taxonomy")
    monkeypatch.setattr(arxiv, "load_taxonomy", lambda _: {})
    monkeypatch.setattr(arxiv, "query_batches",
                        lambda _: [("data", "ti:data"), ("algorithm", "ti:algorithms")])
    output = tmp_path / arxiv.CACHE / "arxiv.jsonl"
    called = []
    def fetch(q, offset, size):
        label = "data" if "ti:data" in q else "algorithms"
        called.append((label, offset, size))
        return feed([entry("2401.01235v1" if offset else "2401.01234v1")],
                    2 if label == "data" else 1, offset)

    first = arxiv.collect(tmp_path, output, LO, HI, max_requests=1, page_size=1,
                          fetch=fetch, clock=lambda: ON, wall=f.now, sleep=f.sleep)
    assert first["status"] == "partial"
    assert first["requests"] == first["total_cached_papers"] == 1
    latest = arxiv.collect(tmp_path, output, LO, HI, max_requests=4, page_size=1,
                           fetch=fetch, clock=lambda: ON, wall=f.now, sleep=f.sleep)
    assert latest["status"] == "complete"
    assert latest["cached_pages_reused"] == 1
    assert latest["total_cached_papers"] == 2
    assert called == [("data", 0, 1), ("algorithms", 0, 1), ("data", 1, 1)]
    assert [json.loads(x)["arxiv_id"] for x in output.read_text().splitlines()] == [
        "2401.01234", "2401.01235",
    ]
    assert json.loads(output.with_suffix(".receipt.json").read_text()) == latest


def test_arxiv_raw_output_cannot_escape_cold_cache(tmp_path):
    with pytest.raises(ValueError, match=r"cold|\.cache"):
        arxiv.collect(tmp_path, tmp_path / "raw.jsonl", LO, HI, max_requests=1)


def test_default_calendar_window_fits_backfill_limit():
    assert arxiv._months_before(date(2026, 12, 9), 36) == date(2023, 12, 9)
    assert arxiv._months_before(date(2024, 2, 29), 36) == date(2021, 2, 28)
