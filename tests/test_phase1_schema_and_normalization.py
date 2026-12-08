import hashlib
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from analytics.normalization import build_release_units as phase1
from analytics.normalization.documents import arxiv_id, disclosed
from analytics.normalization.grouping import Overrides, classify_groups
from analytics.schemas import AdoptionFact, Concept, DisclosureTier, Evidence, Hypothesis, Phase1Snapshot


ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def generated():
    published = ROOT / phase1.OUT
    manifest = json.loads((published / "manifest.json").read_bytes())
    if hashlib.sha256((ROOT / phase1.CATALOG).read_bytes()).hexdigest() == manifest["catalog_sha256"]:
        return phase1.outputs(ROOT), True
    # The live eight-hour publisher is intentionally not coupled to this frozen
    # analytical snapshot. Keep testing the stored contracts and synthetic grouping.
    records = {k: [json.loads(line) for line in (published / f"{k}.jsonl").read_text().splitlines()]
               for k in ("release_units", "model_variants", "documents")}
    files = {phase1.OUT / k: (published / k).read_text() for k in manifest["output_sha256"]}
    return (files, Phase1Snapshot.model_validate(records)), False


def test_full_catalog_coverage_schemas_and_committed_manifest(generated):
    (files, snapshot), current = generated
    source = json.loads((ROOT / phase1.CATALOG).read_bytes())
    expected = {row["id"] for row in source["releases"]}
    if current:
        assert len(expected) == len(source["releases"]) == len(snapshot.model_variants)
        assert expected == {row.variant_id for row in snapshot.model_variants}
    assert sum(len(row.variant_ids) for row in snapshot.release_units) == len(snapshot.model_variants)
    assert all(row.disclosure_tier in DisclosureTier for row in snapshot.documents)
    assert not (snapshot.adoption_facts or snapshot.evidence or snapshot.hypotheses)
    schema = json.loads(files[phase1.OUT / "schema.json"])
    assert schema["$schema"].endswith("/2020-12/schema")
    assert set(schema["$defs"]) >= {
        "ReleaseUnit", "ModelVariant", "Document", "Concept", "Evidence", "AdoptionFact", "Experiment", "Hypothesis"
    }
    published = ROOT / phase1.OUT
    manifest = json.loads((published / "manifest.json").read_bytes())
    for name, digest in manifest["output_sha256"].items():
        assert hashlib.sha256((published / name).read_bytes()).hexdigest() == digest
    if current:
        for path, content in files.items():
            assert (ROOT / path).read_text() == content
    # A later live refresh advances catalog v1 without changing the independent Phase 1 receipt.


def test_named_groups_and_negative_controls(generated):
    (_, snapshot), _ = generated
    by_key = {v.catalog_key: v for v in snapshot.model_variants}

    def match(ref, expected):
        for key in expected:
            assert by_key[key].release_unit_id == by_key[ref].release_unit_id

    cohort = [
        ("nvidia/nemotron-labs-sigma-distill-3b-nfe2",
         ["nvidia/nemotron-labs-sigma-distill-8b-nfe16", "nvidia/nemotron-labs-sigma-distill-spec-8b"]),
        ("openbmb/minicpm5-15b-a2-5b",
         ["openbmb/minicpm5-15b-a2-5b-sft", "openbmb/minicpm5-15b-a2-5b-litert",
          "openbmb/minicpm5-15b-a2-5b-q4-k-m-lco-gguf"]),
        ("allenai/molmoweb-2", ["allenai/molmoweb2-9b-stage2", "allenai/molmoweb2-4b"]),
        ("inclusionai/ling-3-0-flash-base", ["inclusionai/ling-3-0-flash-base-midtrain"]),
        ("tencent/wemm-ecom-4b", ["tencent/wemm-ecom-35b-a3b", "tencent/wemm-ecom-9b"]),
        ("nvidia/nvidia-nemotron-labs-teacher-stem", ["nvidia/nvidia-nemotron-labs-teacher-competition-coding"]),
        ("tencent/hunyuan-hy4", ["tencent/hy4-fp8", "tencent/hy4-base"]),
    ]
    for key, expected in cohort:
        match(key, expected)
    separated = [
        ("inclusionai/ling-3-0-flash-base", "inclusionai/ling-3-0-tiny-base"),
        ("tencent/hunyuan-hy4", "tencent/hy4-flash"),
        ("moonshot/kimi-k3-1-pro", "nvidia/kimi-k3-nvfp4"),
        ("nvidia/nvidia-nemotron-labs-teacher-stem", "nvidia/nvidia-nemotron-labs-3-competitive-coding-550b-a55b-nvfp4"),
        ("nvidia/nemotron-labs-sigma-distill-3b-nfe2", "nvidia/nemotron-labs-sigma-3b"),
    ]
    for left, right in separated:
        assert by_key[left].release_unit_id != by_key[right].release_unit_id
    assert by_key["openbmb/minicpm5-15b-a2-5b-litert"].packaging == "litert"
    assert by_key["openbmb/minicpm5-15b-a2-5b-sft"].variant_role == "intermediate_stage"


