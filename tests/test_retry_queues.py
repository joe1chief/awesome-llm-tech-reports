from urllib.error import HTTPError, URLError

import pytest

import report_watch
from report_retry import RETRY_SOURCE, document_batch
from report_store import Store
from test_reports import SETTINGS, ArxivFixture, hub_row

SINCE = "2026-11-01"


def test_candidate_survives_budget_and_feed_rotation_after_restart(monkeypatch, tmp_path):
    listing = SETTINGS["official"]
    a, b = "https://qwen.ai/introducing-qwen4", "https://qwen.ai/introducing-qwen3"
    feeds = iter([
        [
            {"url": a, "title": "Introducing Qwen4", "date": "2026-11-11"},
            {"url": b, "title": "Introducing Qwen3", "date": "2026-11-10"},
        ],
        [],
        [],
    ])
    fetched = []
    monkeypatch.setattr(report_watch, "official_entries", lambda *_: next(feeds))

    def body(url, hosts):
        fetched.append(url)
        model = "Qwen4" if url == a else "Qwen3"
        return (
            f"<h1>Introducing {model}</h1>"
            '<meta name="description" content="Architecture, training, and benchmark evaluations.">'
        )

    monkeypatch.setattr(report_watch, "body_text", body)
    settings = {"qwen": {**SETTINGS, "hub": ""}}
    db = str(tmp_path / "retry.sqlite")
    source = f"qwen/official:{listing}"
    with Store(db).lock() as store:
        rows, summaries = report_watch.scan_reports(
            store, [], settings, {}, ["qwen"], SINCE, "2026-11-12", 1, arxiv=ArxivFixture([])
        )
        assert rows[0]["model"] == "Qwen4"
        assert summaries[0]["status"] == "partial" and summaries[0]["reasons"] == {"scan budget": 1}
        assert store.source(source)["watermark"] == ""
        assert store.source(source)["seen"][b]["candidate"]["title"] == "Introducing Qwen3"
    with Store(db).lock() as store:
        rows, summaries = report_watch.scan_reports(
            store, [], settings, {}, ["qwen"], SINCE, "2026-11-13", 1, arxiv=ArxivFixture([])
        )
        assert {row["model"] for row in rows} == {"Qwen4", "Qwen3"}
        assert summaries[0]["status"] == "complete"
        assert store.source(source)["watermark"] == "2026-11-13"
        assert store.source(source)["seen"][b] == "2026-11-10"
    with Store(db).lock() as store:
        rows, _ = report_watch.scan_reports(
            store, [], settings, {}, ["qwen"], SINCE, "2026-11-13", 1, arxiv=ArxivFixture([])
        )
        assert len(rows) == len({row["key"] for row in rows}) == 2
    assert fetched.count(b) == 1


def test_hub_error_carries_pinned_candidate_and_backs_off(monkeypatch):
    model = hub_row("Qwen4")
    snapshots = iter([[model], [], [], []])
    monkeypatch.setattr(report_watch, "model_pages", lambda *_: next(snapshots))
    results = iter([False, False, True])

    def card(url, rev, gated):
        assert rev == model["sha"]
        if not next(results):
            raise HTTPError(url, 403, "Forbidden", {}, None)
        return "# Qwen4\n\nQwen4 is a large language model."

    monkeypatch.setattr(report_watch, "hf_card", card)
    cursor = {}
    for day, due, streak in [
        ("2026-11-12", "2026-11-13", 1),
        ("2026-11-13", "2026-11-15", 2),
        ("2026-11-14", "2026-11-15", 2),
    ]:
        rows, seen, _, deferred = report_watch.scan_hub(
            "qwen", SETTINGS, {}, {}, cursor, SINCE, day, 1, ArxivFixture([])
        )
        assert rows == [] and deferred == 1
        assert (seen[model["id"]]["retry_on"], seen[model["id"]]["attempts"]) == (due, streak)
        cursor = {"seen": seen}
    rows, seen, _, deferred = report_watch.scan_hub(
        "qwen", SETTINGS, {}, {}, cursor, SINCE, "2026-11-15", 1, ArxivFixture([])
    )
    assert len(rows) == 1 and seen[model["id"]] == model["sha"] and not deferred


def test_document_batch_reserves_slots_and_rotates_vendors():
    docs = [("2026-11-01", {"key": f"a/first-{i}"}) for i in range(5)]
    docs += [
        ("2026-11-08", {"key": "b/first"}),
        ("2026-11-01", {"key": "c/upgrade", "report": {"kind": "model card"}}),
    ]
    batch = list(document_batch(docs, 4, {}))
    assert [row["key"] for _, row, _ in batch] == ["a/first-0", "b/first", "a/first-1", "c/upgrade"]
    assert [kind for kind, _, _ in batch] == ["first_document"] * 3 + ["upgrade"]
    single = next(document_batch(docs, 1, {}))
    next_one = next(document_batch(docs, 1, single[2]))
    assert (single[0], next_one[0]) == ("first_document", "upgrade")
    next_first = next(document_batch(docs, 1, next_one[2]))
    assert next_first[1]["key"] == "b/first"


