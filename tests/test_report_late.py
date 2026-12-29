import json
from urllib.error import URLError

import pytest

import report_late
import report_resolution
import report_watch as watch
from report_catalog import read_catalog, slug
from report_late import LATE_SOURCE
from report_parameters import configure_parameters
from report_sources import xml_entries
from report_store import Store
from test_reports import ArxivFixture, PAPER, SETTINGS, hub_row, release

TODAY = "2026-12-29"
VENDOR = "alibaba_qwen"
SOURCES = json.loads(watch.SOURCES.read_text())
configure_parameters(SOURCES, watch.SOURCES.with_name("report-parameters.json"))
OLD = {"kind": "model card", "id": "old", "url": "https://huggingface.co/Qwen/Qwen3-8B"}
LATE = {**PAPER, "date": "2026-12-13", "url": "https://arxiv.org/abs/2612.12345v1"}
CONFIG = {"org": "Alibaba", "hosts": []}


@pytest.mark.parametrize("vendor,repository", [
    ("beipo", "beipo-ai/NorthCUA-Pro"),
    ("cloudflare", "Cloudflare/clairic"),
    ("deep_principle", "deep-principle/Hydrogen-1.0"),
    ("krafton", "KRAFTON/Raon-1-mini"),
    ("nex_agi", "nex-agi/Nex-N2.6"),
    ("nous", "NousResearch/Arete-27B"),
    ("preferred_networks", "pfnet/plamo-3-translate-8b"),
    ("ricursive", "ricursiveAI/Ripple-65B-Preview"),
    ("sber", "ai-sage/GigaChat4-37B-A4B"),
    ("sensetime", "sensenova/SenseNova-Loop-9B"),
])
def test_hub_discovery_reuses_backfill_identity_and_revision(monkeypatch, vendor, repository):
    config = SOURCES[vendor]
    owner, name = repository.split("/")
    original = next(r for r in read_catalog() if r["key"] == f"{vendor}/{slug(name)}")
    assert config["hub"] == owner
    task = "" if vendor == "ricursive" else "text-generation"
    metadata = {**hub_row(name), "id": repository, "pipeline_tag": task}
    models = [
        {**metadata, "id": "other/" + name},
        {**metadata, "id": owner + "/Other-7B"},
        {**metadata, "id": repository + "-adapter"},
        {**metadata, "id": repository + "-reranker"},
        {**metadata, "id": repository + "-12B", "pipeline_tag": "text-classification"},
        metadata,
    ]
    calls = []
    monkeypatch.setattr(watch, "model_pages", lambda *_: models)
    monkeypatch.setattr(watch, "hf_card", lambda url, sha, gated: calls.append((url, sha)) or "")
    with Store(":memory:").lock() as store:
        for _ in range(2):
            rows, logs = watch.scan_reports(
                store, [original], SOURCES, {}, [vendor], "2026-07-01", TODAY, 1, arxiv=ArxivFixture([]),
            )
            assert logs[0]["status"] == "complete"
            row, = rows
            for field in ("key", "id", "released_on", "release_url", "report"):
                assert row[field] == original[field]
        assert store.source(f"{vendor}/hub")["seen"][repository] == "a" * 40
    assert calls == [("https://huggingface.co/" + repository, "a" * 40)]


def older(name="Qwen3-8B", document=OLD):
    return {
        **release(name), "key": f"{VENDOR}/{slug(name)}", "id": f"{VENDOR}--{slug(name)}",
        "released_on": "2026-07-10", "report": document,
    }


def test_scoped_hub_adds_new_models_only_with_task_or_generative_card_evidence(monkeypatch):
    items = [
        {**hub_row(name), "id": "Cloudflare/" + name, "pipeline_tag": task}
        for name, task in (
            ("clairic-2", "text-generation"), ("clairic-3", ""), ("clairic-4", ""),
            ("clairic-5", "text-generation"), ("clairic-1B", "text-generation"),
        )
    ]
    def card(url, *_):
        model = url.split("/")[-1]
        if model == "clairic-4":
            return "clairic-4 tokenizer for clairic-2"
        if model == "clairic-5":
            return "This is an unrelated model"
        return f"{model} is a generative language model. Its training uses long contexts and instruction tuning."
    monkeypatch.setattr(watch, "model_pages", lambda *_: items)
    monkeypatch.setattr(watch, "hf_card", card)
    with Store(":memory:").lock() as store:
        rows, _ = watch.scan_reports(
            store, [], SOURCES, {}, ["cloudflare"], "2026-07-01", TODAY, 12, arxiv=ArxivFixture([]),
        )
    assert {r["key"] for r in rows} == {"cloudflare/clairic-2", "cloudflare/clairic-3"}


