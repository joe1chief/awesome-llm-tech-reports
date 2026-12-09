"""Contract regressions for the taxonomy CLI and checked-in registries."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
from typing import Any

import pytest
import yaml

from analytics.taxonomy import validate_taxonomy as vt

REPO_ROOT = Path(__file__).resolve().parents[1]


def _write_yaml(path: Path, payload: dict[str, Any]) -> Path:
    path.write_text(yaml.safe_dump(payload, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return path


def _error_codes(report: vt.Report) -> set[str]:
    return {item.code for item in report.errors}


def _warning_codes(report: vt.Report) -> set[str]:
    return {item.code for item in report.warnings}


@pytest.fixture()
def minimal_seed_taxonomy() -> dict[str, Any]:
    return {
        "version": "1.0.0",
        "schema_version": "2.0",
        "updated_at": "2026-12-08",
        "domains": ["data", "algorithm", "infrastructure", "evaluation"],
        "node_types": ["problem", "mechanism", "infra_component", "eval_paradigm"],
        "problem_groups": [
            {"id": "long_context_attention", "domain": "algorithm", "label": "Long-Context Attention"},
            {"id": "disaggregated_serving", "domain": "infrastructure", "label": "Disaggregated Serving"},
        ],
        "concepts": [
            {
                "concept_id": "dynamic_sparse_attention",
                "canonical_name": "Dynamic Sparse Attention",
                "aliases": ["DSA", "indexer sparse attention"],
                "domains": ["algorithm", "infrastructure", "data"],
                "node_type": "mechanism",
                "problem_group": "long_context_attention",
                "disambiguation": {
                    "ambiguous_terms": ["DSA"],
                    "require_any_anchor": ["sparse attention", "long context", "LLM"],
                    "exclude_anchors": ["digital signature algorithm"],
                },
                "definition": "Selects top-k relevant KV tokens per query using a lightweight scoring indexer.",
            },
            {
                "concept_id": "prefill_decode_disaggregation",
                "canonical_name": "Prefill-Decode Disaggregation",
                "aliases": ["P/D", "prefill-decode separation"],
                "domains": ["infrastructure", "evaluation"],
                "node_type": "infra_component",
                "problem_group": "disaggregated_serving",
                "disambiguation": {
                    "ambiguous_terms": ["P/D"],
                    "require_any_anchor": ["prefill", "decode", "KV cache"],
                    "exclude_anchors": ["parkinson"],
                },
                "definition": "Separates compute-bound prefill and memory-bound decode onto distinct GPU pools.",
            },
        ],
    }


@pytest.fixture()
def minimal_institutions() -> dict[str, Any]:
    return {
        "version": "1.0.0",
        "schema_version": "2.0",
        "updated_at": "2026-12-08",
        "categories": ["frontier_foundation_lab", "top_academic_ai_group"],
        "signal_tiers": {
            "tier_1_flagship": {"weight": 1.0, "description": "Flagship lab"},
            "tier_2_ecosystem_and_academic": {"weight": 0.7, "description": "Academic group"},
        },
        "institutions": [
            {
                "institution_id": "deepseek",
                "canonical_name": "DeepSeek",
                "category": "frontier_foundation_lab",
                "signal_tier": "tier_1_flagship",
                "region": "CN",
                "model_families": ["DeepSeek"],
                "github_orgs": ["deepseek-ai"],
                "openalex_ids": ["I100001"],
                "openalex_display_names": ["DeepSeek"],
                "raw_affiliation_patterns": [r"\bDeepSeek\b"],
                "exclude_patterns": [],
            },
            {
                "institution_id": "tsinghua",
                "canonical_name": "Tsinghua University",
                "category": "top_academic_ai_group",
                "signal_tier": "tier_2_ecosystem_and_academic",
                "region": "CN",
                "model_families": [],
                "github_orgs": ["thunlp"],
                "openalex_ids": ["https://openalex.org/I100002"],
                "openalex_display_names": ["Tsinghua University"],
                "raw_affiliation_patterns": [r"\bTsinghua University\b"],
                "exclude_patterns": [],
            },
        ],
    }


# ==============================================================================
# 1. Seed Taxonomy: Valid Baseline, IDs & Foreign Keys
# ==============================================================================


def test_minimal_seed_taxonomy_passes_cleanly(tmp_path: Path, minimal_seed_taxonomy: dict[str, Any]) -> None:
    yaml_path = _write_yaml(tmp_path / "seed_taxonomy.yaml", minimal_seed_taxonomy)
    report = vt.Report()

    vt.validate_seed(yaml_path, report, 3, 4)

    assert report.errors == []
    assert report.warnings == []
    assert report.metrics["seed_taxonomy"]["concept_count"] == 2
    assert report.metrics["seed_taxonomy"]["short_alias_le3_coverage"] == "2/2 (100.0%)"


@pytest.mark.parametrize(("concept_id", "code"), [
    ("dynamic_sparse_attention", "DUPLICATE_ID"),
    ("Not-SnakeCase", "INVALID_ID"),
])
def test_seed_taxonomy_catches_duplicate_and_invalid_ids(
    tmp_path: Path, minimal_seed_taxonomy: dict[str, Any], concept_id: str, code: str,
) -> None:
    row = copy.deepcopy(minimal_seed_taxonomy["concepts"][0])
    row["concept_id"] = concept_id
    minimal_seed_taxonomy["concepts"].append(row)
    report = vt.Report()
    vt.validate_seed(_write_yaml(tmp_path / "seed.yaml", minimal_seed_taxonomy), report, 3, 4)
    assert code in _error_codes(report)


@pytest.mark.parametrize(("field", "bad", "reference"), [
    ("domains", ["unknown_domain"], "unknown_domain"),
    ("node_type", "magic_node", "magic_node"),
    ("problem_group", "missing_group", "missing_group"),
])
def test_seed_taxonomy_catches_foreign_keys(
    tmp_path: Path, minimal_seed_taxonomy: dict[str, Any], field: str, bad: Any, reference: str,
) -> None:
    minimal_seed_taxonomy["concepts"][0][field] = bad
    report = vt.Report()
    vt.validate_seed(_write_yaml(tmp_path / "seed.yaml", minimal_seed_taxonomy), report, 3, 4)
    assert any(e.code == "INVALID_FOREIGN_KEY" and reference in e.message for e in report.errors)


def test_seed_taxonomy_warns_for_domain_mismatch_and_unused_group(
    tmp_path: Path, minimal_seed_taxonomy: dict[str, Any],
) -> None:
    minimal_seed_taxonomy["concepts"][1]["domains"] = ["algorithm", "evaluation"]
    minimal_seed_taxonomy["problem_groups"].append({"id": "unused", "domain": "data", "label": "Unused"})
    report = vt.Report()
    vt.validate_seed(_write_yaml(tmp_path / "seed.yaml", minimal_seed_taxonomy), report, 3, 4)
    assert not report.errors
    assert {"DOMAIN_PG_MISMATCH", "UNUSED_PROBLEM_GROUP"} <= _warning_codes(report)


# ==============================================================================
# 2. Seed Taxonomy: Cross-Concept Alias Conflicts
# ==============================================================================


def test_seed_taxonomy_blocks_normalized_cross_concept_alias_conflict(
    tmp_path: Path, minimal_seed_taxonomy: dict[str, Any]
) -> None:
    data = copy.deepcopy(minimal_seed_taxonomy)
    # Hyphen/case variation of "indexer sparse attention" from concept 0
    data["concepts"][1]["aliases"].append("Indexer-Sparse_Attention")

    report = vt.Report()
    vt.validate_seed(_write_yaml(tmp_path / "seed.yaml", data), report, 3, 4)

    assert "ALIAS_CONFLICT" in _error_codes(report)
    conflict = next(e for e in report.errors if e.code == "ALIAS_CONFLICT")
    assert "dynamic_sparse_attention" in conflict.message
    assert "prefill_decode_disaggregation" in conflict.message


# ==============================================================================
# 3. Seed Taxonomy: Short-Abbreviation Disambiguation Coverage
# ==============================================================================


@pytest.mark.parametrize(("index", "alias"), [(0, "DSA"), (1, "P/D")])
def test_unprotected_le3_alias_including_punctuated_acronym_fails(
    tmp_path: Path, minimal_seed_taxonomy: dict[str, Any], index: int, alias: str,
) -> None:
    minimal_seed_taxonomy["concepts"][index].pop("disambiguation")
    report = vt.Report()
    vt.validate_seed(_write_yaml(tmp_path / "seed.yaml", minimal_seed_taxonomy), report, 3, 4)
    short_errors = [e for e in report.errors if e.code == "UNPROTECTED_SHORT_ALIAS"]
    assert len(short_errors) == 1 and alias in short_errors[0].message
    assert report.metrics["seed_taxonomy"]["short_alias_le3_coverage"] == "1/2 (50.0%)"


def test_unprotected_4char_alias_emits_warning_not_error(
    tmp_path: Path, minimal_seed_taxonomy: dict[str, Any]
) -> None:
    data = copy.deepcopy(minimal_seed_taxonomy)
    data["concepts"][0]["aliases"].append("RWKV")

    report = vt.Report()
    vt.validate_seed(_write_yaml(tmp_path / "seed.yaml", data), report, 3, 4)

    assert report.errors == []
    assert "UNPROTECTED_4CHAR_ALIAS" in _warning_codes(report)
    assert report.metrics["seed_taxonomy"]["short_alias_le4_coverage"] == "2/3 (66.7%)"


@pytest.mark.parametrize(("field", "values", "code"), [
    ("require_any_anchor", [], "INVALID_LIST"),
    ("exclude_anchors", ["Prefill"], "DISAMBIG_ANCHOR_CONFLICT"),
])
def test_disambiguation_missing_anchors_and_anchor_overlap_fail(
    tmp_path: Path, minimal_seed_taxonomy: dict[str, Any], field: str, values: list[str], code: str,
) -> None:
    minimal_seed_taxonomy["concepts"][1]["disambiguation"][field] = values
    report = vt.Report()
    vt.validate_seed(_write_yaml(tmp_path / "seed.yaml", minimal_seed_taxonomy), report, 3, 4)
    match = next(item for item in report.errors if item.code == code)
    if field == "require_any_anchor":
        assert match.target.endswith(".require_any_anchor")


# ==============================================================================
# 4. Frontier Institutions: Conflicts & Regex Validation
# ==============================================================================


def test_minimal_institutions_passes_cleanly(tmp_path: Path, minimal_institutions: dict[str, Any]) -> None:
    yaml_path = _write_yaml(tmp_path / "frontier_institutions.yaml", minimal_institutions)
    report = vt.Report()

    vt.validate_institutions(yaml_path, report)

    assert report.errors == []
    assert report.warnings == []
    assert report.metrics["frontier_institutions"]["institution_count"] == 2
    assert report.metrics["frontier_institutions"]["pinned_openalex_ids"] == 2


def test_institutions_block_openalex_id_and_display_name_conflicts(
    tmp_path: Path, minimal_institutions: dict[str, Any]
) -> None:
    data = copy.deepcopy(minimal_institutions)
    # Full OpenAlex URL collides with short ID "I100001" on institution 0
    data["institutions"][1]["openalex_ids"] = ["https://openalex.org/I100001"]
    # Case-insensitive display_name conflict
    data["institutions"][1]["openalex_display_names"].append("deepseek")
    # Shared GitHub org and model family -> warnings
    data["institutions"][1]["github_orgs"].append("DeepSeek-AI")
    data["institutions"][1]["model_families"] = ["deepseek"]

    report = vt.Report()
    vt.validate_institutions(_write_yaml(tmp_path / "inst.yaml", data), report)

    assert {"OPENALEX_ID_CONFLICT", "OPENALEX_NAME_CONFLICT"} <= _error_codes(report)
    assert {"SHARED_GITHUB_ORG", "SHARED_MODEL_FAMILY"} <= _warning_codes(report)


@pytest.mark.parametrize(("pattern", "code"), [
    (r"[unclosed_group", "INVALID_REGEX"),
    ("", "INVALID_LIST_ITEM"),
    ("(DeepSeek)?", "REGEX_MATCHES_EMPTY"),
])
def test_institutions_reject_invalid_empty_and_empty_matching_regexes(
    tmp_path: Path, minimal_institutions: dict[str, Any], pattern: str, code: str,
) -> None:
    minimal_institutions["institutions"][0]["raw_affiliation_patterns"] = [pattern]
    report = vt.Report()
    vt.validate_institutions(_write_yaml(tmp_path / "inst.yaml", minimal_institutions), report)
    assert code in _error_codes(report)


def test_institutions_warn_for_self_excluding_regex(
    tmp_path: Path, minimal_institutions: dict[str, Any],
) -> None:
    minimal_institutions["institutions"][1]["exclude_patterns"] = ["tsinghua"]
    report = vt.Report()
    vt.validate_institutions(_write_yaml(tmp_path / "inst.yaml", minimal_institutions), report)
    assert not report.errors and "SELF_EXCLUDING_PATTERN" in _warning_codes(report)


def test_institutions_reject_bad_openalex_id_and_missing_signals(
    tmp_path: Path, minimal_institutions: dict[str, Any]
) -> None:
    data = copy.deepcopy(minimal_institutions)
    data["institutions"][0]["openalex_ids"] = ["W999999"]  # Work ID, not Institution ID
    data["institutions"][1]["openalex_ids"] = []
    data["institutions"][1]["openalex_display_names"] = []
    data["institutions"][1]["raw_affiliation_patterns"] = []
    data["institutions"][1]["github_orgs"] = []
    data["institutions"][1]["category"] = "nonexistent_cat"
    data["institutions"][1]["signal_tier"] = "tier_99"

    report = vt.Report()
    vt.validate_institutions(_write_yaml(tmp_path / "inst.yaml", data), report)

    err_codes = _error_codes(report)
    assert {
        "INVALID_PROVIDER_OR_OWNER",
        "NO_MATCH_SIGNALS",
        "INVALID_FOREIGN_KEY",
    } <= err_codes
    unknowns = [e.message for e in report.errors if e.code == "INVALID_FOREIGN_KEY"]
    assert any("nonexistent_cat" in m for m in unknowns)
    assert any("tier_99" in m for m in unknowns)


# ==============================================================================
# 5. CLI Behavior (--strict, --json-report, missing files)
# ==============================================================================


def test_cli_strict_mode_and_json_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    minimal_seed_taxonomy: dict[str, Any],
    minimal_institutions: dict[str, Any],
) -> None:
    # Introduce one warning (4-char alias without disambiguation) and zero errors
    minimal_seed_taxonomy["concepts"][0]["aliases"].append("ORPO")
    seed_path = _write_yaml(tmp_path / "seed_taxonomy.yaml", minimal_seed_taxonomy)
    inst_path = _write_yaml(tmp_path / "frontier_institutions.yaml", minimal_institutions)
    json_out = tmp_path / "out" / "report.json"

    # Non-strict mode: warnings allowed -> exit code 0
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "validate_taxonomy.py",
            "--seed-taxonomy",
            str(seed_path),
            "--institutions",
            str(inst_path),
            "--json-report",
            str(json_out),
        ],
    )
    assert vt.main() == 0
    payload = json.loads(json_out.read_text(encoding="utf-8"))
    assert payload["passed"] is True
    assert len(payload["errors"]) == 0
    assert len(payload["warnings"]) == 1

    # Strict mode: warnings cause exit code 1
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "validate_taxonomy.py",
            "--seed-taxonomy",
            str(seed_path),
            "--institutions",
            str(inst_path),
            "--strict",
            "--json-report",
            str(json_out),
        ],
    )
    assert vt.main() == 1
    payload_strict = json.loads(json_out.read_text(encoding="utf-8"))
    assert payload_strict["passed"] is False


def test_cli_returns_nonzero_on_missing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "validate_taxonomy.py",
            "--seed-taxonomy",
            str(tmp_path / "does_not_exist.yaml"),
            "--institutions",
            str(tmp_path / "also_missing.yaml"),
        ],
    )
    assert vt.main() == 1


# ==============================================================================
# 6. Real Repository Taxonomy Regression Tests
# ==============================================================================


REAL_SEED_PATH = REPO_ROOT / "data" / "taxonomy" / "seed_taxonomy.yaml"
REAL_INST_PATH = REPO_ROOT / "data" / "taxonomy" / "frontier_institutions.yaml"


def test_real_repository_taxonomies_have_zero_errors() -> None:
    report = vt.Report()
    vt.validate_seed(REAL_SEED_PATH, report, 3, 4)
    vt.validate_institutions(REAL_INST_PATH, report)

    assert report.errors == [], f"Unexpected taxonomy errors: {report.errors}"

    seed_metrics = report.metrics["seed_taxonomy"]
    inst_metrics = report.metrics["frontier_institutions"]

    # Sanity floors so accidental truncation of the checked-in YAML files fails in CI.
    assert seed_metrics["concept_count"] >= 80
    assert seed_metrics["problem_group_count"] >= 18
    assert seed_metrics["short_alias_le3_coverage"].endswith("(100.0%)")
    assert inst_metrics["institution_count"] >= 45
    assert set(seed_metrics["concepts_by_domain_tag"].keys()) == {
        "algorithm",
        "data",
        "evaluation",
        "infrastructure",
    }