def case(identifier, released="2026-01-01", url="https://example.com/paper"):
    return dict(id=identifier, key=f"house/{identifier}", model=identifier,
                released_on=released, org="House", release_url="https://example.com/release",
                report=dict(id=url, url=url, kind="technical report", highlights="Abstract"))


def test_order_independent_overrides_and_same_title_later_release():
    a, b = case("one-8b"), case("one-4b")
    unrelated = case("other-8b")
    late = case("one-64b", "2026-04-01", "https://example.com/followup")
    rows = [a, b, unrelated, late]
    normal = Overrides(version=1)
    assert classify_groups(rows, normal) == classify_groups(list(reversed(rows)), normal)
    result = classify_groups(rows, normal)
    assert result[a["id"]].group == result[b["id"]].group
    assert len({x.group for x in result.values()}) == 3
    override = Overrides.model_validate({
        "version": 1, "variants": {
            "one-4b": {"anchor_catalog_id": "one-4b", "reason": "separate release"},
            "other-8b": {"anchor_catalog_id": "one-4b", "reason": "correct source binding"},
        }
    })
    result = classify_groups(rows, override)
    assert result[a["id"]].group != result[b["id"]].group == result[unrelated["id"]].group
    with pytest.raises(ValueError, match="Unknown override"):
        classify_groups(rows[:-3], override)
    with pytest.raises(ValueError, match="repeated override key"):
        phase1.yaml.load("version: 1\nversion: 1\n", Loader=phase1.UniqueKeyLoader)


def test_disclosure_does_not_invent_metadata(generated):
    assert arxiv_id("https://arxiv.org/pdf/2611.30662v1.pdf") == "2611.30662v1"
    assert arxiv_id("https://example.com/abs/2611.30662v1") is None
    assert disclosed({"url": "https://example.com/paper", "kind": "technical report"}, None)[0] == DisclosureTier.STUB_OR_EMPTY
    assert disclosed({"url": "https://example.com/model-card.pdf", "kind": "archive", "highlights": "an abstract"}, None)[0] == DisclosureTier.MODEL_CARD
    (_, snapshot), current = generated
    for doc in snapshot.documents:
        if current and doc.archive_path is not None:
            with (ROOT / doc.archive_path).open("rb") as file:
                assert hashlib.file_digest(file, "sha256").hexdigest() == doc.content_sha256
        if not doc.url:
            assert not any([doc.arxiv_id, doc.fetched_date, doc.content_sha256])
    missing = sum(d.url is None for d in snapshot.documents)
    catalog = json.loads((ROOT / phase1.CATALOG).read_bytes())
    if current:
        assert missing == sum(not row["report"] for row in catalog["releases"])


