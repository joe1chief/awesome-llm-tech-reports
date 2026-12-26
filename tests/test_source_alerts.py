import json

from urllib.error import HTTPError

import report_resolution as resolution
import report_watch as watch
from report_store import Store
from test_reports import ArxivFixture


def test_failed_indexes_keep_both_requests_and_do_not_advance_watermark(monkeypatch):
    primary = "https://example.com/primary?private=value"
    fallback = "https://example.com/secondary?private=value"

    def fail(url, _hosts):
        raise HTTPError(url, 403 if url == primary else 503, "", {}, None)

    monkeypatch.setattr(watch, "official_entries", fail)
    config = {"snowflake": {"hosts": ["example.com"], "official": primary, "official_fallback": fallback}}
    with Store(":memory:").lock() as store:
        _, summaries = watch.scan_reports(
            store, [], config, {}, ["snowflake"], "2026-11-01", "2026-12-04", 12
        )
        assert summaries[0]["status"] == "failed"
        assert summaries[0]["error"] == (
            "Primary index example.com/primary: HTTP 403; fallback index example.com/secondary: HTTP 503"
        )
        assert not store.source(summaries[0]["source"]).get("watermark")


def test_linked_documents_skip_both_videos_and_accept_extensionless_pdf(monkeypatch):
    base = "https://research.meta.ai"
    card = base + "/static/muse-wonder-model-card"
    news = "https://about.fb.com/news/introducing-muse-wonder-models/"
    videos = [
        "https://about.fb.com/wp-content/uploads/2026/10/Researchers-Introducing-Muse-Wonder_header.mp4",
        "https://about.fb.com/wp-content/uploads/2026/10/01_Researchers-Introducing-Muse-Wonder_inline.mp4",
    ]
    links = "".join(f'<a href="{url}">Muse Wonder</a>' for url in videos)
    body = f'<h1>Introducing Muse Wonder</h1>{links}<a href="{card}">Model Card</a>'
    calls = []

    def fetch(url, _hosts, _limit):
        calls.append(url)
        assert url == card
        return b"%PDF-1.7\n%%EOF", {"Content-Type": "application/pdf"}

    monkeypatch.setattr(resolution, "fetch", fetch)
    monkeypatch.setattr(
        resolution, "pdf_evidence", lambda _: (["Muse Wonder Model Card"], "Model-specific evaluations.")
    )
    release = {"release_url": news, "model": "Muse Wonder", "org": "Meta"}
    doc, warnings = resolution.resolve_report(
        release, "", {"hosts": ["about.fb.com", "research.meta.ai"]}, ArxivFixture([]), official_body=body
    )
    assert calls == [card]
    assert doc["url"] == card
    assert doc["kind"] == "model card"
    assert warnings == []


def test_system_card_index_is_not_a_release_feed(monkeypatch):
    index = "https://www.anthropic.com/system-cards"
    card = "https://assets.claude.com/model.pdf"
    news = "https://www.anthropic.com/news/model"
    row = {
        "key": "anthropic/claude-example-5", "model": "Claude Example 5",
        "released_on": "2026-11-04", "release_url": news, "report": None,
    }
    listing = (
        '<div role="row"><div role="cell">Claude Example 5</div>'
        '<div role="cell">November 2026</div>'
        f'<div role="cell"><a href="{card}">Read system card</a></div></div>'
        '<div role="row"><div role="cell">Claude Example 5.1</div>'
        '<div role="cell">December 2026</div>'
        '<div role="cell"><a href="/unlisted.pdf">Read system card</a></div></div>'
    )
    monkeypatch.setattr(watch, "body_text", lambda url, hosts: listing)
    cfg = {"official": index, "hosts": ["www.anthropic.com", "assets.claude.com"]}
    calls = []

    def fetch(url, _hosts, _limit):
        calls.append(url)
        return b"%PDF-1.7\n%%EOF", {}

    monkeypatch.setattr(resolution, "fetch", fetch)
    monkeypatch.setattr(resolution, "pdf_evidence", lambda _: (["Claude Example 5 System Card"], ""))
    changes, seen, warnings, deferred = watch.scan_system_cards(
        "anthropic", cfg, {}, {row["key"]: row}, {}, "2026-07-01", "2026-12-04", 12, None,
    )
    assert calls == [card]
    assert warnings == [] and not deferred
    assert len(changes) == 1
    assert changes[0]["release_url"] == news and changes[0]["released_on"] == "2026-11-04"
    assert changes[0]["report"]["kind"] == "system card"
    assert changes[0]["report"]["url"] == card
    assert seen[row["key"]] == card + ":2026-12"

    monkeypatch.setattr(resolution, "pdf_evidence", lambda _: (["An Unrelated Document"], ""))
    changes, _, warnings, deferred = watch.scan_system_cards(
        "anthropic", cfg, {}, {row["key"]: row}, {}, "2026-07-01", "2026-12-04", 12, None,
    )
    assert not changes and deferred == 1
    assert "not an identified system card" in warnings[0]


