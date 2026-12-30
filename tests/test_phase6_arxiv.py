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


def test_429_without_header_backs_off_and_carries_over_between_runs(tmp_path):
    f = FakeTime()
    calls = []

    def limited(*args):
        calls.append(f.now())
        raise HTTPError(arxiv.API, 429, "limited", {}, None)

    rate = tmp_path / "rate"
    with pytest.raises(arxiv.ArxivError, match="429"):
        arxiv.Requester(3, rate, wall=f.now, sleep=f.sleep, fetch=limited).page("q", 0, 1)
    assert calls == [100, 130, 190]
    client = arxiv.Requester(1, rate, wall=f.now, sleep=f.sleep, fetch=lambda *_: b"ok")
    assert client.page("q", 0, 1) == b"ok"
    assert f.now() == 310


def test_retry_after_date_survives_runner_restart_and_blocks_early_request(tmp_path):
    f = FakeTime()
    rate = tmp_path / "rate"

    def limited(*args):
        header = {"Retry-After": "Thu, 01 Jan 1970 00:06:40 GMT"}
        raise HTTPError(arxiv.API, 429, "limited", header, None)

    with pytest.raises(arxiv.ArxivError, match="429"):
        arxiv.Requester(4, rate, wall=f.now, sleep=f.sleep, fetch=limited).page("q", 0, 1)
    assert f.now() == 100
    client = arxiv.Requester(1, rate, wall=f.now, sleep=f.sleep, fetch=lambda *_: b"ok")
    with pytest.raises(arxiv.ArxivError, match="defer"):
        client.page("q", 0, 1)
    assert client.attempts == 0
    f.t = 400
    assert client.page("q", 0, 1) == b"ok"


def test_weekly_and_long_window_keep_independent_v2_progress(tmp_path, monkeypatch):
    f = FakeTime()
    p = tmp_path / arxiv.TAXONOMY
    p.parent.mkdir(parents=True)
    p.write_text("fake")
    monkeypatch.setattr(arxiv, "load_taxonomy", lambda _: {})
    monkeypatch.setattr(arxiv, "query_batches", lambda _: [("data", "A"), ("data", "B")])
    output = tmp_path / arxiv.CACHE / "arxiv.jsonl"
    calls = []

    def fetch(q, offset, size):
        calls.append(q)
        return feed([], 0)

    def run(key, since):
        return arxiv.collect(tmp_path, output, since, HI, max_requests=1, resume_key=key,
                             fetch=fetch, clock=lambda: ON, wall=f.now, sleep=f.sleep)

    weekly_start = date(2026, 11, 26)
    assert run("14d", weekly_start)["status"] == "partial"
    output.with_suffix(".14d.receipt.json").unlink(missing_ok=True)
    assert run("36m", LO)["status"] == "partial"
    assert arxiv.resumed_window(tmp_path, output, HI, HI, arxiv.PAGE_SIZE, "14d") == (weekly_start, HI)
    assert run("14d", weekly_start)["cached_pages_reused"] == 1
    assert run("36m", LO)["status"] == "complete"
    assert len(set(calls)) == len(calls) == 4


def test_closed_root_is_checkpointed_before_an_interruption(tmp_path, monkeypatch):
    f = FakeTime()
    p = tmp_path / arxiv.TAXONOMY
    p.parent.mkdir(parents=True)
    p.write_text("fake")
    monkeypatch.setattr(arxiv, "load_taxonomy", lambda _: {})
    monkeypatch.setattr(arxiv, "query_batches", lambda _: [("data", "A"), ("data", "B")])
    output = tmp_path / arxiv.CACHE / "arxiv.jsonl"

    def fetch(q, offset, size):
        if "AND (B)" in q:
            raise KeyboardInterrupt
        return feed([entry()], 1)

    def run(source):
        return arxiv.collect(tmp_path, output, LO, HI, max_requests=2, resume_key="14d",
                             fetch=source, clock=lambda: ON, wall=f.now, sleep=f.sleep)

    with pytest.raises(KeyboardInterrupt):
        run(fetch)
    done = run(lambda *_: feed([], 0))
    assert done["cached_pages_reused"] == done["requests"] == 1
    assert done["status"] == "complete"
    assert json.loads(output.read_text())["arxiv_id"] == "2401.01234"


