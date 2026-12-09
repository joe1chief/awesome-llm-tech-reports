"""Build or check the Phase 1 snapshot. It never writes to the catalog or Pages."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path

import yaml

from analytics.normalization.documents import build_documents
from analytics.normalization.grouping import Overrides, classify_groups, packaging
from analytics.normalization.institutions import PATH as INSTITUTION_PATH, indexes, load_institutions, resolve_publisher
from analytics.schemas import DisclosureTier, ModelVariant, Phase1Snapshot, ReleaseUnit


ROOT = Path(__file__).resolve().parents[2]
CATALOG = Path("data/catalog.json")
OVERRIDES = Path("data/overrides/release_unit_overrides.yaml")
OUT = Path("data/normalized")
AUDIT = Path("reports/phase1_audit.md")


class UniqueKeyLoader(yaml.SafeLoader):
    """Reject duplicate override rows instead of silently taking the last value."""


def unique_mapping(loader, node):
    result = {}
    for key, value in node.value:
        k = loader.construct_object(key)
        if not isinstance(k, str) or k in result:
            raise ValueError(f"Invalid or repeated override key: {k!r}")
        result[k] = loader.construct_object(value)
    return result


UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, unique_mapping)


def json_text(value, *, compact=False):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, allow_nan=False,
        indent=None if compact else 2, separators=(",", ":") if compact else None,
    ) + "\n"


def make_snapshot(root):
    content = (root / CATALOG).read_bytes()
    catalog = json.loads(content)
    if catalog.get("version") != 1 or not catalog.get("releases"):
        raise ValueError("Expected a nonempty v1 catalog")
    rows = sorted(catalog["releases"], key=lambda row: row["id"])
    overrides = Overrides.model_validate(yaml.load((root / OVERRIDES).read_text(), Loader=UniqueKeyLoader))
    assignment = classify_groups(rows, overrides)
    documents, doc_refs = build_documents(root, rows, overrides)
    variants, members, groups = [], defaultdict(list), {}
    for row in rows:
        rid, key = row["id"], row["key"]
        match = assignment[rid]
        unit_id = "ru:" + match.group.key
        if groups.setdefault(unit_id, match.group) != match.group:
            raise ValueError(f"Release identity collision: {unit_id}")
        variant = ModelVariant(
            variant_id=rid, catalog_key=key, name=row["model"], publisher=row["org"], released_on=row["released_on"],
            release_url=row["release_url"], release_unit_id=unit_id, variant_role=match.role,
            assignment_rule=match.rule, packaging=packaging(key), base_model=row.get("base_model"),
            document_id=doc_refs[rid],
        )
        variants.append(variant)
        members[unit_id].append(variant)
    units = [
        ReleaseUnit(
            release_unit_id=unit_id, name=group.name, publisher=group.publisher,
            first_catalog_date=min(v.released_on for v in members[unit_id]),
            variant_ids=[v.variant_id for v in members[unit_id]],
        )
        for unit_id, group in sorted(groups.items())
    ]
    return Phase1Snapshot(release_units=units, model_variants=variants, documents=documents), hashlib.sha256(content).hexdigest()


def table_cell(s):
    return s.replace("|", "\\|").replace("\n", " ")


def audit(snapshot, sha):
    variants = {v.variant_id: v for v in snapshot.model_variants}
    docs = {d.doc_id: d for d in snapshot.documents}
    by_doc = Counter(d.disclosure_tier for d in docs.values())
    by_variant = Counter(docs[v.document_id].disclosure_tier for v in variants.values())
    n = len(variants)
    units = len(snapshot.release_units)
    merged = sorted(
        (u for u in snapshot.release_units if len(u.variant_ids) > 1),
        key=lambda u: (-len(u.variant_ids), u.release_unit_id),
    )
    missing = sum(docs[v.document_id].url is None for v in variants.values())
    lines = [
        "# V2.0 Phase 1: repository audit and normalization",
        "",
        "## Audit completed before implementation",
        "",
        "- Repository baseline: main `e48522ef21acb5dbca5ba2e25f717614a45a753f` (443 tracked files).",
        "- The canonical source is `data/catalog.json` v1, not the generated site export. At baseline:",
        "  379 unique catalog rows, 375 linked reports, 4 without a report, 111 referenced archive PDFs.",
        "- `data/observatory/` separately holds the existing 32-concept taxonomy, 18 checked evidence records,",
        "  frozen corpus, experiments and research questions. No conversion or rewrite of those facts in this phase.",
        "- `report_catalog.py` builds and checks README, timeline, SVGs and `docs/data/models.json`;",
        "  `stage-report-snapshot.sh` stages the same validated snapshot. The frontend has no separate npm build.",
        "- The three Actions files cover refresh, read-only Observatory preview and Pages deployment.",
        "  Refresh cron remains `23 */8 * * *`; catalog publication precedes the isolated Observatory build;",
        "  Pages uploads validated `docs/`. The phase is a separate offline command, not a publication prerequisite.",
        "- Verified route/entry inventory: Catalog `/#archive`, Timeline `/timeline.html`, Compare dialog driven",
        "  by `docs/js/arena_compare.js`, Evidence matrix `/observatory/`, Concept landscape",
        "  `/observatory/landscape.html`, Source corpus `/observatory/corpus.html`, Technical briefs",
        "  `/observatory/topics.html`. They and the Dürer masthead/styles are not modified.",
        "",
        "## Current normalized snapshot",
        "",
        f"Catalog SHA-256: `{sha}`.",
        "",
        f"- {n} original catalog rows → {units} release units; {len(merged)} are multi-variant.",
        f"- {n}/{n} variant-to-unit and variant-to-document joins, 0 orphans.",
        f"- {len(docs)} document records including {missing} per-variant no-report placeholders."
        f" Local PDF hashes: {sum(d.content_sha256 is not None for d in docs.values())}."
        f" Recorded fetch dates: {sum(d.fetched_date is not None for d in docs.values())}.",
        "- Existing Observatory evidence, experiments and hypotheses are not copied into the normalized fact layer.",
        "  No adoption or non-adoption was inferred.",
        "",
        "| Disclosure tier | Document records | Catalog variants |",
        "| --- | ---: | ---: |",
    ]
    for tier in DisclosureTier:
        lines.append(f"| `{tier}` | {by_doc[tier]} | {by_variant[tier]} |")
    lines += [
        "",
        "A tier describes the disclosure recognizable from the catalog, not four-domain coverage or adoption.",
        "Tier 1 metadata candidates are not a claim that all architecture, data, ablations and evaluations were independently read.",
        "Tier 4 includes no link, URL-only catalog records, and ambiguous archived types; it does not assert that the upstream source is empty.",
        "A local hash pins referenced archived bytes, not necessarily current upstream contents. Acquisition dates stay null without evidence.",
        "",
        "## Largest merged groups (up to 15)",
        "",
        "| Release unit | Variants | Catalog names |",
        "| --- | ---: | --- |",
    ]
    for u in merged[:15]:
        label = "; ".join(table_cell(variants[rid].name) for rid in u.variant_ids)
        lines.append(f"| `{u.release_unit_id}` | {len(u.variant_ids)} | {label} |")
    lines += ["", "## Tier 4 catalog entries", "", "| Variant ID | Model | Reason |", "| --- | --- | --- |"]
    for vid, variant in sorted(variants.items()):
        d = docs[variant.document_id]
        if d.disclosure_tier == DisclosureTier.STUB_OR_EMPTY:
            lines.append(f"| `{vid}` | {table_cell(variant.name)} | {table_cell(d.tier_basis)} |")
    lines += [
        "", "## Reproduce and review", "", "```sh",
        "uv run python -m analytics.normalization.build_release_units",
        "uv run python -m analytics.normalization.build_release_units --check",
        "make check",
        "uv run python scripts/report_catalog.py build",
        "make observatory-check observatory-publish",
        "git diff --exit-code -- docs README.md data/catalog.json .github/workflows",
        "```", "",
        "Use exact catalog IDs in the override file. Do not silently merge similar family names,",
        "models that only share a report, or later releases. A singleton may be pending human adjudication.",
        "Nothing in Phase 1 reads the network or publishes an HTML or Pages change.", "",
    ]
    return "\n".join(lines)


def outputs(root):
    snapshot, sha = make_snapshot(root)
    data = snapshot.model_dump(mode="json", exclude_none=False)
    result = {}
    for collection in ("release_units", "model_variants", "documents"):
        result[OUT / f"{collection}.jsonl"] = "".join(json_text(row, compact=True) for row in data[collection])
    schema = Phase1Snapshot.model_json_schema()
    result[OUT / "schema.json"] = json_text({"$schema": "https://json-schema.org/draft/2020-12/schema", **schema})
    result[OUT / "manifest.json"] = json_text({
        "schema_version": 1, "catalog_sha256": sha,
        "overrides_sha256": hashlib.sha256((root / OVERRIDES).read_bytes()).hexdigest(),
        "counts": {name: len(rows) for name, rows in data.items()},
        "output_sha256": {path.name: hashlib.sha256(text.encode()).hexdigest() for path, text in result.items()},
    })
    result[AUDIT] = audit(snapshot, sha)
    return result, snapshot


def build(root=ROOT, *, check=False):
    result, snapshot = outputs(root)
    if check:
        stale = [str(p) for p, text in result.items() if not (root / p).is_file() or (root / p).read_bytes() != text.encode()]
        if stale:
            raise ValueError("Stale Phase 1 snapshot: " + ", ".join(stale))
    else:
        for p, content in result.items():
            path = root / p
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content.encode())
    return snapshot


def institution_bindings(snapshot, index):
    """A join keyed by release unit; keep unknown publishers and sealed inputs intact."""
    return [
        {"release_unit_id": unit.release_unit_id,
         "institution_id": org.institution_id if org else None,
         "publisher": org.label if org else unit.publisher}
        for unit in snapshot.release_units
        for org in [resolve_publisher(unit.publisher, "", index)]
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify checked-in snapshot without writing")
    parser.add_argument("--institution-map", action="store_true", help="print organization join without rewriting the snapshot")
    args = parser.parse_args()
    if args.institution_map:
        print(json_text(institution_bindings(make_snapshot(ROOT)[0], indexes(load_institutions(ROOT / INSTITUTION_PATH)))), end="")
        return
    snapshot = build(check=args.check)
    print(f"Phase 1: {len(snapshot.model_variants)} variants, {len(snapshot.release_units)} release units, "
          f"{len(snapshot.documents)} document records; zero orphans.")


if __name__ == "__main__":
    main()
