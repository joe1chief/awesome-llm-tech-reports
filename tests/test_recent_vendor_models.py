import json

import report_watch as watch
from report_catalog import portal_models, read_catalog
from report_parameters import configure_parameters
from report_store import Store
from test_reports import ArxivFixture

VENDORS = ["amazon", "minimax", "thinking_machines"]


def configured_sources():
    settings = json.loads(watch.SOURCES.read_text())
    configure_parameters(settings, watch.SOURCES.with_name("report-parameters.json"))
    return settings


def test_recent_model_backfill_preserves_existing_rows_and_document_kinds(tmp_path):
    settings = configured_sources()
    evidence = json.loads(watch.SOURCES.with_name("report-backfill.json").read_text())
    aliases = json.loads(watch.ALIASES.read_text())
    baseline = read_catalog()
    expected = {
        "amazon--amazon-ergo": ("2026-12-01", "system card", 1_100_000_000_000),
        "amazon--amazon-nova-2-5-sonic": ("2026-10-05", "system card", None),
        "minimax--minimax-m4": ("2026-12-04", "technical report", 2_740_000_000_000),
        "thinking_machines--tml-d24-varloop-research": ("2026-11-20", "model card", 26_400_000_000),
    }
    snapshots = []
    for _ in range(2):
        with Store(tmp_path / "verified.sqlite").lock() as store:
            rows, _ = watch.scan_reports(
                store, baseline, settings, aliases, VENDORS, "2026-07-01", "2026-12-04", 12,
                backfill=evidence, backfill_only=True,
            )
            cards = {row["id"]: row for row in portal_models(watch.project(rows, settings))["models"]}
            assert all(row["id"] in cards for row in baseline if row.get("report"))
            assert "thinking_machines--inkling-2-mini" in cards
            assert "thinking_machines--inkling-2-small" in cards
            assert all(
                (cards[key]["released_on"], cards[key]["report_kind"], cards[key].get("total_parameters"))
                == expected[key] for key in expected
            )
            assert "Open Weights" not in cards["minimax--minimax-m4"]["tags"]
            snapshots.append(cards)
    assert snapshots[0] == snapshots[1]


def test_official_indexes_find_ergo_and_m4_without_backfill(monkeypatch):
    settings = configured_sources()
    amazon = settings["amazon"]["official"]
    ergo = "https://www.aboutamazon.com/amazon-ergo"
    ir = settings["minimax"]["official"][0]
    m4 = "https://www.minimax.io/blog/m4"
    bodies = {
        amazon: f'<a href="{ergo}">Introducing Amazon Ergo</a>',
        ergo: (
            "<h1>Introducing Amazon Ergo</h1><p>Published: December 01, 2026</p>"
            + "<!--" + "x" * 2_100_000 + "-->"
        ),
        ir: f'<a href="{m4}">Blog Dec 04, 2026 MiniMax M4: The Intelligence Frontier. Introducing a model.</a>',
        m4: "<h1>MiniMax M4: The Intelligence Frontier</h1><p>December 04, 2026</p>",
    }
    large_fetches = []

    def bounded_fetch(url, hosts, limit):
        assert "www.aboutamazon.com" in hosts
        large_fetches.append((url, limit))
        return bodies[url].encode(), {}

    def normal_fetch(url, _hosts):
        assert url != ergo
        return bodies[url]

    monkeypatch.setattr(watch, "body_text", normal_fetch)
    monkeypatch.setattr(watch, "fetch", bounded_fetch)
    monkeypatch.setattr(watch, "try_report", lambda *args, **kwargs: [])
    for vendor, index, name, day in (
        ("amazon", amazon, "Amazon Ergo", "2026-12-01"), ("minimax", ir, "MiniMax M4", "2026-12-04"),
    ):
        rows, _, errors, deferred = watch.scan_official(
            vendor, {**settings[vendor], "official": index}, {}, {}, {},
            "2026-12-01", "2026-12-04", 4, ArxivFixture([]),
        )
        assert [(row["model"], row["released_on"]) for row in rows] == [(name, day)]
        assert errors == [] and deferred == 0
    assert large_fetches == [(ergo, 4_000_000)]


def test_thinking_machines_hub_discovery_preserves_official_research_date(monkeypatch):
    config = configured_sources()["thinking_machines"]
    name = "TML-d24-varloop-research"
    model_id = f"thinkingmachines/{name}"
    url = f"https://thinkingmachines.ai/model-card/{name.lower()}/"
    prior = {"key": f"thinking_machines/{name.lower()}", "id": "stable", "model": name, "released_on": "2026-11-20",
             "release_url": url, "org": config["org"]}
    models = [{
        "id": model_id, "createdAt": "2026-11-18", "modified": "2026-11-20",
        "sha": "2" * 40, "pipeline_tag": "image-text-to-text",
    }]

    def pages(owner, _since):
        assert owner == "thinkingmachines"
        return models

    monkeypatch.setattr(watch, "model_pages", pages)
    monkeypatch.setattr(watch, "hf_card", lambda *args: f"{name} is a multimodal research model.")
    monkeypatch.setattr(watch, "try_report", lambda *args, **kwargs: [])
    rows, _, errors, deferred = watch.scan_hub(
        "thinking_machines", config, {}, {prior["key"]: prior}, {},
        "2026-11-15", "2026-12-04", 4, ArxivFixture([]),
    )
    assert len(rows) == 1
    assert rows[0]["released_on"] == "2026-11-20"
    assert rows[0]["hub_url"] == f"https://huggingface.co/{model_id}"
    assert errors == [] and deferred == 0
