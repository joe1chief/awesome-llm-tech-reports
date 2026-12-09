"""Seed vocabulary controls for the Phase 2 extraction contract."""

from collections import Counter
from pathlib import Path

import pytest
import yaml

from analytics.extraction.taxonomy import DOMAINS, TaxonomyError, load_taxonomy, normalize_label


SEED = Path(__file__).resolve().parents[1] / "data/taxonomy/seed_taxonomy_phase2_v1.yaml"


def test_seed_scope_and_named_aliases():
    data = load_taxonomy(SEED)
    domain_counts = Counter(domain for row in data["concepts"] for domain in row["domains"])
    assert 120 <= len(data["concepts"]) <= 180
    assert domain_counts.keys() == DOMAINS
    assert min(domain_counts.values()) >= 20
    alias_to_id = {
        normalize_label(alias): row["concept_id"]
        for row in data["concepts"] for alias in row["aliases"]
    }
    assert alias_to_id["dsa"] == alias_to_id["deepseek sparse attention"] == "learned_top_k_token_attention"
    assert alias_to_id["msa2"] == "lookahead_block_sparse_attention"
    assert alias_to_id["nvfp4"] == "scaled_e2m1_fp4"
    assert alias_to_id["pd disaggregation"] == "prefill_decode_disaggregation"
    assert alias_to_id["grpo"] == "group_relative_policy_optimization"


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    [
        ("concept_id", "exact_deduplication", "duplicate concept ID"),
        ("aliases", ["EXACT  DEDUPLICATION"], "Duplicate alias or name"),
        ("domains", ["data", "data"], "duplicate domains"),
        ("domains", ["not_a_domain"], "Invalid or duplicate domains"),
        ("problem_group", "not a slug", "Invalid problem group"),
        ("node_type", "vendor_product", "Invalid node type"),
    ],
)
def test_reject_malformed_concept(tmp_path, field, value, reason):
    data = load_taxonomy(SEED)
    data["concepts"][1][field] = value
    target = tmp_path / "seed.yaml"
    target.write_text(yaml.safe_dump(data), encoding="utf-8")
    with pytest.raises(TaxonomyError, match=reason):
        load_taxonomy(target)


def test_reject_duplicate_yaml_keys(tmp_path):
    target = tmp_path / "seed.yaml"
    target.write_text("version: 1\nversion: 2\nconcepts: []\n", encoding="utf-8")
    with pytest.raises(TaxonomyError, match="duplicate YAML key"):
        load_taxonomy(target)