def scan(store, rows, arxiv, day=TODAY, config=CONFIG, **kwargs):
    return watch.scan_reports(
        store, rows, {VENDOR: config}, {}, [VENDOR], "2026-07-01", day, 12, arxiv=arxiv, **kwargs,
    )


def test_family_events_check_explicit_variant_cells_and_survive_restart(tmp_path, monkeypatch):
    rows = [older(), older("Qwen3-32B", None), older("Qwen3-8B-Base")]
    papers = ArxivFixture([LATE])
    fetched = []

    def html(url, hosts):
        assert hosts == {"arxiv.org"}
        fetched.append(url)
        return """
        <p>Qwen3-32B is discussed here.</p>
        <table><caption>Benchmark results for model variants</caption><tr><td>Qwen3-32B</td></tr></table>
        <figure><table><tr><td><b>Qwen3-8B</b></td><td>Qwen3-32B baseline</td></tr></table>
        <figcaption>Table 1. Model configurations</figcaption></figure>
        """

    monkeypatch.setattr(report_late, "body_text", html)
    db = tmp_path / "state.sqlite"
    with Store(db).lock() as store:
        result, logs = scan(store, rows, papers)
        assert logs[-1]["updated"] == [rows[0]["key"]]
        assert {item["key"] for item in logs[-1]["review"]} == {r["key"] for r in rows[1:]}
        assert result[0]["report"]["url"] == LATE["url"]
        assert result[0]["released_on"] == rows[0]["released_on"]
        assert result[0]["release_url"] == rows[0]["release_url"]
        assert result[1:] == rows[1:]
        assert store.execute("SELECT count(*) FROM report_versions").fetchone()[0] == 1
    with Store(db).lock() as store:
        assert scan(store, rows, papers, "2026-12-30")[1][-1]["checked"] == 0
        assert scan(store, rows, papers, "2027-01-05")[1][-1]["events"] == 0
        assert len(papers.calls) == 2
        assert papers.calls[0]["search_query"] == (
            'ti:"Qwen3" AND (all:"Alibaba" OR ti:"technical report" OR ti:"tech report" OR ti:"white paper")'
        )
        assert fetched == ["https://arxiv.org/html/2612.12345v1"]
        papers.entries = [{**LATE, "url": LATE["url"][:-1] + "2"}]
        monkeypatch.setattr(report_late, "body_text", lambda *_: (
            "<table><caption>Our variants</caption><tr><td>Qwen3-32B</td></tr></table>"
        ))
        newer, logs = scan(store, rows, papers, "2027-01-12")
        assert logs[-1]["updated"] == [rows[1]["key"]]
        assert newer[1]["report"]["revision"] == "2"
        assert newer[0]["report"]["revision"] == "1"


def test_only_the_exact_model_and_affiliated_report_can_upgrade_without_html():
    paper = {**LATE, "title": "Qwen3-8B Technical Report"}
    entries = [
        {**paper, "url": "https://untrusted.example/abs/2612.00001v1"},
        {**paper, "url": "https://arxiv.org/abs/2612.00002v1", "affiliations": "NotAlibaba"},
        {**paper, "url": "https://arxiv.org/abs/2612.00003v1", "date": "2026-07-09"},
        {**paper, "url": "https://arxiv.org/abs/2612.00004v1", "lastmod": "2027-01-01"},
        {**paper, "url": "https://arxiv.org/abs/2612.00005v1", "title": "Qwen3-8B-Pro Technical Report"},
        paper,
    ]
    with Store(":memory:").lock() as store:
        result, logs = scan(store, [older(), older("Qwen3")], ArxivFixture(entries))
        assert result[0]["report"]["url"] == paper["url"]
        assert result[1]["report"] == OLD
        assert [item["missing"] for item in logs[-1]["review"]] == ["affiliation"]


