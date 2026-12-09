from pathlib import Path

from analytics.extraction.taxonomy import load_taxonomy
from analytics.signals.map_concepts import aggregate_features, citation_velocity_pit, match_concepts


TAX = load_taxonomy(Path("data/taxonomy/seed_taxonomy_phase2_v1.yaml"))
DSA = "learned_top_k_token_attention"
MOE = "sparse_mixture_of_experts"
PD = "prefill_decode_disaggregation"


def concept(concept_id, label, *aliases, domains=("algorithm",)):
    return {"concept_id": concept_id, "canonical_name": label, "aliases": list(aliases), "domains": list(domains)}


def paper(identifier, title, *, v1="2025-01-02", update="2025-01-02T10:00:00Z",
          observed="2025-01-02T12:00:00Z", abstract=""):
    return {"arxiv_id": identifier, "title": title, "abstract": abstract, "published_v1_date": v1,
            "updated_at": update, "observed_at": observed}


def one(rows, concept_id, month):
    return next(x for x in rows if x["concept_id"] == concept_id and x["month"] == month)


def test_short_acronyms_require_local_positive_context_and_reject_cross_domain_senses():
    assert DSA in match_concepts(TAX, "DSA", "We speed up sparse attention for long-context inference.")
    assert DSA in match_concepts(TAX, "DeepSeek sparse attention", "")
    assert DSA not in match_concepts(TAX, "Digital subtraction angiography (DSA) uses sparse attention", "")
    assert DSA not in match_concepts(TAX, "DSA is an introductory course",
                                     "Data Structures and Algorithms are studied in algorithms classrooms.")
    assert DSA not in match_concepts(TAX, "xDSA speeds sparse attention", "")
    assert MOE in match_concepts(TAX, "MoE improves expert routing", "")
    terms = [concept("pd", "Prefill and decode separation", "PD"),
             concept("rl", "Policy training via reinforcement", "RL"),
             concept("fp4", "Generic four-bit floating point", "FP4"),
             concept("unknown", "Unknown mechanism", "XYZ")]
    assert match_concepts(terms, "PD for prefill and decoding. RL policy search. FP4 quantization with XYZ.", "") == {
        "pd", "rl", "fp4",
    }
    assert not match_concepts(terms, "Parkinson's disease PD; RL means return loss; FP4 is a printer model.", "")


def test_citations_exclude_entire_cutoff_year_even_for_year_end_and_future_receipts():
    class FutureBucket(dict):
        def get(self, key, default=None):
            assert key != "cited_by_count", "Future citation count was read"
            return super().get(key, default)

    meta = {"observed_at": "2025-02-10T00:00:00Z", "cited_by_count": 99999,
            "counts_by_year": [{"year": 2022, "cited_by_count": 2}, {"year": 2023, "cited_by_count": 3},
                               {"year": 2024, "cited_by_count": 4}, FutureBucket(year=2025, cited_by_count=500),
                               FutureBucket(year=2026, cited_by_count=500)]}
    assert citation_velocity_pit(meta, "2025-12-31") == 3
    assert citation_velocity_pit(meta, "2025-02-09") is None
    missing = {k: v for k, v in meta.items() if k != "counts_by_year"}
    assert citation_velocity_pit(missing, "2025-12-31") is None


def test_revision_observation_and_intraday_cutoff_guard_historical_features():
    c = [concept("mechanism", "Sparse token indexing", "DSA")]
    source = [paper("2501.00001", "Unrelated architecture"),
              paper("2501.00001v2", "Sparse token indexing", update="2025-03-01T01:00:00Z",
                    observed="2025-03-01T11:00:00Z"),
              paper("2501.00002", "Sparse token indexing", update="2025-01-03T00:00:00Z",
                    observed="2025-03-01T12:00:00Z", v1="2025-01-03"),
              paper("2501.00003", "Sparse token indexing", update="2025-03-20T00:00:00Z",
                    observed="2025-01-02T12:00:00Z")]
    historic = aggregate_features(c, source, as_of="2025-03-01T11:30:00Z", since="2025-01-01")
    assert one(historic, "mechanism", "2025-01")["paper_count_m"] == 0
    latest = one(historic, "mechanism", "2025-03")
    assert latest["coverage_papers_known"] == latest["paper_count_6m"] == 1
    assert latest["as_of"] == "2025-03-01" and latest["observed_cutoff"] == "2025-03-01T11:30:00Z"
    assert latest["inputs_observed_at"] == "2025-03-01T11:00:00Z" and not latest["month_complete"]
    retrospective = aggregate_features(c, source, as_of="2025-03-01", since="2025-01-01", mode="descriptive")
    projected = one(retrospective, "mechanism", "2025-01")
    assert projected["paper_count_m"] == 2
    assert "not_for_backtest" in projected["time_basis"]


def test_exact_scope_deduplicates_papers_institution_versions_and_core_echoes():
    p = paper("2501.00321", "Mixture of experts with prefill-decode disaggregation",
              abstract="Open code: https://github.com/example/demo")
    oa = {"arxiv_id": p["arxiv_id"], "observed_at": "2025-01-03T00:00:00Z",
          "institutions": [{"id": "https://openalex.org/I123"}, {"id": "I456"}],
          "counts_by_year": [{"year": 2023, "cited_by_count": 0}]}
    observed = {"concept_id": MOE, "doc_id": "d1", "release_unit_id": "r1",
                "observed_at": "2025-01-03T00:00:00Z", "stance": "cited_only",
                "verified_in_source": True, "evidence_ids": ["e1"]}
    echoes = [observed, observed, {**observed, "doc_id": "d2", "stance": "adopted_production"},
              {**observed, "doc_id": "d3", "verified_in_source": False},
              {**observed, "doc_id": "d4", "observed_at": "2025-02-01T00:00:00Z"}]
    rows = aggregate_features(TAX, [p, dict(p)], [oa, oa], echoes, {"I123"},
                              as_of="2025-01-31", since="2025-01-01")
    row = one(rows, MOE, "2025-01")
    assert row["paper_count_m"] == row["cross_domain_bridge_6m"] == row["core_layer_early_echo"] == 1
    assert row["unique_institutions_6m"] == 2 and row["frontier_lab_paper_share_6m"] == 1
    assert row["code_release_rate_6m"] == 1 and row["citation_velocity_pit"] == 0
    assert row["citation_max_year_used"] == 2023
    assert one(rows, PD, "2025-01")["paper_count_m"] == 1
    assert row["representative_papers"][0]["url"] == "https://arxiv.org/abs/2501.00321"
