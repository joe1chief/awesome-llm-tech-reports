import json

from report_catalog import portal_models, read_catalog, validate
from report_parameters import configure_parameters
from report_store import Store
from report_watch import ALIASES, SOURCES, project, scan_reports


def test_verified_november_batch_is_distinct_and_replayable(tmp_path):
    config = json.loads(SOURCES.read_text())
    configure_parameters(config, SOURCES.with_name("report-parameters.json"))
    aliases = json.loads(ALIASES.read_text())
    backfill = json.loads(SOURCES.with_name("report-backfill.json").read_text())
    vendors = ["cloudflare", "deep_principle", "inclusionai", "nex_agi"]
    baseline = read_catalog()
    snapshots = []
    for _ in range(2):
        with Store(str(tmp_path / "verified.sqlite")).lock() as store:
            rows, _ = scan_reports(
                store, baseline, config, aliases, vendors, "2026-11-01", "2026-12-01", 12,
                backfill=backfill, backfill_only=True,
            )
            snapshots.append({row["key"]: row for row in project(rows, config)})

    actual = snapshots[0]
    assert actual == snapshots[1]
    validate(list(actual.values()))
    assert {row["key"] for row in baseline} <= actual.keys()
    portal = {row["id"]: row for row in portal_models(list(actual.values()))["models"]}
    expected = {
        "cloudflare/clairic": ("2026-11-18", 27_000_000_000, "model card"),
        "cloudflare/clairic-flash": ("2026-11-18", 9_000_000_000, "model card"),
        "deep_principle/hydrogen-1-0": ("2026-11-02", 753_000_000_000, "official technical page"),
        "inclusionai/invoker-render-1-0": ("2026-11-18", 33_120_000_000, "technical report"),
        "nex_agi/nex-n2-6": ("2026-11-11", 321_000_000_000, "model card"),
    }
    for key, (day, params, report_kind) in expected.items():
        row = actual[key]
        assert (row["released_on"], row["total_parameters"], row["report"]["kind"]) == (day, params, report_kind)
        assert "Open weights" in row["forms"]
        assert row["id"] in portal

    for name, revision in {
        "clairic": "2c161be5cc71bacd6605b99a8c07547e58cfa434",
        "clairic-flash": "36ad68b999560f56b57ef16a22180f8cb83c6d77",
    }.items():
        row = actual[f"cloudflare/{name}"]
        assert row["report"]["url"] == f"https://huggingface.co/Cloudflare/{name}/blob/{revision}/README.md"
        assert row["report"]["revision"] == revision
        assert row["release_url"] == "https://blog.cloudflare.com/open-clairic/"
    assert actual["inclusionai/invoker-render-1-0"]["release_url"].endswith("/CodeWorldModel/")
    assert actual["inclusionai/invoker-render-1-0"]["report"]["url"] == "https://arxiv.org/abs/2611.22925v2"
    assert not any(key.startswith("nex_agi/nex-n2-6-") for key in actual)