def test_restore_history_resumes_without_replacing_current_window(tmp_path, monkeypatch):
    f = FakeTime()
    p = tmp_path / arxiv.TAXONOMY
    p.parent.mkdir(parents=True)
    p.write_text("fake")
    monkeypatch.setattr(arxiv, "load_taxonomy", lambda _: {})
    monkeypatch.setattr(arxiv, "query_batches", lambda _: [("data", "A"), ("data", "B"), ("data", "C")])
    output = tmp_path / arxiv.CACHE / "arxiv.jsonl"
    output.parent.mkdir(parents=True)
    new = entry("2612.01234v1", "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z")
    recent = arxiv.parse_feed(feed([new], 1), ON, LO, HI)["rows"][0]
    output.write_text(json.dumps(recent) + "\n")
    weekly = output.with_suffix(".receipt.json")
    weekly.write_text('{"resume_key":"14d","status":"partial","schema_version":2}')
    original = weekly.read_bytes()
    target = arxiv.HistoryTarget(LO, date(2024, 1, 31), date(2024, 1, 2), 2)
    calls = []

    def fetch(q, offset, size):
        calls.append(q)
        return feed([entry("2401.01234v1" if "AND (A)" in q else "2401.01235v1")], 1)

    def run():
        return arxiv.collect(tmp_path, output, LO, target.until, max_requests=1, history=target,
                             resume_key="history", fetch=fetch, clock=lambda: ON, wall=f.now, sleep=f.sleep)

    partial = run()
    assert partial["total_cached_papers"] == 2 and not partial["history"]["ready"]
    restored = run()
    assert restored["history"]["ready"] and restored["total_cached_papers"] == 3
    assert restored["history"]["historical_papers"] == 2
    assert restored["status"] == "partial" and restored["pending_queries"] == 1
    assert run()["requests"] == 0
    assert len(set(calls)) == len(calls) == 2
    assert weekly.read_bytes() == original
    assert json.loads(output.read_text().splitlines()[-1]) == recent


def test_cli_repairs_missing_corpus_from_parquet_before_network(tmp_path, monkeypatch, capsys):
    from analytics.signals.build_signal_layer import cold_parquet

    p = tmp_path / arxiv.TAXONOMY
    p.parent.mkdir(parents=True)
    p.write_bytes((arxiv.ROOT / arxiv.TAXONOMY).read_bytes())
    watch = tmp_path / "data/signals/crossing_watchlist.json"
    watch.parent.mkdir(parents=True)
    coverage = {"since": "2024-01-01", "until": "2024-01-31", "oldest_v1": "2024-01-02", "arxiv_papers": 1}
    watch.write_text(json.dumps({"coverage": coverage}))
    output = tmp_path / arxiv.CACHE / "arxiv.jsonl"
    output.parent.mkdir(parents=True)
    original = arxiv.parse_feed(feed([entry()], 1), ON, LO, HI)["rows"][0]
    output.write_text(json.dumps(original) + "\n")
    cold_parquet(output.parent)
    output.unlink()
    monkeypatch.setattr("sys.argv", ["ingest_arxiv", "--catalog-root", str(tmp_path),
                                    "--recover-history", "--max-requests", "0"])
    arxiv.main()
    result = json.loads(capsys.readouterr().out)
    assert result["requests"] == 0 and result["history"]["restored_from_table"] == 1
    assert result["history"]["ready"] and json.loads(output.read_text()) == original
    coverage["oldest_v1"] = "2024-01-01"
    watch.write_text(json.dumps({"coverage": coverage}))
    arxiv.main()
    assert not json.loads(capsys.readouterr().out)["history"]["ready"]


def test_incomplete_root_restarts_without_mixing_mutable_pages(tmp_path, monkeypatch):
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
    assert latest["cached_pages_reused"] == 0
    assert latest["total_cached_papers"] == 2
    assert called == [("data", 0, 1), ("data", 0, 1), ("algorithms", 0, 1), ("data", 1, 1)]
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


