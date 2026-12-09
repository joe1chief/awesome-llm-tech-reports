"""Active seed, frozen compatibility and jointly authored affiliation accounting."""

from dataclasses import replace
from pathlib import Path

from analytics.extraction.pipeline import grouped_taxonomy
from analytics.extraction.taxonomy import SEED_PATH, load_taxonomy
from analytics.normalization.institutions import PATH, indexes, load_institutions, resolve_publisher
from analytics.signals.ingest_openalex import enrich, hydrate_institutions
from analytics.signals.map_concepts import aggregate_features, match_concepts

ROOT = Path(__file__).resolve().parents[1]
NOW = "2026-12-09T04:00:00Z"


def test_active_fields_and_disambiguation(tmp_path):
    tax = load_taxonomy(ROOT / SEED_PATH)
    assert len(tax["concepts"]) == 91
    assert len(tax["problem_groups"]) == 22
    contract = next(r for r in grouped_taxonomy(tax["concepts"], extended=True)["long_context_attention"]
                    if r["concept_id"] == "dynamic_sparse_attention")
    assert set(contract) == {"concept_id", "canonical_name", "aliases", "node_type", "definition"}
    assert contract["definition"].startswith("Uses a lightweight scoring indexer")
    assert "dynamic_sparse_attention" in match_concepts(tax, "DSA for sparse attention", "")
    for title, abstract in [
        ("DSA for sparse attention", "Digital subtraction angiography in neuroradiology."),
        ("DSA", "Data structures and algorithms."),
        ("Timing DSA", "Digital signature algorithm used in cryptography."),
        ("DSA", "Unknown context."),
    ]:
        assert "dynamic_sparse_attention" not in match_concepts(tax, title, abstract)
    assert "post_training_quantization" in match_concepts(tax, "W8A8 quantization of inference weights", "")
    broken = tmp_path / "seed.yaml"
    broken.write_text((ROOT / SEED_PATH).read_text().replace('["PTQ", "AWQ", "GPTQ", "W8A8"]', '["PTQ", "AWQ", "GPTQ"]'))
    # A four-character suggestion is linted as a warning and is inert without a guard.
    assert "post_training_quantization" not in match_concepts(
        load_taxonomy(broken), "W8A8 quantization of inference weights", "")


def test_hydration_cache_joint_affiliations_and_legacy_dedup(tmp_path):
    raw = load_institutions(ROOT / PATH)
    rows = [replace(r, openalex_display_names=("Zhipu AI" if r.institution_id == "zhipu_ai" else r.label,)) for r in raw
            if r.institution_id in {"tsinghua", "zhipu_ai", "vllm_project"}]
    assert resolve_publisher("Zhipu AI", "", indexes(rows)).institution_id == "zhipu_ai"
    assert resolve_publisher("", "GLM", indexes(rows)).institution_id == "zhipu_ai"
    assert resolve_publisher("A different lab", "GLM", indexes(rows)) is None

    class Provider:
        asked = []

        def institutions(self, name):
            self.asked.append(name)
            match = {"Tsinghua University": "I123", "Zhipu AI": "I321"}.get(name)
            return ([{"id": match, "display_name": name}] if match else []), True

    cache = tmp_path / "institution_id_cache.json"
    provider = Provider()
    frontier, first = hydrate_institutions(rows, provider, cache)
    again, second = hydrate_institutions(rows, provider, cache)
    assert first["resolved"] == 2 and second["cache_hits"] == 3
    assert len(provider.asked) == 3 and again == frontier
    assert not any(name in cache.read_text() for name in provider.asked)
    p1 = {"arxiv_id": "2612.12345", "title": "An Example Concept", "abstract": "",
          "published_v1_date": "2026-12-01", "updated_at": "2026-12-01T00:01:00Z", "observed_at": NOW}
    w1 = {"id": "W123", "authorships": [
        {"institutions": [{"id": "I123", "display_name": "Tsinghua University"}]},
        {"institutions": [{"id": "I321", "display_name": "Zhipu AI"}, {"id": "I123", "display_name": "Tsinghua University"}],
         "raw_affiliation_strings": ["vLLM Project"]}]}
    m1 = enrich(p1, w1, "arxiv_id", frontier, observed_at=NOW)
    assert m1["institution_ids"] == ["tsinghua", "vllm_project", "zhipu_ai"]
    p2 = {**p1, "arxiv_id": "2612.12346"}
    m2 = {"arxiv_id": p2["arxiv_id"], "observed_at": NOW, "institutions": [{"id": "I123", "frontier": False}]}
    concepts = [{"concept_id": "example", "canonical_name": "An Example Concept", "aliases": []}]
    result, = aggregate_features(concepts, [p1, p2], [m1, m2], since="2026-12-01", as_of=NOW)
    assert result["unique_institutions_6m"] == 3
    assert result["frontier_lab_paper_share_6m"] == .5