@pytest.mark.parametrize("author,accepted", [("Qwen Team", True), ("Unofficial Qwen Team", False)])
def test_missing_atom_affiliation_requires_a_reviewed_paper_author(monkeypatch, author, accepted):
    paper = {**LATE, "affiliations": ""}
    html = (
        f'<div class="ltx_authors"><span class="ltx_personname">{author}</span></div>'
        '<p>Alibaba and <span class="ltx_personname">Qwen Team</span></p>'
        '<figure><figcaption>Model architecture of Qwen3 dense models.</figcaption>'
        '<table><tr><td>Qwen3-8B</td></tr></table></figure>'
    )
    monkeypatch.setattr(report_late, "body_text", lambda *_: html)
    config = {**CONFIG, "arxiv_authors": SOURCES[VENDOR]["arxiv_authors"]}
    with Store(":memory:").lock() as store:
        result, logs = scan(store, [older()], ArxivFixture([paper]), config=config)
    assert (result[0]["report"]["url"] == paper["url"]) is accepted
    assert bool(logs[-1]["review"]) is not accepted


def test_incremental_feed_uses_revision_date_and_preserves_paper_publication():
    entry, = xml_entries("""
        <feed><entry><link href="http://arxiv.org/abs/2606.12345v2"/>
        <title>Qwen3-8B Technical Report</title><affiliation>Alibaba</affiliation>
        <published>2026-06-01T00:00:00Z</published><updated>2026-12-28T00:00:00Z</updated></entry></feed>
    """)
    with Store(":memory:").lock() as store:
        result, _ = scan(store, [older()], ArxivFixture([entry]))
    assert result[0]["report"]["published_on"] == "2026-06-01"
    assert result[0]["report"]["revision"] == "2"


def test_failed_event_is_retried_without_advancing_seen_or_displacing_the_previous_document(monkeypatch):
    papers = ArxivFixture([{**LATE, "title": "Qwen3-8B Technical Report"}, {**LATE, "url": LATE["url"][:-1] + "2"}])
    rows = [older(), older("Qwen3-32B")]
    def timeout(*_):
        raise URLError("private query")
    monkeypatch.setattr(report_late, "body_text", timeout)
    with Store(":memory:").lock() as store:
        for day in ("2026-12-29", "2026-12-30"):
            result, logs = scan(store, rows, papers, day)
            assert result == rows and logs[-1]["report_lookup_errors"] == 1
            assert "private query" not in str(logs)
            assert not store.source(LATE_SOURCE)[VENDOR + "/arxiv/Qwen3"].get("seen")
        assert scan(store, rows, papers, "2026-12-31")[1][-1]["checked"] == 0
        monkeypatch.setattr(report_late, "body_text", lambda *_: "")
        assert scan(store, rows, papers, "2027-01-01")[1][-1]["updated"] == [rows[0]["key"]]


def test_old_queue_budget_rotation_and_exclusions():
    papers = ArxivFixture([])
    rows = [
        older(), older("Qwen4-8B"), older("Qwen5", {**OLD, "kind": "archive"}),
        older("Qwen6", {**OLD, "kind": "technical report"}), older("Qwen7", {**OLD, "file": "old.pdf"}),
        {**older("Qwen8"), "released_on": "2026-09-30", "report_checked_on": TODAY},
        {**older("Qwen9"), "retry_on": "2027-01-01"},
    ]
    with Store(":memory:").lock() as store:
        scan(store, rows, papers, backfill_only=True)
        scan(store, rows, papers, late_limit=0)
        assert not papers.calls
        for due in (2, 1, 0):
            result, logs = scan(store, rows, papers, late_limit=1)
            assert result == rows and logs[-1]["due"] == due
    assert len(papers.calls) == 2 and papers.calls[0] != papers.calls[1]


def test_new_hub_revision_can_upgrade_an_old_release_without_restarting_daily_scans(monkeypatch):
    model = {**hub_row("Qwen3-8B"), "createdAt": "2026-07-09", "modified": TODAY}
    config = {**SETTINGS, "official": "", "group_sizes": False}
    monkeypatch.setattr(watch, "model_pages", lambda *_: [model])
    monkeypatch.setattr(watch, "hf_card", lambda *_: "Qwen3-8B\nhttps://arxiv.org/abs/2612.12345")
    papers = ArxivFixture([{**LATE, "title": "Qwen3-8B Technical Report"}])
    with Store(":memory:").lock() as store:
        store.save([], VENDOR + "/hub", {"watermark": "2026-12-28", "seen": {model["id"]: "b" * 40}})
        result, _ = scan(store, [older()], papers, config=config)
        assert result[0]["report"]["url"] == LATE["url"]
        assert result[0]["released_on"] == "2026-07-10" and "retry_on" not in result[0]
        scan(store, [older()], papers, config=config)
        assert len(papers.calls) == 1


