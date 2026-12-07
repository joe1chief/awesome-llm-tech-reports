import json

from report_catalog import portal_models, read_catalog
from report_watch import ALIASES, SOURCES, verified_releases


PAPERS = {
    "2611.30662v1": ["WeMM-Ecom-4B", "WeMM-Ecom-9B", "WeMM-Ecom-35B-A3B"],
    "2611.26409v1": ["WeMM-Video-4B", "WeMM-Video-9B", "WeMM-Video-35BA3B"],
    "2611.27673v1": ["Hy-MT3-7B", "Hy-MT3-30B-A3B"],
    "2608.01662v2": ["LongCat-Flash-Lite-Sparse"],
    "2611.27365v1": ["WePocketModel1.0-4B"],
    "2611.14076v1": ["ZoomGain-4B", "ZoomGain-9B"],
    "2610.37037v1": ["ZwZ2-4B", "ZwZ2-9B", "ZwZ2-27B"],
    "2610.18860v1": ["AesCode-8B", "AesCode-32B"],
    "2608.28476v1": ["ContextPilot-E4B", "ContextPilot-8B", "ContextPilot-14B"],
    "2608.14221v1": ["MathForm-8B"],
    "2610.40747v1": ["Mage-VL-Cowork"],
}


def test_pdf_backfill_updates_only_listed_releases_without_new_models_or_dates():
    settings = json.loads(SOURCES.read_text())
    backfill = json.loads(SOURCES.with_name("report-backfill.json").read_text())
    aliases = json.loads(ALIASES.read_text())
    expected = {name: cite for cite, names in PAPERS.items() for name in names}
    existing = {
        r["key"]: {**r, "report": {"id": r["release_url"], "url": r["release_url"], "kind": "model card"}}
        for r in read_catalog() if r["model"] in expected
    }
    updated = []
    for vendor in sorted({r["key"].split("/")[0] for r in existing.values()}):
        entries = [x for x in backfill[vendor] if x["model"] in expected]
        upgraded = verified_releases(vendor, settings[vendor], aliases, existing, entries, "2026-12-06", "2026-12-07")
        assert not verified_releases(
            vendor, settings[vendor], aliases, {**existing, **{r["key"]: r for r in upgraded}},
            entries, "2026-12-06", "2026-12-07",
        )
        updated.extend(upgraded)
    assert {r["key"] for r in updated} == existing.keys()
    assert {r["model"] for r in updated} == expected.keys()
    assert len(updated) == len(expected) == 22
    assert len({r["report"]["id"] for r in updated}) == len(PAPERS) == 11
    models = {m["id"]: m for m in portal_models(updated)["models"]}
    for r in updated:
        source = existing[r["key"]]
        for field in ("id", "released_on", "release_url", "forms", "release_events"):
            assert r.get(field) == source.get(field)
        report = r["report"]
        assert report["kind"] == "technical report"
        assert models[r["id"]]["link"] == "https://arxiv.org/abs/" + expected[r["model"]]