def test_fact_layer_rejects_prediction_unverified_adoption_and_orphans(generated):
    (_, snapshot), _ = generated
    unit = snapshot.release_units[0]
    variant = next(v for v in snapshot.model_variants if v.variant_id == unit.variant_ids[0])
    document = next(d for d in snapshot.documents if d.doc_id == variant.document_id)
    concept = Concept(concept_id="p", canonical_name="Paged cache", domains=["algorithm", "infrastructure"], node_type="mechanism")
    evidence = Evidence(
        evidence_id="e", doc_id=document.doc_id, section_path=["Method"], page_or_anchor=1,
        verbatim_quote="  We use a paged cache.  ", extraction_method="manual",
        source_type="explicit_disclosure", verified_in_source=True, human_reviewed=False,
    )
    fact = AdoptionFact(fact_id="f", release_unit_id=unit.release_unit_id, concept_id="p",
                        evidence_ids=["e"], stance="adopted_production")
    h = Hypothesis(hypothesis_id="h", statement="Cache will scale.", proposed_on="2026-01-01",
                   falsification_criterion="Exceeds error budget")
    payload = snapshot.model_dump(mode="json")
    payload.update(concepts=[concept.model_dump()], evidence=[evidence.model_dump()],
                   adoption_facts=[fact.model_dump()], hypotheses=[h.model_dump()])
    checked = Phase1Snapshot.model_validate(payload)
    assert checked.evidence[0].verbatim_quote.startswith("  ")
    with pytest.raises(ValidationError):
        Phase1Snapshot.model_validate({**payload, "adoption_facts": [h.model_dump()]})
    with pytest.raises(ValidationError):
        AdoptionFact.model_validate({**fact.model_dump(), "stance": "not_adopted"})
    with pytest.raises(ValidationError, match="require verified disclosure"):
        Phase1Snapshot.model_validate({**payload, "evidence": [{**evidence.model_dump(),
                                      "source_type": "external_estimate"}]})
    other_docs = {v.document_id for v in snapshot.model_variants if v.release_unit_id == unit.release_unit_id}
    unrelated = next(d.doc_id for d in snapshot.documents if d.doc_id not in other_docs)
    with pytest.raises(ValidationError, match="require verified disclosure"):
        Phase1Snapshot.model_validate({**payload, "evidence": [{**evidence.model_dump(), "doc_id": unrelated}]})
    bad_members = payload["release_units"].copy()
    bad_members[0] = {**bad_members[0], "variant_ids": ["missing-variant"]}
    with pytest.raises(ValidationError, match="Unknown or repeated release membership"):
        Phase1Snapshot.model_validate({**payload, "release_units": bad_members})


def test_existing_site_still_builds_and_matches():
    from report_catalog import build

    built = build(check=True)
    assert Path("docs/data/models.json") in built
    assert Path("docs/timeline.html") in built
    home = (ROOT / "docs/index.html").read_text()
    for fragment in ('href="#archive"', 'href="timeline.html"', 'id="compare-trigger"', 'href="observatory/"',
                     'href="observatory/landscape.html"', 'href="observatory/corpus.html"', 'href="observatory/topics.html"'):
        assert fragment in home
    assert "durer-northern-sky-web.webp" in home
    assert 'cron: "23 */8 * * *"' in (ROOT / ".github/workflows/refresh-reports.yml").read_text()


def test_repeat_build_is_byte_identical_and_check_detects_staleness(tmp_path):
    src = tmp_path / phase1.CATALOG
    override_path = tmp_path / phase1.OVERRIDES
    override_path.parent.mkdir(parents=True)
    src.write_text(json.dumps({"version": 1, "releases": [case("demo-4b"), case("demo-8b")]}))
    override_path.write_text("version: 1\n")
    snap = phase1.build(tmp_path)
    assert len(snap.release_units) == 1
    paths = sorted((tmp_path / phase1.OUT).iterdir()) + [tmp_path / phase1.AUDIT]
    first = [path.read_bytes() for path in paths]
    phase1.build(tmp_path)
    assert [path.read_bytes() for path in paths] == first
    phase1.build(tmp_path, check=True)
    override_path.write_text(
        "version: 1\nvariants:\n  demo-4b:\n    anchor_catalog_id: demo-4b\n    reason: Separate event\n"
    )
    with pytest.raises(ValueError, match="Stale Phase 1 snapshot"):
        phase1.build(tmp_path, check=True)
    assert [path.read_bytes() for path in paths] == first
    assert len(phase1.build(tmp_path).release_units) == 2