def test_report_retry_backoff_and_atomic_cursor_after_restart(monkeypatch, tmp_path):
    pending = {
        "key": "qwen/qwen4", "id": "qwen--qwen4", "org": "Alibaba", "model": "Qwen4",
        "released_on": SINCE, "first_seen": "2026-11-08",
        "release_url": "https://qwen.ai/qwen4", "report": None,
    }
    calls = []

    def fetch(url, hosts):
        calls.append(url)
        raise URLError("timeout")

    monkeypatch.setattr(report_watch, "body_text", fetch)
    settings = {"qwen": {**SETTINGS, "hub": "", "official": ""}}
    db = str(tmp_path / "document.sqlite")
    for day, due, count in [
        ("2026-11-10", "2026-11-11", 1),
        ("2026-11-11", "2026-11-13", 2),
        ("2026-11-12", "2026-11-13", 2),
    ]:
        with Store(db).lock() as store:
            rows, _ = report_watch.scan_reports(
                store, [pending], settings, {}, ["qwen"], SINCE, day, 1, arxiv=ArxivFixture([])
            )
            assert rows[0]["retry_on"] == due
            assert store.source(RETRY_SOURCE)["last_vendor"] == {"first_document": "qwen"}
            assert len(calls) == count


def test_crash_before_source_commit_rolls_back_sqlite(monkeypatch, tmp_path):
    db = str(tmp_path / "fault.sqlite")
    source = "qwen/official:https://qwen.ai/"
    with Store(db).lock() as store:
        store.save([], source, {"watermark": "2026-11-02"})
    with pytest.raises(RuntimeError, match="interrupted"):
        with Store(db).lock() as store:
            store.save([], source, {"watermark": "2026-11-03"})
            raise RuntimeError("interrupted")
    with Store(db).lock() as store:
        assert store.source(source)["watermark"] == "2026-11-02"


def test_blocked_official_index_uses_fallback_without_claiming_primary_coverage(monkeypatch):
    primary = "https://www.snowflake.com/en/blog/"
    fallback = "https://www.snowflake.com/en/blog/engineering/"
    launch = fallback + "introducing-arctic-r2/"
    settings = {"snowflake": {
        "org": "Snowflake", "official": primary, "official_fallback": fallback,
        "hosts": ["www.snowflake.com"], "model_pattern": r"Arctic-R[0-9]+",
    }}
    requests = []

    def fetch(url, _hosts):
        requests.append(url)
        if url == primary:
            raise HTTPError(url, 403, "Forbidden", {}, None)
        if url == fallback:
            return f'<a href="{launch}">Introducing Arctic-R2</a>'
        assert url == launch
        return '<meta property="article:published_time" content="2026-11-12"><h1>Introducing Arctic-R2</h1>'

    monkeypatch.setattr(report_watch, "body_text", fetch)
    with Store(":memory:").lock() as store:
        rows, summaries = report_watch.scan_reports(
            store, [], settings, {}, ["snowflake"], SINCE, "2026-11-12", 12, arxiv=ArxivFixture([])
        )
        assert requests[:3] == [primary, fallback, launch]
        assert [row["model"] for row in rows] == ["Arctic-R2"]
        assert summaries[0]["status"] == "partial"
        assert summaries[0]["warnings"] == [
            "Primary index www.snowflake.com/en/blog/: HTTP 403; "
            "scanned fallback www.snowflake.com/en/blog/engineering/"
        ]
        assert not store.source(f"snowflake/official:{primary}").get("watermark")


def test_retry_pins_exact_existing_cards_and_reports_actual_updates(monkeypatch):
    vendor = "cloudflare"
    announcement = "https://blog.cloudflare.com/open-clairic/"
    settings = {vendor: {"org": "Cloudflare", "hosts": ["blog.cloudflare.com"]}}
    models = ("clairic", "clairic-flash")
    revisions = {name: token * 40 for name, token in zip(models, ("a", "b"))}
    rows = [
        {
            "key": f"{vendor}/{name}", "id": f"{vendor}--{name}", "model": name, "org": "Cloudflare",
            "released_on": "2026-11-10", "release_url": announcement,
            "report": {"kind": "model card", "id": name, "url": f"https://huggingface.co/Cloudflare/{name}"},
        }
        for name in models
    ]
    cards = []

    def body(url, _hosts):
        if url == announcement:
            return "<h1>Announcing Cloudflare's models</h1>"
        return '{"sha": "' + revisions[url.split("?")[0].rsplit("/", 1)[-1]] + '"}'

    def card(url, revision, gated):
        name = url.rsplit("/", 1)[-1]
        cards.append(name)
        assert revision == revisions[name]
        return f"{name} documents the evaluation, architecture, training and inference of this generative model."

    monkeypatch.setattr(report_watch, "body_text", body)
    monkeypatch.setattr(report_watch, "hf_card", card)
    with Store(":memory:").lock() as store:
        after, summaries = report_watch.scan_reports(
            store, rows, settings, {}, [vendor], SINCE, "2026-11-12", 12, arxiv=ArxivFixture([])
        )
    assert sorted(cards) == sorted(models)
    for row in after:
        name = row["model"]
        assert row["release_url"] == announcement
        assert row["report"]["url"] == f"https://huggingface.co/Cloudflare/{name}/blob/{revisions[name]}/README.md"
    assert summaries[-1]["queues"]["upgrade"]["updated"] == 2
    assert summaries[-1]["queues"]["upgrade"]["with_warnings"] == 0
