import json

import pytest

import report_watch
from report_catalog import portal_models
from report_store import Store


@pytest.mark.parametrize("backfill_only", [True, False])
def test_m4_upgrades_existing_launch_page_without_claiming_weights(tmp_path, monkeypatch, backfill_only):
    settings = json.loads(report_watch.SOURCES.read_text())
    backfill = json.loads(report_watch.SOURCES.with_name("report-backfill.json").read_text())
    backfill = {"minimax": [e for e in backfill["minimax"] if e["model"] == "MiniMax M4"]}
    aliases = json.loads(report_watch.ALIASES.read_text())
    key = "minimax/minimax-m4"
    blog = "https://www.minimax.io/blog/m4"
    baseline = {
        "key": key,
        "id": "minimax--minimax-m4",
        "model": "MiniMax M4",
        "org": "MiniMax",
        "released_on": "2026-12-04",
        "release_url": blog,
        "forms": ["Open weights"],
        "report": {
            "id": blog,
            "url": blog,
            "kind": "official technical page",
            "highlights": "MiniMax M4 launch announcement.",
        },
    }
    # Simulate a regular official scan seeing the misleading launch wording again.
    def rescan(_vendor, _config, _aliases, rows, *_rest):
        assert rows[key]["report"]["kind"] == "technical report"
        return [{**rows[key], "forms": ["Open weights"]}], {}, [], 0

    monkeypatch.setattr(report_watch, "scan_hub", lambda *_: ([], {}, [], 0))
    monkeypatch.setattr(report_watch, "scan_official", rescan)
    # The PDF calls the model open-weight, but weights are not yet downloadable.
    def extract_pdf(row, *_args):
        assert row["key"] == key
        return ({
            **row["report"],
            "id": "https://github.com/MiniMax-AI/MiniMax-M4/document/docs/MiniMax_M4_Technical_Report.pdf",
            "rank": 0,
            "highlights": "MiniMax M4 is an open-weight multimodal model.",
        }, [])

    monkeypatch.setattr(report_watch, "body_text", lambda *_: "")
    monkeypatch.setattr(report_watch, "resolve_report", extract_pdf)
    with Store(str(tmp_path / "m4.sqlite")).lock() as store:
        rows, health = report_watch.scan_reports(
            store, [baseline], settings, aliases, ["minimax"], "2026-12-06", "2026-12-07", 8,
            backfill=backfill, backfill_only=backfill_only,
        )
        replay, _ = report_watch.scan_reports(
            store, [baseline], settings, aliases, ["minimax"], "2026-12-06", "2026-12-07", 8,
            backfill=backfill, backfill_only=True,
        )
    assert not any(source.get("status") == "failed" for source in health)
    if not backfill_only:
        assert any(source["source"].startswith("minimax/official:") and source["records"] for source in health)
    row, = [row for row in report_watch.project(rows, settings) if row["model"] == "MiniMax M4"]
    assert row == next(item for item in report_watch.project(replay, settings) if item["key"] == key)
    assert (row["key"], row["id"], row["released_on"], row["release_url"]) == (
        key, baseline["id"], "2026-12-04", blog,
    )
    report = row["report"]
    expected_url = (
        "https://raw.githubusercontent.com/MiniMax-AI/MiniMax-M4/"
        "d9eb072eccf724f68ad96c53d0a57cd887d4843c/docs/MiniMax_M4_Technical_Report.pdf"
    )
    assert report["kind"] == "technical report"
    assert report["url"] == expected_url
    assert report["revision"] == "8d14062842a6b46df5cb45d5a0488183210a3e52f0ac52277183ff4cc72a8e3e"
    model, = portal_models([row])["models"]
    assert model["link"] == expected_url
    assert "Open Weights" not in model["tags"]
    assert row["weights_status"] == "not_yet_released"
    # Later release evidence takes precedence over the launch-time status.
    later = {**row, "release_events": [{
        "released_on": "2026-12-12",
        "release_url": blog,
        "forms": ["Open weights"],
    }]}
    assert "Open Weights" in portal_models([later])["models"][0]["tags"]