def test_official_document_event_cannot_move_a_hub_launch(monkeypatch):
    row = older("Qwen3", None)
    config = {**SETTINGS, "hub": ""}
    url = "https://qwen.ai/qwen3-technical-report"
    entry = {
        "title": "Qwen3 Technical Report", "url": url, "date": "2026-12-28",
        "body": "<h1>Qwen3 Technical Report</h1>",
    }
    monkeypatch.setattr(watch, "official_entries", lambda *_: [entry])
    with Store(":memory:").lock() as store:
        result, _ = scan(store, [row], ArxivFixture([LATE]), config=config)
        assert result[0]["report"]["url"] == LATE["url"]
        for field in ("key", "release_url", "released_on", "id"):
            assert result[0][field] == row[field]
        assert "retry_on" not in result[0]


def test_github_late_event_reads_only_the_pinned_approved_link_and_skips_unchanged_heads(monkeypatch):
    config = {**CONFIG, "publisher_documents": {"Qwen3-8B": {"github_repo": "Qwen/Qwen3", "path": "report.pdf"}}}
    sha = "b" * 40
    calls = []

    def fetch(url, hosts, limit):
        calls.append(url)
        if url == "https://api.github.com/repos/Qwen/Qwen3/commits/HEAD":
            return json.dumps({"sha": sha}).encode(), {}
        assert url.startswith(f"https://raw.githubusercontent.com/Qwen/Qwen3/{sha}/")
        if url.endswith("README.md"):
            return b"[Report](report.pdf)", {}
        assert url.endswith("/report.pdf")
        return b"%PDF-1.7\nfixture\n%%EOF", {}

    monkeypatch.setattr(report_resolution, "fetch", fetch)
    monkeypatch.setattr(report_resolution, "pdf_evidence", lambda _: (["Qwen3-8B Technical Report"], ""))
    with Store(":memory:").lock() as store:
        result, _ = scan(store, [older()], ArxivFixture([]))
        assert result == [older()]
        result, logs = scan(store, [older()], ArxivFixture([]), config=config)
        assert result[0]["report"]["kind"] == "technical report"
        assert logs[-1]["events"] == 1 and len(calls) == 3
        assert scan(store, [older()], ArxivFixture([]), "2027-01-05", config=config)[1][-1]["events"] == 0
        assert len(calls) == 4
        sha = "c" * 40
        _, logs = scan(store, [older()], ArxivFixture([]), "2027-01-12", config=config)
        assert logs[-1]["events"] == 1 and not logs[-1]["updated"]
        assert len(calls) == 7


def test_cli_reports_unverified_variants_and_distinguishes_lookup_failure(monkeypatch, tmp_path, capsys):
    row = next(r for r in read_catalog() if r["key"] == "cloudflare/clairic-flash")
    paper = {**LATE, "title": "Clairic Technical Report", "affiliations": "Cloudflare"}
    arxiv = ArxivFixture([paper])
    monkeypatch.setattr(watch, "read_catalog", lambda: [row])
    monkeypatch.setattr(watch, "model_pages", lambda *_: [])
    monkeypatch.setattr(watch, "Arxiv", lambda: arxiv)
    monkeypatch.setattr(report_late, "body_text", lambda *_: "<p>Clairic Flash</p>")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    monkeypatch.setattr("sys.argv", [
        "report_watch.py", "--vendor", "cloudflare", "--until", "2027-03-01", "--strict", "--late-limit", "1",
    ])
    assert watch.main() == 0
    output = json.loads(capsys.readouterr().out)
    assert not output["changes"] and not output["removed"]
    assert output["sources"][-1]["review"][0]["key"] == row["key"]
    assert f"[{row['key']}]({paper['url']})" in (tmp_path / "summary.md").read_text()
    arxiv.entries = [{"title": "Error"}]
    assert watch.main() == 1
    assert json.loads(capsys.readouterr().out)["sources"][-1]["report_lookup_errors"] == 1
