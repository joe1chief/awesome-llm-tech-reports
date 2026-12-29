import json
import re

from report_catalog import portal_models, read_catalog, validate
from report_parameters import configure_parameters
from report_store import Store
from report_watch import ALIASES, SOURCES, project, scan_reports


def assert_official_hub_card(report, repo, previous=None):
    assert report["kind"] == "model card"
    revision = report.get("revision")
    if revision:
        assert re.fullmatch(r"[0-9a-f]{40}", revision)
        assert report["url"] == f"{repo}/blob/{revision}/README.md"
    else:
        assert report["url"] == repo
    if previous and previous.get("revision"):
        assert report["revision"] == previous["revision"]
        assert report["url"] == previous["url"]


def test_november_evidence_replays_without_extra_packages_or_shifted_dates(tmp_path):
    config = json.loads(SOURCES.read_text())
    configure_parameters(config, SOURCES.with_name("report-parameters.json"))
    aliases = json.loads(ALIASES.read_text())
    backfill = json.loads(SOURCES.with_name("report-backfill.json").read_text())
    vendors = ["ricursive", "sber", "sensetime", "thinking_machines", "inclusionai", "preferred_networks", "nous"]
    dates = ("2026-11-01", "2026-12-01")
    db = str(tmp_path / "backfill.sqlite")
    baseline = read_catalog()
    projections = []
    for _ in range(2):
        with Store(db).lock() as store:
            rows, _ = scan_reports(
                store, baseline, config, aliases, vendors, *dates, 12,
                backfill=backfill, backfill_only=True,
            )
            projections.append({r["key"]: r for r in project(rows, config)})
    assert projections[0] == projections[1]
    data = projections[0]
    validate(list(data.values()))
    assert {row["key"] for row in baseline} <= data.keys()
    duo = data["inclusionai/duo-1-0-causal-base"]
    assert duo["report"]["kind"] == "model card" and duo["released_on"] == "2026-11-12"
    assert data["inclusionai/duo-1-0-distill"]["report"] is None
    inkling = data["thinking_machines/inkling-2-small"]
    assert inkling["released_on"] == "2026-11-05" and inkling["forms"] == ["Announced"]
    assert [(event["released_on"], event["forms"]) for event in inkling["release_events"]] == [
        ("2026-11-12", ["Open weights"])
    ]
    previous = {row["key"] for row in baseline if row["key"].startswith("preferred_networks/")}
    assert {k for k in data if k.startswith("preferred_networks/")} == previous | {
        "preferred_networks/plamo-3-translate-8b", "preferred_networks/plamo-3-translate-31b",
    }
    portal_ids = {model["id"] for model in portal_models(list(data.values()))["models"]}
    expected = {
        "ricursive/ripple-65b-preview", "sber/gigachat4-708b-a41b", "sber/gigachat4-37b-a4b",
        "sensetime/sensenova-loop-9b", "sensetime/sensenova-u1-6", "thinking_machines/inkling-2-small",
        "thinking_machines/inkling-2-mini", "inclusionai/duo-1-0-causal-base",
        "preferred_networks/plamo-3-translate-8b", "preferred_networks/plamo-3-translate-31b", "nous/arete-27b",
    }
    assert {data[key]["id"] for key in expected} <= portal_ids


def test_plamo_backfill_groups_quantized_weights_and_preserves_other_releases():
    vendor = "preferred_networks"
    config = json.loads(SOURCES.read_text())
    configure_parameters(config, SOURCES.with_name("report-parameters.json"))
    aliases = json.loads(ALIASES.read_text())
    backfill = json.loads(SOURCES.with_name("report-backfill.json").read_text())
    baseline = [
        {
            "key": f"{vendor}/{name.lower()}", "id": f"{vendor}--{name.lower()}", "model": name,
            "org": config[vendor]["org"], "release_url": f"https://huggingface.co/pfnet/{name}",
            "released_on": day, "report": None,
        }
        for name, day in [
            ("plamo-3-translate-8b-W4AFP8", "2026-10-27"),
            ("plamo-3-8b-fin-omni-exp1", "2026-12-09"),
        ]
    ]
    baseline[0]["base_model"] = "pfnet/plamo-3-translate-8b"
    with Store(":memory:").lock() as store:
        rows, _ = scan_reports(
            store, baseline, config, aliases, [vendor], "2026-11-01", "2026-12-01", 12,
            backfill=backfill, backfill_only=True,
        )
    published = {row["key"]: row for row in project(rows, config)}
    assert set(published) == {
        "preferred_networks/plamo-3-translate-8b", "preferred_networks/plamo-3-translate-31b",
        "preferred_networks/plamo-3-8b-fin-omni-exp1",
    }
    assert published["preferred_networks/plamo-3-translate-8b"]["released_on"] == "2026-11-05"
    assert published["preferred_networks/plamo-3-8b-fin-omni-exp1"]["released_on"] == "2026-12-09"


def test_november_followup_keeps_distinct_releases_and_preserves_the_catalog(tmp_path):
    config = json.loads(SOURCES.read_text())
    configure_parameters(config, SOURCES.with_name("report-parameters.json"))
    aliases = json.loads(ALIASES.read_text())
    backfill = json.loads(SOURCES.with_name("report-backfill.json").read_text())
    vendors = ["beipo", "inclusionai", "krafton"]
    baseline = read_catalog()
    snapshots = []
    for _ in range(2):
        with Store(str(tmp_path / "followup.sqlite")).lock() as store:
            rows, _ = scan_reports(
                store, baseline, config, aliases, vendors, "2026-11-01", "2026-12-01", 12,
                backfill=backfill, backfill_only=True,
            )
            snapshots.append({row["key"]: row for row in project(rows, config)})
    actual = snapshots[0]
    assert actual == snapshots[1]
    validate(list(actual.values()))
    assert {row["key"] for row in baseline} <= actual.keys()
    expected = {
        "beipo/northcua-pro": ("2026-11-03", "https://arxiv.org/abs/2611.02102v3"),
        "krafton/raon-1-mini": ("2026-11-25", "https://huggingface.co/KRAFTON/Raon-1-mini"),
        "inclusionai/duo-1-2-causal-base": ("2026-11-12", "https://huggingface.co/inclusionAI/Duo-1.2-causal-base"),
    }
    before = {row["key"]: row for row in baseline}
    visible_ids = {row["id"] for row in portal_models(list(actual.values()))["models"]}
    for key, (released_on, report_url) in expected.items():
        row = actual[key]
        assert row["released_on"] == released_on
        if report_url.startswith("https://huggingface.co/"):
            assert_official_hub_card(row["report"], report_url, before.get(key, {}).get("report"))
        else:
            assert row["report"]["url"] == report_url
        assert "Open weights" in row["forms"]
        assert row["id"] in visible_ids
    duo_key = "inclusionai/duo-1-0-causal-base"
    assert_official_hub_card(
        actual[duo_key]["report"], "https://huggingface.co/inclusionAI/Duo-1.0-causal-base",
        before.get(duo_key, {}).get("report"),
    )
    assert actual["inclusionai/duo-1-0-distill"]["report"] is None
    assert actual["inclusionai/duo-1-0-distill-quant"]["report"] is None
    assert "krafton/raon-1-mini-dflash2" not in actual