def test_system_card_update_survives_normal_scan_watermark(tmp_path, monkeypatch):
    index = "https://www.anthropic.com/system-cards"
    original = "https://assets.claude.com/original.pdf"
    updated = "https://assets.claude.com/revised.pdf"
    news = "https://www.anthropic.com/news/example"
    baseline = [{
        "key": "anthropic/claude-example-5", "model": "Claude Example 5",
        "released_on": "2026-11-04", "release_url": news, "report": None,
    }]
    config = {"anthropic": {
        "system_card_index": index, "hosts": ["www.anthropic.com", "assets.claude.com"],
    }}
    calls = []
    target = original

    def index_body(url, _hosts):
        assert url == index
        return (
            '<div role="row"><div role="cell">Claude Example 5</div>'
            '<div role="cell">November 2026</div>'
            f'<div role="cell"><a href="{target}">Read system card</a></div></div>'
        )

    def fetch(url, _hosts, _limit):
        calls.append(url)
        return f"%PDF-1.7\n{url}\n%%EOF".encode(), {}

    monkeypatch.setattr(watch, "body_text", index_body)
    monkeypatch.setattr(resolution, "fetch", fetch)
    monkeypatch.setattr(resolution, "pdf_evidence", lambda _: (["Claude Example 5 System Card"], ""))
    database = tmp_path / "scheduled.sqlite"

    def normal_scan(day):
        with Store(database).lock() as store:
            rows, summaries = watch.scan_reports(
                store, baseline, config, {}, ["anthropic"], "2026-07-01", day, 1,
            )
            assert summaries[0]["status"] == "complete"
            assert store.source(f"anthropic/system-cards:{index}")["watermark"] == day
            assert len(rows) == 1 and rows[0]["released_on"] == "2026-11-04"
            assert rows[0]["release_url"] == news
            return rows[0]["report"]

    first = normal_scan("2026-12-04")
    assert first["url"] == original
    assert normal_scan("2026-12-05") == first
    assert calls == [original]

    target = updated
    revised = normal_scan("2026-12-06")
    assert calls == [original, updated]
    assert revised["url"] == updated
    assert revised["revision"] != first["revision"]


def test_unversioned_backfill_keeps_later_validated_revision():
    url = "https://example.com/report"
    current = {"id": url, "url": url, "kind": "official technical page", "revision": "document-sha"}
    assert watch.newer_report(current, {k: v for k, v in current.items() if k != "revision"})[
        "revision"
    ] == "document-sha"


def test_successful_card_recheck_releases_budget_without_slowing_first_documents(monkeypatch):
    document = {"id": "card", "url": "https://example.com/card", "kind": "model card"}
    monkeypatch.setattr(watch, "resolve_report", lambda row, *args: (row.get("report"), []))
    today = "2026-12-04"
    prior = {"release_url": "https://example.com/", "report": document}
    missing = {**prior, "report": None}
    for row, due in ((prior, "2026-12-11"), (missing, "2026-12-05")):
        watch.try_report(row, {}, None, today)
        assert row["retry_on"] == due
    watch.try_report(prior, {}, None, today, source_errors=["HTTP 503"])
    assert prior["retry_on"] == "2026-12-05"


def test_strict_preview_succeeds_when_the_only_work_is_clean_document_retries(monkeypatch, capsys):
    monkeypatch.setattr(watch, "read_catalog", lambda: [])
    monkeypatch.setattr(
        watch, "scan_reports", lambda *args, **kwargs: (
            [], [{
                "source": "report-retries", "deferred": 0,
                "queues": {"upgrade": {
                    "due": 2, "attempted": 2, "updated": 2, "with_warnings": 0, "oldest_due": "2026-11-18",
                }},
            }]
        )
    )
    monkeypatch.setattr("sys.argv", ["report_watch.py", "--vendor", "cloudflare", "--strict"])
    assert watch.main() == 0
    assert '"attempted": 2' in capsys.readouterr().out


def test_openbmb_changelog_discovers_final_moe_at_announcement_date(monkeypatch):
    config = json.loads(watch.SOURCES.read_text())["openbmb"]
    index = config["official"]
    base = "https://openbmb.cn"
    path = "/docs/en/models/minicpm-text/minicpm5-15b-a2.5b"
    final = "MiniCPM5-15B-A2.5B"
    legacy = "MiniCPM-V 4.6"
    legacy_path = "/docs/en/models/minicpm-v/minicpm-v-4.6"

    def entry(day, link, title, description):
        return (
            f'<div class="release_example"><div><time datetime="{day}">{day}</time></div>'
            f'<div><h3><a href="{link}">{title}</a></h3><p>{description}</p></div></div>'
        )

    listing = (
        entry("2026-12-04", path, final, f"{final} released: 15B total and 2.5B activated parameters.")
        + entry("2026-12-04", legacy_path, f"{legacy} API Service", f"API services for {legacy} are available.")
        + entry("2026-05-11", legacy_path, legacy, f"{legacy} is open source.")
    )
    fetched = []

    def body(url, _hosts):
        fetched.append(url)
        if url == index:
            return listing
        assert url == base + path
        return (
            f"<h1>{final}</h1><p>{final} is a 15B total parameter native agent model.</p>"
            f'<a href="https://huggingface.co/openbmb/{final}">Final</a>'
            f'<a href="https://huggingface.co/openbmb/{final}-SFT">SFT</a>'
            f'<a href="https://huggingface.co/openbmb/{final}-Base">Base</a>'
        )

    monkeypatch.setattr(watch, "body_text", body)
    monkeypatch.setattr(watch, "try_report", lambda *args, **kwargs: [])
    rows, seen, warnings, deferred = watch.scan_official(
        "openbmb", config, {}, {}, {}, "2026-12-01", "2026-12-04", 1, ArxivFixture([]),
    )
    assert fetched == [index, base + path]
    assert not warnings and deferred == 0
    assert len(rows) == 1
    assert rows[0]["model"] == final and rows[0]["released_on"] == "2026-12-04"
    assert rows[0]["total_parameters"] == 15_000_000_000
    assert seen[base + path] == "2026-12-04"