def test_closed_scope_reused_after_429_and_exact_window_is_frozen(tmp_path, monkeypatch):
    f = FakeTime()
    p = tmp_path / arxiv.TAXONOMY
    p.parent.mkdir(parents=True)
    p.write_text("fake taxonomy")
    monkeypatch.setattr(arxiv, "load_taxonomy", lambda _: {})
    monkeypatch.setattr(arxiv, "query_batches",
                        lambda _: [("data", "ti:data"), ("algorithm", "ti:algorithms")])
    output = tmp_path / arxiv.CACHE / "arxiv.jsonl"
    attempted = []

    def first_fetch(q, offset, size):
        attempted.append(q)
        if "ti:algorithms" in q:
            raise HTTPError(arxiv.API, 429, "limited", {}, None)
        return feed([entry()], 1)

    first = arxiv.collect(tmp_path, output, LO, HI, max_requests=5, resume_key="36m",
                          fetch=first_fetch, clock=lambda: ON, wall=f.now, sleep=f.sleep)
    assert first["status"] == "partial" and first["error"] == "arXiv HTTP 429"
    assert first["completed_queries"] == first["pending_queries"] == 1
    assert len(first["completed_root_batches"]) == 1
    from datetime import timedelta
    new_lo, new_hi = LO + timedelta(days=7), HI + timedelta(days=7)
    assert arxiv.resumed_window(tmp_path, output, new_lo, new_hi, arxiv.PAGE_SIZE, "36m") == (LO, HI)
    assert arxiv.resumed_window(tmp_path, output, new_lo, new_hi, arxiv.PAGE_SIZE, "14d") == (new_lo, new_hi)

    called = []
    def next_fetch(q, offset, size):
        called.append(q)
        return feed([entry("2401.01235v1")], 1)

    latest = arxiv.collect(tmp_path, output, LO, HI, max_requests=1, resume_key="36m",
                           fetch=next_fetch, clock=lambda: ON, wall=f.now, sleep=f.sleep)
    assert latest["status"] == "complete" and latest["completed_queries"] == 2
    assert latest["pending_queries"] == 0 and latest["cached_pages_reused"] == 1
    assert len(called) == 1 and "ti:algorithms" in called[0]
    assert arxiv.resumed_window(tmp_path, output, new_lo, new_hi, arxiv.PAGE_SIZE, "36m") == (new_lo, new_hi)

    # A corrupt closed page cannot turn the remaining request into a falsely complete run.
    (output.parent / "arxiv-pages" / (arxiv._query_token(
        arxiv.search_expression("ti:data", LO, HI), 0, arxiv.PAGE_SIZE) + ".json")).write_text("{}")
    called.clear()
    repair = arxiv.collect(tmp_path, output, LO, HI, max_requests=1, resume_key="36m",
                           fetch=next_fetch, clock=lambda: ON, wall=f.now, sleep=f.sleep)
    assert repair["status"] == "complete" and repair["cached_pages_reused"] == 1
    assert len(called) == 1 and "ti:data" in called[0]


def test_split_leaves_do_not_count_as_completed_roots(tmp_path, monkeypatch):
    f = FakeTime()
    p = tmp_path / arxiv.TAXONOMY
    p.parent.mkdir(parents=True)
    p.write_text("fake")
    monkeypatch.setattr(arxiv, "load_taxonomy", lambda _: {})
    monkeypatch.setattr(arxiv, "query_batches", lambda _: [("data", "ti:data")])
    monkeypatch.setattr(arxiv, "SPLIT_AT", 1)
    lo, hi = date(2024, 1, 1), date(2024, 1, 2)

    def fetch(q, offset, size):
        full = arxiv.search_expression("ti:data", lo, hi)
        return feed([entry()], 2 if q == full else 1, offset)

    output = tmp_path / arxiv.CACHE / "arxiv.jsonl"
    first = arxiv.collect(tmp_path, output, lo, hi, max_requests=2, page_size=1,
                          fetch=fetch, clock=lambda: ON, wall=f.now, sleep=f.sleep)
    assert first["status"] == "partial"
    assert first["completed_leaf_queries"] == 1
    assert first["completed_queries"] == 0 and first["pending_queries"] == 1
    assert not first["completed_root_batches"]
    latest = arxiv.collect(tmp_path, output, lo, hi, max_requests=3, page_size=1,
                           fetch=fetch, clock=lambda: ON, wall=f.now, sleep=f.sleep)
    assert latest["status"] == "complete" and latest["completed_queries"] == 1
    assert latest["completed_leaf_queries"] == 2 and latest["cached_pages_reused"] == 0


def test_weekly_workflow_persists_partial_after_failure_and_requires_complete():
    path = arxiv.ROOT / ".github/workflows/signal_weekly.yml"
    workflow = path.read_text()
    assert "actions/cache/restore@v4" in workflow
    assert "actions/cache/save@v4" in workflow
    assert "steps.collect.outcome == 'failure'" in workflow
    assert '--resume-key "$LOOKBACK" --require-complete' in workflow
    assert workflow.index('actions/cache/save@v4') > workflow.index('id: build')
    assert "steps.build.outcome == 'success'" in workflow
    assert 'data["completed_queries"] != data["phrase_batches"]' in workflow
    assert "needs.collect.outputs.collected == 'true'" in workflow


def test_cli_require_complete_rejects_clean_request_cap(tmp_path, monkeypatch, capsys):
    p = tmp_path / arxiv.TAXONOMY
    p.parent.mkdir(parents=True)
    p.write_text("fake")
    monkeypatch.setattr(arxiv, "collect", lambda *a, **kw: {"status": "partial", "error": None})
    monkeypatch.setattr("sys.argv", ["ingest_arxiv", "--catalog-root", str(tmp_path),
                                    "--require-complete"])
    with pytest.raises(SystemExit) as result:
        arxiv.main()
    assert result.value.code == 2
    assert json.loads(capsys.readouterr().out)["status"] == "partial"


