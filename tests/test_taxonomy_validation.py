"""Check the CLI gate, negative inputs, and the deliberately nonblocking warnings."""
from pathlib import Path
import json

import pytest
import yaml

from analytics.extraction.taxonomy import TaxonomyError, load_taxonomy
from analytics.normalization.institutions import indexes, load_institutions, resolve_publisher
from analytics.taxonomy.validate_taxonomy import main, Report, validate_institutions, validate_seed

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "data/taxonomy/seed_taxonomy.yaml"
REGISTRY = ROOT / "data/taxonomy/frontier_institutions.yaml"


def test_actual_taxonomies_and_strict_exit(tmp_path, capsys):
    dest = tmp_path / "report.json"
    args = ["--seed-taxonomy", str(SEED), "--institutions", str(REGISTRY), "--json-report", str(dest)]
    assert main(args) == 0
    report = json.loads(dest.read_text())
    assert report["passed"] and report["errors"] == []
    assert [w["code"] for w in report["warnings"]] == ["SHARED_GITHUB_ORG"]
    assert report["warnings"][0]["target"] == "thudm"
    assert report["metrics"]["seed_taxonomy"]["short_alias_le3_coverage"] == "33/33 (100.0%)"
    assert report["metrics"]["seed_taxonomy"]["short_alias_le4_coverage"] == "57/57 (100.0%)"
    assert report["metrics"]["frontier_institutions"]["institution_count"] == 55
    assert main([*args, "--strict"]) == 1
    assert not json.loads(dest.read_text())["passed"]
    assert "FAILED" in capsys.readouterr().out


def test_unprotected_short_alias_tiers_and_unused_group(tmp_path):
    seed = yaml.safe_load(SEED.read_text())
    for term in ("GQA", "W8A8"):
        c = next(row for row in seed["concepts"] if term in row["aliases"])
        c["disambiguation"]["ambiguous_terms"].remove(term)
        if not c["disambiguation"]["ambiguous_terms"]:
            c.pop("disambiguation")
    seed["problem_groups"].append({"id": "unused", "label": "Unused", "domain": "data"})
    path = tmp_path / "seed.yaml"
    path.write_text(yaml.safe_dump(seed))
    report = Report()
    validate_seed(path, report, 3, 4)
    assert {"UNPROTECTED_4CHAR_ALIAS", "UNUSED_PROBLEM_GROUP"} <= {w.code for w in report.warnings}
    assert "UNPROTECTED_SHORT_ALIAS" in {e.code for e in report.errors}
    with pytest.raises(TaxonomyError, match="Short label"):
        load_taxonomy(path)


def test_wrong_domain_membership_is_warning_but_undefined_domain_is_error(tmp_path):
    seed = yaml.safe_load(SEED.read_text())
    row = seed["concepts"][0]
    group_domain = next(g["domain"] for g in seed["problem_groups"] if g["id"] == row["problem_group"])
    row["domains"] = [d for d in seed["domains"] if d != group_domain]
    path = tmp_path / "seed.yaml"
    path.write_text(yaml.safe_dump(seed))
    report = Report()
    validate_seed(path, report, 3, 4)
    assert not report.errors
    assert any(w.code == "DOMAIN_PG_MISMATCH" for w in report.warnings)
    assert load_taxonomy(path)["concepts"][0]["concept_id"] == row["concept_id"]
    row["domains"].append({"bad": "type"})
    path.write_text(yaml.safe_dump(seed))
    report = Report()
    validate_seed(path, report, 3, 4)
    assert any(e.code == "INVALID_LIST_ITEM" for e in report.errors)


def test_institution_dedup_foreign_keys_and_regex(tmp_path):
    data = yaml.safe_load(REGISTRY.read_text())
    a, b = data["institutions"][:2]
    a["raw_affiliation_patterns"] = ["(", ".*"]
    a["exclude_patterns"].append(a["canonical_name"])
    a["openalex_ids"] = ["I1"]
    b["openalex_ids"] = ["https://openalex.org/I1"]
    b["openalex_display_names"].extend(a["openalex_display_names"])
    b["category"] = ["not", "a", "category"]
    p = tmp_path / "institutions.yaml"
    p.write_text(yaml.safe_dump(data))
    report = Report()
    validate_institutions(p, report)
    assert {"INVALID_REGEX", "REGEX_MATCHES_EMPTY", "OPENALEX_NAME_CONFLICT", "OPENALEX_ID_CONFLICT",
            "INVALID_FOREIGN_KEY"} <= {i.code for i in report.errors}
    assert "SELF_EXCLUDING_PATTERN" in {i.code for i in report.warnings}


def test_shared_family_warns_and_does_not_guess_publisher(tmp_path):
    data = yaml.safe_load(REGISTRY.read_text())
    a, b = data["institutions"][:2]
    a["model_families"].append("Example Family")
    b["model_families"].append("Example Family")
    p = tmp_path / "institutions.yaml"
    p.write_text(yaml.safe_dump(data))
    report = Report()
    validate_institutions(p, report)
    assert not report.errors and "SHARED_MODEL_FAMILY" in {w.code for w in report.warnings}
    index = indexes(load_institutions(p))
    assert resolve_publisher("", "Example Family", index) is None
    assert resolve_publisher(a["canonical_name"], "Example Family", index).institution_id == a["institution_id"]


@pytest.mark.parametrize("source", [
    "version: 1\nversion: 2\n",
    "concepts: &recursive [*recursive]\n",
    "version: [\n",
    "42\n",
])
def test_bad_yaml_reports_not_traceback(tmp_path, source, capsys):
    bad = tmp_path / "bad.yaml"
    dest = tmp_path / "report.json"
    bad.write_text(source)
    assert main(["--seed-taxonomy", str(bad), "--institutions", str(REGISTRY), "--json-report", str(dest)]) == 1
    assert not json.loads(dest.read_text())["passed"]
    assert "Traceback" not in capsys.readouterr().out


def test_canonical_alias_collisions_and_self_anchors(tmp_path):
    seed = yaml.safe_load(SEED.read_text())
    a, b = seed["concepts"][:2]
    a["aliases"].append("Duplicate—Alias")
    b["aliases"].append("duplicate_alias")
    b["disambiguation"] = {"ambiguous_terms": ["X"], "require_any_anchor": ["X"], "exclude_anchors": []}
    path = tmp_path / "seed.yaml"
    path.write_text(yaml.safe_dump(seed))
    report = Report()
    validate_seed(path, report, 3, 4)
    assert {"ALIAS_CONFLICT", "SELF_DISAMBIGUATION"} <= {i.code for i in report.errors}


def test_taxonomy_only_changes_trigger_ci_and_deep_guard_precedes_model():
    workflows = ROOT / ".github/workflows"
    refresh = yaml.load((workflows / "refresh-reports.yml").read_text(), Loader=yaml.BaseLoader)
    for event in ("push", "pull_request"):
        assert "data/taxonomy/**" in refresh["on"][event]["paths"]
    deep = (workflows / "deep-track.yml").read_text()
    assert deep.index("Validate taxonomy and institution registry") < deep.index("Validate requested operating mode")
    assert "check: taxonomy-check" in (ROOT / "Makefile").read_text()