def test_openai_rss_retires_nonlaunch_retries_without_fetching(monkeypatch):
    index = "https://openai.com/news/rss.xml"
    news = "https://openai.com/index/introducing-gpt-6-2-astra"
    nonlaunch = "https://openai.com/index/gpt-6-research-post"
    case = "https://openai.com/business/customer-stories/example"
    bare = "https://openai.com/index/gpt-6-3"
    settings = {"official": index, "model_pattern": r"GPT-\d+(?:\.\d+)?(?: Astra)?", "org": "OpenAI",
                "hosts": ["openai.com"]}
    stale = {
        nonlaunch: {
            "stamp": "2026-11-24", "retry_on": "2026-12-05", "reason": "ValueError",
            "candidate": {"url": nonlaunch, "title": "GPT-6 models demonstrate a capability",
                          "date": "2026-11-24", "lastmod": ""},
        }
    }
    entries = [
        {"url": nonlaunch, "title": "GPT-6 models demonstrate a capability", "date": "2026-11-24"},
        {"url": case, "title": "Example launches work with GPT-6", "date": "2026-11-24"},
        {"url": news, "title": "Introducing GPT-6.2 Astra", "date": "2026-12-04"},
        {"url": bare, "title": "GPT-6.3", "date": "2026-12-04"},
    ]
    monkeypatch.setattr(watch, "official_entries", lambda *_: entries)

    def body(url, _hosts):
        assert url in (news, bare)
        return "<h1>Introducing GPT-6.2 Astra</h1>" if url == news else "<h1>GPT-6.3</h1>"

    monkeypatch.setattr(watch, "body_text", body)
    monkeypatch.setattr(watch, "try_report", lambda *a, **k: [])
    rows, seen, warnings, deferred = watch.scan_official(
        "openai", settings, {}, {}, {"seen": stale}, "2026-11-17", "2026-12-04", 2, ArxivFixture([]),
    )
    assert {(row["model"], row["released_on"]) for row in rows} == {
        ("GPT-6.2 Astra", "2026-12-04"), ("GPT-6.3", "2026-12-04"),
    }
    assert nonlaunch not in seen and case not in seen
    assert not warnings and not deferred


def test_verified_clairic_pin_replaces_only_its_own_floating_card():
    import json

    from report_catalog import read_catalog

    settings = json.loads(watch.SOURCES.read_text())
    evidence = json.loads(watch.SOURCES.with_name("report-backfill.json").read_text())
    baseline = {row["key"]: row for row in read_catalog()}
    for e in evidence["cloudflare"]:
        if e["model"] not in {"Clairic", "Clairic-flash"}:
            continue
        key = f"cloudflare/{e['model'].lower()}"
        existing = baseline[key]
        root = e["report"]["url"].split("/blob/", 1)[0]
        floating = {**existing, "report": {"id": root, "url": root, "kind": "model card"}}
        row, = watch.verified_releases(
            "cloudflare", settings["cloudflare"], {}, {key: floating}, [e], "2026-07-01", "2026-12-04",
        )
        assert row["report"]["id"] == root
        assert row["report"]["url"] == e["report"]["url"]
        assert row["report"]["revision"] == e["report"]["revision"]
        assert row["release_url"] == floating["release_url"]
        unpinned = {**e, "report": {"url": root, "kind": "model card"}}
        assert not watch.verified_releases(
            "cloudflare", settings["cloudflare"], {}, {key: row}, [unpinned], "2026-07-01", "2026-12-04",
        )
        unrelated = {"id": root + "-other", "url": root + "-other", "kind": "model card"}
        assert not watch.verified_model_card_pin(unrelated, e["report"])


def test_google_model_card_redirect_to_first_party_gemma_host():
    import pytest
    from report_sources import require_host, SourceValidationError

    hosts = set(json.loads(watch.SOURCES.read_text())["google"]["hosts"])
    require_host("https://gemma.ai/models/gemma-3n/model-card/", hosts)
    with pytest.raises(SourceValidationError):
        require_host("https://gemma.ai.example.org/models/gemma-3n/model-card/", hosts)
    with pytest.raises(SourceValidationError):
        require_host("http://gemma.ai/models/gemma-3n/model-card/", hosts)
