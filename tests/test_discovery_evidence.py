import json
from urllib.error import URLError

import pytest

import report_resolution
import report_watch
from report_store import Store
from test_reports import ArxivFixture, hub_row, titled_pdf

SOURCES = json.loads(report_watch.SOURCES.read_text())
DATES = ("2026-11-01", "2026-12-01")


def test_zcode_release_is_dated_deduplicated_and_not_an_app_mention(monkeypatch):
    html = """
    <span>Released Nov 24, 2026</span><h2>Release v4.1.0</h2><article>
    <li>GLM-5.4 is now available on Coding Plan</li><li>Updated support for GLM-5.3</li></article>
    <span>Released Nov 23, 2026</span><h2>Release v4.0.0</h2><article>
    <li><strong>GLM-5.4</strong> is now available on Coding Plan and pre-configured</li>
    <li>GLM-5.5 will be available with a subsequent update</li></article>
    """
    monkeypatch.setattr(report_watch, "body_text", lambda *_: html)
    config = {**SOURCES["zhipu"], "official": SOURCES["zhipu"]["zcode_changelog"]}
    rows, seen, errors, deferred = report_watch.scan_zcode("zhipu", config, {}, {}, {}, *DATES, 12, None)
    assert [(row["model"], row["released_on"], row["report"]) for row in rows] == [("GLM-5.4", "2026-11-23", None)]
    assert not errors and deferred == 0
    assert report_watch.scan_zcode("zhipu", config, {}, {}, {"seen": seen}, *DATES, 12, None)[0] == []
    monkeypatch.setattr(report_watch, "body_text", lambda *_: "<html>Access denied</html>")
    with pytest.raises(ValueError, match="ZCode release sections"):
        report_watch.scan_zcode("zhipu", config, {}, {}, {}, *DATES, 12, None)


@pytest.mark.parametrize("task", ["", "other"])
def test_untagged_sage_requires_exact_card_identity_and_purpose(monkeypatch, task):
    names = ("Sage-S2.1-Flash", "Sage-S2.2-Tools", "Sage-S2.3-Flash", "Sage-SciPerception")
    cards = {
        names[0]: "Sage S2.1 Flash is a scientific multimodal model built by Shanghai AI Laboratory.",
        names[1]: "This repository evaluates Sage S2.2 Tools, a generative model, against baselines.",
        names[2]: "Sage S2.3 Flash is a 1.5B language model.",
    }
    model_rows = [{**hub_row(name), "id": "internlm/" + name, "pipeline_tag": task} for name in names]
    monkeypatch.setattr(report_watch, "model_pages", lambda *_: model_rows)
    fetched = []

    def hf_card(url, revision, gated):
        assert revision == "a" * 40
        name = url.rsplit("/", 1)[-1]
        fetched.append(name)
        return cards[name]

    monkeypatch.setattr(report_watch, "hf_card", hf_card)
    config = {**SOURCES["internlm"], "minimum_total_parameters": 3_000_000_000}
    rows, _, errors, deferred = report_watch.scan_hub(
        "internlm", config, {}, {}, {}, *DATES, 12, ArxivFixture([])
    )
    assert fetched == list(names[:3])
    assert [r["model"] for r in rows] == [names[0]]
    assert not errors and deferred == 0


def test_untagged_card_failure_does_not_mark_revision_seen(monkeypatch):
    name = "Sage-S2.1-Flash"
    item = {**hub_row(name), "id": "internlm/" + name}
    monkeypatch.setattr(report_watch, "model_pages", lambda *_: [item])

    def timeout(*_):
        raise URLError("timeout")

    monkeypatch.setattr(report_watch, "hf_card", timeout)
    rows, seen, errors, deferred = report_watch.scan_hub(
        "internlm", SOURCES["internlm"], {}, {}, {}, *DATES, 12, ArxivFixture([])
    )
    assert rows == [] and deferred == 1 and errors == ["URLError"]
    assert seen[item["id"]]["stamp"] == item["sha"]


@pytest.mark.parametrize(("title", "label", "model", "accepted"), [
    ("GPT-6.2 System Card", "System Card", "GPT-6.2", True),
    ("GPT-6.2 Terra System Card", "System Card", "GPT-6.2", False),
    ("GPT-6.2 Astra System Card", "GPT-6.2 Sol System Card", "GPT-6.2 Sol", False),
    ("OpenAI Hugging Face Incident Technical Report", "GPT-6.2 Technical Report", "GPT-6.2", False),
    ("Alternate Technical Report", "Technical Report", "GPT-6.2", False),
])
def test_generic_pdf_uses_document_subject(monkeypatch, title, label, model, accepted):
    url = "https://cdn.openai.com/report.pdf"
    monkeypatch.setattr(report_resolution, "fetch", lambda *_: (titled_pdf(title), {}))
    report = report_resolution.vendor_document(url, label, model, {"cdn.openai.com"}, explicit=True)
    assert bool(report) is accepted


def test_repair_replaces_only_bad_row_association_and_survives_saved_state(tmp_path):
    fixes = json.loads(report_watch.SOURCES.with_name("report-document-repairs.json").read_text())
    catalog = {row["key"]: row for row in report_watch.read_catalog()}
    base = []
    for key, fix in fixes.items():
        url = fix["replaces"]
        base.append({**catalog[key], "report": {"id": url, "url": url, "kind": "technical report"}})
    with Store(str(tmp_path / "test.sqlite")).lock() as store:
        store.save(base)
        for expected_count in (2, 0):
            rows, summaries = report_watch.scan_reports(
                store, base, SOURCES, {}, ["openai"], *DATES, 12, backfill_only=True, repairs=fixes,
            )
            for row, old in zip(rows, base):
                assert row["report"]["kind"] == "system card"
                assert row["report"]["url"] == fixes[row["key"]]["report"]["url"]
                assert row["released_on"] == old["released_on"]
            assert sum(item["records"] for item in summaries) == expected_count
        assert all(saved["report"]["kind"] == "system card" for saved in store.releases())