def test_weekly_cli_selects_14_utc_dates_and_never_skips_an_incomplete_scope(tmp_path, monkeypatch, capsys):
    p = tmp_path / arxiv.TAXONOMY
    p.parent.mkdir(parents=True)
    p.write_bytes((arxiv.ROOT / arxiv.TAXONOMY).read_bytes())
    cold = tmp_path / arxiv.CACHE
    cold.mkdir(parents=True)
    (cold / "arxiv-last-request.retry").write_text(str(arxiv.time.time() + 3600))
    monkeypatch.setattr("sys.argv", ["ingest_arxiv", "--catalog-root", str(tmp_path), "--resume-key", "14d",
                                    "--until", "2024-03-01", "--require-complete"])
    with pytest.raises(SystemExit) as result:
        arxiv.main()
    report = json.loads(capsys.readouterr().out)
    assert result.value.code == 2 and report["requests"] == 0 and report["retry_at"] is not None
    assert (report["since"], report["until"]) == ("2024-02-17", "2024-03-01")
    assert report["pending_queries"] == report["phrase_batches"] > 0


def test_later_closed_root_survives_repeated_early_failure(tmp_path, monkeypatch):
    f = FakeTime()
    p = tmp_path / arxiv.TAXONOMY
    p.parent.mkdir(parents=True)
    p.write_text("fake")
    monkeypatch.setattr(arxiv, "load_taxonomy", lambda _: {})
    monkeypatch.setattr(arxiv, "query_batches",
                        lambda _: [("data", "ti:data"), ("algorithm", "ti:algorithms")])
    output = tmp_path / arxiv.CACHE / "arxiv.jsonl"
    first = arxiv.collect(tmp_path, output, LO, HI, max_requests=2, page_size=1,
                          fetch=lambda q, o, z: feed([entry()], 2 if "ti:data" in q else 1, o),
                          clock=lambda: ON, wall=f.now, sleep=f.sleep)
    assert set(first["completed_root_batches"]) == {"1"}

    def fail(q, offset, size):
        assert "ti:data" in q
        raise HTTPError(arxiv.API, 429, "limited", {}, None)

    latest = arxiv.collect(tmp_path, output, LO, HI, max_requests=4, page_size=1,
                           fetch=fail, clock=lambda: ON, wall=f.now, sleep=f.sleep)
    assert latest["status"] == "partial" and latest["error"] == "arXiv HTTP 429"
    assert latest["completed_root_batches"] == first["completed_root_batches"]
    assert latest["cached_pages_reused"] == 1


def test_closed_multi_page_inventory_reused_only_for_matching_scope(tmp_path, monkeypatch):
    from datetime import timedelta
    f = FakeTime()
    p = tmp_path / arxiv.TAXONOMY
    p.parent.mkdir(parents=True)
    p.write_text("fake")
    monkeypatch.setattr(arxiv, "load_taxonomy", lambda _: {})
    monkeypatch.setattr(arxiv, "query_batches", lambda _: [("data", "ti:data")])
    output = tmp_path / arxiv.CACHE / "arxiv.jsonl"
    called = []
    def fetch(q, offset, size):
        called.append((q, offset))
        return feed([entry("2401.01235v1" if offset else "2401.01234v1")], 2, offset)

    def run(lo, hi, requests=2):
        return arxiv.collect(tmp_path, output, lo, hi, max_requests=requests, page_size=1,
                             resume_key="36m", fetch=fetch, clock=lambda: ON, wall=f.now, sleep=f.sleep)

    first = run(LO, HI)
    assert first["results_received"] == first["total_cached_papers"] == 2
    assert first["completed_queries"] == 1 and len(first["completed_root_batches"]) == 1
    called.clear()
    cached = run(LO, HI, requests=1)
    assert cached["status"] == "complete" and cached["cached_pages_reused"] == 2
    assert cached["requests"] == 0 and not called
    assert cached["completed_queries"] == 1 and cached["results_received"] == 2
    assert cached["total_cached_papers"] == first["total_cached_papers"]

    lo = LO - timedelta(days=1)
    different = run(lo, HI)
    assert different["status"] == "complete" and different["cached_pages_reused"] == 0
    assert different["requests"] == 2 and len(called) == 2
    assert all(arxiv.search_expression("ti:data", lo, HI) == q for q, _ in called)

    # A page from a different execution cannot complete this root even if its
    # query, offset and observed result count happen to agree.
    query = arxiv.search_expression("ti:data", lo, HI)
    path = output.parent / "arxiv-pages" / (arxiv._query_token(query, 1, 1) + ".json")
    page = json.loads(path.read_text())
    page["collection_id"] = "0" * 32
    path.write_text(json.dumps(page))
    called.clear()
    broken = run(lo, HI, requests=1)
    assert broken["status"] == "partial" and broken["completed_queries"] == 0
    assert broken["pending_queries"] == 1 and broken["cached_pages_reused"] == 0
    assert called == [(query, 0)]