def test_openalex_cohort_filter_does_not_drop_joint_authors():
    from datetime import date

    from analytics.signals.ingest_openalex import ingest

    paper = {"arxiv_id": "2612.12345", "published_v1_date": "2026-12-01", "version": 1}
    work = {"id": "W123", "doi": "10.48550/arxiv.2612.12345", "authorships": [
        {"institutions": [{"id": "I12", "display_name": "A"}, {"id": "I13", "display_name": "B"}]}]}

    class Provider:
        requests = 1

        def works(self, query, *, max_pages):
            assert query == {"filter": "doi:https://doi.org/10.48550/arxiv.2612.12345,institutions.id:I12"}
            return [work], True

    rows, _ = ingest([paper], [], ({"I12": "A"}, {}), Provider(),
                     since=date(2026, 12, 1), until=date(2026, 12, 9),
                     now=lambda: NOW, institution_ids=["I12"])
    assert rows[0]["institution_ids"] == ["I12", "I13"]


def test_full_registry_distinguishes_org_mentions_and_git_owners(tmp_path):
    rows = load_institutions(ROOT / PATH)
    assert len(rows) == 55 and all(not r.openalex_ids for r in rows)

    class NoCall:
        def institutions(self, name):
            raise AssertionError(name)

    frontier, _ = hydrate_institutions(rows, NoCall(), tmp_path / "ids.json", max_lookups=0)
    paper = {"arxiv_id": "2612.12345", "abstract": "Code: https://github.com/THUDM/GLM"}
    raw = ("Tsinghua University; Zhipu AI, Beijing",
           "University of California, Berkeley; vLLM Project",
           "DeepSeek AI, Hangzhou; Moonshot AI, Beijing; MiniMax AI, Shanghai; StepFun, Shanghai",
           "Anthropic, San Francisco; xAI, Palo Alto")
    work = {"id": "W123", "authorships": [{"raw_affiliation_strings": list(raw)},
            {"institutions": [{"id": "I123", "display_name": "Tsinghua University"}]}]}
    receipt = enrich(paper, work, "arxiv_id", frontier, observed_at=NOW)
    assert receipt["institution_ids"] == [
        "anthropic", "deepseek", "minimax", "moonshot_ai", "stepfun",
        "tsinghua", "uc_berkeley", "vllm_project", "xai", "zhipu_ai",
    ]
    assert receipt["code_repository_institution_ids"] == ["tsinghua", "zhipu_ai"]
    negative = {"id": "W125", "authorships": [{"raw_affiliation_strings": [
        "Meta AI metamaterials", "Apple Inc. orchard apple tree", "Amazon Science rainforest",
        "Ant Group ant colony", "ByteDance Seed plant seed", "XAI framework explainable AI",
        "Minimax game theory", "Anthropic principle"
    ]}]}
    assert enrich(paper, negative, "arxiv_id", frontier, observed_at=NOW)["institution_ids"] == []
    no_aff = enrich(paper, {"id": "W126"}, "arxiv_id", frontier, observed_at=NOW)
    assert no_aff["institution_ids"] == [] and no_aff["code_repository_institution_ids"]


def test_hydration_resumes_per_name_and_uses_all_unique_ids(tmp_path):
    rows = [r for r in load_institutions(ROOT / PATH) if r.institution_id == "nyu_cornell"]
    cache = tmp_path / "ids.json"

    class Stub:
        def __init__(self):
            self.calls = []

        def institutions(self, name):
            self.calls.append(name)
            return [{"id": "I21" if name == "New York University" else "I22", "display_name": name},
                    {"id": "I23", "display_name": "Related (not exact)"}], True

    a = Stub()
    first, report = hydrate_institutions(rows, a, cache, max_lookups=1)
    assert len(first.by_provider) == len(a.calls) == report["deferred"] == 1
    b = Stub()
    second, report = hydrate_institutions(rows, b, cache, max_lookups=1)
    assert len(second.by_provider) == 2 and b.calls == ["Cornell University"] and report["cache_hits"] == 1
    c = Stub()
    again, report = hydrate_institutions(rows, c, cache, max_lookups=1)
    assert again == second and not c.calls and report["cache_hits"] == 2


def test_frontier_share_excludes_old_receipts_and_uses_current_tier():
    concepts = [{"concept_id": "example", "canonical_name": "Example Concept", "aliases": []}]
    common = {"title": "Example Concept", "abstract": "", "published_v1_date": "2026-12-01",
              "updated_at": "2026-12-01T00:01:00Z", "observed_at": NOW}
    p1, p2 = ({**common, "arxiv_id": aid} for aid in ("2612.12345", "2612.12346"))
    old = {"arxiv_id": p1["arxiv_id"], "observed_at": NOW, "institution_ids": ["old_slug"],
           "institutions": [{"id": "I21", "institution_id": "old_slug", "frontier": True}]}
    new = {"arxiv_id": p2["arxiv_id"], "observed_at": NOW, "institution_ids": ["tsinghua", "vllm_project"],
           "institution_registry_sha256": "current", "institutions": [{"id": "I21", "institution_id": "tsinghua"}]}
    args = dict(since="2026-12-01", as_of=NOW, flagship_slugs={"vllm_project"}, institution_registry_sha256="current")
    old_only, = aggregate_features(concepts, [p1, p2], [old], **args)
    combined, = aggregate_features(concepts, [p1, p2], [old, new], **args)
    assert old_only["frontier_lab_paper_share_6m"] is None
    assert combined["frontier_lab_paper_share_6m"] == 1
    assert combined["coverage"]["frontier_affiliation_papers_6m"] == 1
    assert combined["unique_institutions_6m"] == 2
