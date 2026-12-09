"""Active seed, frozen compatibility and jointly authored affiliation accounting."""

from dataclasses import replace
from pathlib import Path

import pytest

from analytics.extraction.pipeline import grouped_taxonomy
from analytics.extraction.taxonomy import SEED_PATH, TaxonomyError, load_taxonomy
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
    with pytest.raises(TaxonomyError, match="Short label"):
        load_taxonomy(broken)


def test_hydration_cache_joint_affiliations_and_legacy_dedup(tmp_path):
    raw = load_institutions(ROOT / PATH)
    rows = [replace(r, openalex_display_names=(r.label,)) for r in raw
            if r.institution_id in {"tsinghua", "zhipu", "vllm_project"}]
    assert resolve_publisher("Zhipu AI", "", indexes(rows)).institution_id == "zhipu"
    assert resolve_publisher("", "GLM", indexes(rows)).institution_id == "zhipu"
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
    assert m1["institution_ids"] == ["tsinghua", "vllm_project", "zhipu"]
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
