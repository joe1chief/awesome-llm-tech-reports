#!/usr/bin/env python3
"""Offline CI validator for the active seed taxonomy and institution registry."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date
import json
import math
from pathlib import Path
import re
import sys
import unicodedata

import yaml

ROOT = Path(__file__).resolve().parents[2]
ID = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
OPENALEX_ID = re.compile(r"(?:https://openalex\.org/)?(I[0-9]+)")
GITHUB_ORG = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,38}")
DASHES = str.maketrans("‐‑‒–—−", "------")
DOMAINS = {"data", "algorithm", "infrastructure", "evaluation"}
NODE_TYPES = {"problem", "mechanism", "infra_component", "eval_paradigm"}


class UniqueLoader(yaml.SafeLoader):
    """Use the same no-alias, no duplicate/non-string keys policy as the loaders."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise yaml.YAMLError("YAML aliases are not allowed")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        out = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in out:
                raise yaml.YAMLError(f"Duplicate or non-string YAML key: {key!r}")
            out[key] = self.construct_object(value_node, deep=deep)
        return out


@dataclass(frozen=True)
class Issue:
    severity: str
    file: str
    code: str
    target: str
    message: str


@dataclass
class Report:
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    def issue(self, file, code, target, message, *, warning=False):
        severity = "WARNING" if warning else "ERROR"
        (self.warnings if warning else self.errors).append(Issue(severity, file, code, str(target), message))

    def as_json(self, *, strict):
        return {"passed": not self.errors and not (strict and self.warnings), "metrics": self.metrics,
                "errors": [asdict(x) for x in self.errors], "warnings": [asdict(x) for x in self.warnings]}


def norm(text):
    return " ".join(unicodedata.normalize("NFKC", text).translate(DASHES).casefold().split())


def terms(text):
    # Phase 6 also collapses whitespace, underscores and dashes. Slash is
    # deliberate punctuation (e.g. P/D), not a space in its runtime matcher.
    return re.sub(r"[\s_\-]+", " ", norm(text))


def present(value):
    return (isinstance(value, str) and bool(value) and value.strip() == value
            and not any(unicodedata.category(c).startswith("C") for c in value))


def load(path, report):
    try:
        raw = yaml.load(path.read_text(encoding="utf-8"), Loader=UniqueLoader)
    except (yaml.YAMLError, OSError, UnicodeError) as exc:
        report.issue(path.name, "YAML_READ_ERROR", path.name, str(exc))
        return None
    if not isinstance(raw, dict):
        report.issue(path.name, "ROOT_NOT_MAPPING", path.name, "Expected a YAML mapping.")
        return None
    if not re.fullmatch(r"\d+\.\d+\.\d+", str(raw.get("version"))) or raw.get("schema_version") != "2.0":
        report.issue(path.name, "INVALID_VERSION", "version", "Expected semantic version and schema_version 2.0.")
    try:
        updated = raw.get("updated_at")
        valid_date = date.fromisoformat(updated).isoformat() == updated
    except (ValueError, TypeError):
        valid_date = False
    if not valid_date:
        report.issue(path.name, "INVALID_DATE", "updated_at", "Expected an ISO date as a string.")
    return raw


def as_list(value, label, emit, *, nonempty=False, strings=False):
    if not isinstance(value, list) or nonempty and not value:
        emit("INVALID_LIST", label, "Expected a non-empty list." if nonempty else "Expected a list.")
        return []
    if not strings:
        return value
    good = []
    for index, item in enumerate(value):
        if not present(item):
            emit("INVALID_LIST_ITEM", f"{label}[{index}]", "Expected a non-empty trimmed string.")
        else:
            good.append(item)
    return good


def record(raw, fields, label, emit, *, optional=()):
    if not isinstance(raw, dict):
        emit("INVALID_TYPE", label, "Expected a mapping.")
        return False
    missing = sorted(set(fields) - raw.keys())
    extras = sorted(raw.keys() - set(fields) - set(optional))
    if missing or extras:
        emit("FIELD_MISMATCH", label, f"Missing fields: {missing}; unexpected fields: {extras}.")
    return True


def entity_id(value, known, label, emit):
    if not isinstance(value, str) or ID.fullmatch(value) is None:
        emit("INVALID_ID", label, f"Expected snake_case ID, got {value!r}.")
        return None
    if value in known:
        emit("DUPLICATE_ID", value, "ID occurs more than once.")
        return None
    known.add(value)
    return value


def foreign(value, allowed, label, emit):
    if not isinstance(value, str) or value not in allowed:
        emit("INVALID_FOREIGN_KEY", label, f"Unknown reference: {value!r}.")
        return False
    return True


def collision(owners, code, emit, *, warning=False):
    for alias, entities in sorted(owners.items()):
        if len(entities) > 1:
            emit(code, alias, f"Shared by {', '.join(sorted(entities))}.", warning=warning)


def validate_seed(path, report, hard, soft):
    raw = load(path, report)
    if raw is None:
        return

    def emit(*args, **kwargs):
        report.issue(path.name, *args, **kwargs)

    top = {"version", "schema_version", "updated_at", "domains", "node_types", "problem_groups", "concepts"}
    record(raw, top, "seed_taxonomy", emit)
    declared = {}
    for key, expected in (("domains", DOMAINS), ("node_types", NODE_TYPES)):
        values = as_list(raw.get(key), key, emit, nonempty=True, strings=True)
        declared[key] = set(values)
        if set(values) != expected or len(values) != len(expected):
            emit("INVALID_VOCABULARY", key, f"Declared set must equal {sorted(expected)} without duplicates.")
    groups, group_ids, group_usage = {}, set(), Counter()
    for i, row in enumerate(as_list(raw.get("problem_groups"), "problem_groups", emit, nonempty=True)):
        label = f"problem_groups[{i}]"
        if record(row, {"id", "domain", "label"}, label, emit) and (key := entity_id(row.get("id"), group_ids, label, emit)):
            if foreign(row.get("domain"), declared["domains"], key, emit):
                groups[key] = row["domain"]
            if not present(row.get("label")):
                emit("INVALID_LABEL", key, "Problem group label must be a non-empty string.")

    ids, owners, domain_counts = set(), defaultdict(set), Counter()
    num_hard = num_soft = total_hard = total_soft = 0
    required = {"concept_id", "canonical_name", "definition", "domains", "node_type", "aliases", "problem_group"}
    for i, row in enumerate(as_list(raw.get("concepts"), "concepts", emit, nonempty=True)):
        label = f"concepts[{i}]"
        if not record(row, required, label, emit, optional={"disambiguation"}):
            continue
        cid = entity_id(row.get("concept_id"), ids, label, emit)
        if cid is None:
            continue
        canonical, definition = row.get("canonical_name"), row.get("definition")
        if not present(canonical) or not present(definition) or len(definition) < 15:
            emit("INVALID_CONCEPT_TEXT", cid, "A canonical name and descriptive definition are required.")
        domains = as_list(row.get("domains"), f"{cid}.domains", emit, nonempty=True, strings=True)
        if len(set(domains)) != len(domains):
            emit("DUPLICATE_DOMAIN_TAG", cid, "Domain tags must be distinct.")
        domain_counts.update(d for d in set(domains) if foreign(d, declared["domains"], cid, emit))
        foreign(row.get("node_type"), declared["node_types"], cid, emit)
        group = row.get("problem_group")
        if foreign(group, groups, cid, emit):
            group_usage[group] += 1
            if groups[group] not in domains:
                emit("DOMAIN_PG_MISMATCH", cid, f"Domains omit the primary domain {groups[group]}.", warning=True)
        aliases = as_list(row.get("aliases"), f"{cid}.aliases", emit, strings=True)
        scoped = set()
        if "disambiguation" in row:
            spec = row["disambiguation"]
            if record(spec, {"ambiguous_terms", "require_any_anchor"}, cid, emit, optional={"exclude_anchors"}):
                scoped = {norm(t) for t in as_list(spec.get("ambiguous_terms"), f"{cid}.ambiguous_terms", emit,
                                                    nonempty=True, strings=True)}
                anchors = {terms(t) for t in as_list(spec.get("require_any_anchor"), f"{cid}.require_any_anchor",
                                                     emit, nonempty=True, strings=True)}
                exclusions = {terms(t) for t in as_list(spec.get("exclude_anchors", []), f"{cid}.exclude_anchors",
                                                        emit, strings=True)}
                if anchors & exclusions:
                    emit("DISAMBIG_ANCHOR_CONFLICT", cid, f"Required and excluded anchors overlap: {sorted(anchors & exclusions)}.")
                if anchors and any(not (anchors - {terms(t)}) for t in scoped):
                    emit("SELF_DISAMBIGUATION", cid, "A term cannot be its sole disambiguation anchor.")
        labels = [canonical, *aliases] if present(canonical) else aliases
        if len({norm(s) for s in labels}) != len(labels):
            emit("DUPLICATE_LOCAL_ALIAS", cid, "Name and aliases repeat after normalization.")
        for label in set(labels) | scoped:
            owners[terms(label)].add(cid)
        for label in labels:
            length = sum(c.isalnum() for c in label)
            if length == 0:
                emit("EMPTY_ALIAS", cid, f"No alphanumeric content in {label!r}.")
            if not 0 < length <= soft:
                continue
            covered = norm(label) in scoped
            total_soft += 1
            num_soft += covered
            if length <= hard:
                total_hard += 1
                num_hard += covered
            if not covered:
                emit("UNPROTECTED_SHORT_ALIAS" if length <= hard else "UNPROTECTED_4CHAR_ALIAS",
                     cid, f"{label!r} needs disambiguation.", warning=length > hard)
    if set(domain_counts) != DOMAINS:
        emit("MISSING_DOMAIN_COVERAGE", "concepts", "All four domains must have at least one concept.")
    collision(owners, "ALIAS_CONFLICT", emit)
    for group in sorted(groups.keys() - group_usage.keys()):
        emit("UNUSED_PROBLEM_GROUP", group, "No concept references this group.", warning=True)

    def ratio(n, d):
        return f"{n}/{d} ({n/d:.1%})" if d else "N/A"

    report.metrics["seed_taxonomy"] = {"concept_count": len(ids), "problem_group_count": len(group_ids),
        "concepts_by_domain_tag": dict(sorted(domain_counts.items())),
        f"short_alias_le{hard}_coverage": ratio(num_hard, total_hard),
        f"short_alias_le{soft}_coverage": ratio(num_soft, total_soft)}


def regex_list(value, field, target, emit):
    compiled = []
    for pattern in as_list(value, f"{target}.{field}", emit, strings=True):
        try:
            rx = re.compile(pattern, flags=re.IGNORECASE)
        except re.error as exc:
            emit("INVALID_REGEX", target, f"{field}: {pattern!r}: {exc}.")
            continue
        if rx.search("") is not None:
            emit("REGEX_MATCHES_EMPTY", target, f"{field}: {pattern!r} matches empty text.")
        else:
            compiled.append(rx)
    return compiled


def validate_institutions(path, report):
    raw = load(path, report)
    if raw is None:
        return

    def emit(*args, **kwargs):
        report.issue(path.name, *args, **kwargs)

    top = {"version", "schema_version", "updated_at", "categories", "signal_tiers", "institutions"}
    record(raw, top, "frontier_institutions", emit)
    categories = as_list(raw.get("categories"), "categories", emit, nonempty=True, strings=True)
    if len(set(categories)) != len(categories) or any(not ID.fullmatch(v) for v in categories):
        emit("INVALID_CATEGORIES", "categories", "Categories must be unique snake_case names.")
    tiers = raw.get("signal_tiers")
    if not isinstance(tiers, dict) or not tiers:
        emit("INVALID_TIERS", "signal_tiers", "Expected named signal tiers with numeric weights.")
        tiers = {}
    for tier, spec in tiers.items():
        weight = spec.get("weight") if isinstance(spec, dict) else None
        if not ID.fullmatch(tier) or type(weight) not in (int, float) or not 0 < weight <= 1 or not math.isfinite(weight):
            emit("INVALID_TIER", tier, "Expected a numeric weight greater than zero and no greater than one.")
    if "tier_1_flagship" not in tiers:
        emit("INVALID_TIERS", "signal_tiers", "Missing tier_1_flagship.")

    ids, counts, shares = set(), Counter(), defaultdict(Counter)
    names, provider, github, families = (defaultdict(set) for _ in range(4))
    fields = {"institution_id", "canonical_name", "region", "category", "signal_tier", "openalex_ids",
              "openalex_display_names", "github_orgs", "model_families", "raw_affiliation_patterns", "exclude_patterns"}
    for i, row in enumerate(as_list(raw.get("institutions"), "institutions", emit, nonempty=True)):
        label = f"institutions[{i}]"
        if not record(row, fields, label, emit):
            continue
        iid = entity_id(row.get("institution_id"), ids, label, emit)
        if iid is None:
            continue
        canonical, category, tier = row.get("canonical_name"), row.get("category"), row.get("signal_tier")
        if not present(canonical):
            emit("INVALID_LABEL", iid, "Missing or invalid canonical_name.")
        if not isinstance(row.get("region"), str) or not re.fullmatch(r"(?:[A-Z]{2}|Global)", row["region"]):
            emit("INVALID_REGION", iid, "Expected a region code or Global.")
        category_ok = foreign(category, categories, iid, emit)
        tier_ok = foreign(tier, tiers, iid, emit)
        if category_ok:
            counts[category] += 1
            if tier_ok:
                shares[category][tier] += 1
        affil = regex_list(row.get("raw_affiliation_patterns"), "raw_affiliation_patterns", iid, emit)
        exclusions = regex_list(row.get("exclude_patterns"), "exclude_patterns", iid, emit)
        if present(canonical):
            names[norm(canonical)].add(iid)
            for rx in exclusions:
                if rx.search(canonical):
                    emit("SELF_EXCLUDING_PATTERN", iid, f"{rx.pattern!r} matches the canonical name.", warning=True)
        signals = len(affil)
        for key, index, pattern in (("openalex_ids", provider, OPENALEX_ID),
                                    ("openalex_display_names", names, None), ("github_orgs", github, GITHUB_ORG),
                                    ("model_families", families, None)):
            seen = set()
            for label in as_list(row.get(key), f"{iid}.{key}", emit, strings=True):
                match = pattern.fullmatch(label) if pattern else None
                if pattern and match is None:
                    emit("INVALID_PROVIDER_OR_OWNER", iid, f"Invalid {key} value: {label!r}.")
                    continue
                identity = match.group(1) if key == "openalex_ids" else norm(label)
                if identity in seen:
                    emit("DUPLICATE_LOCAL_MATCH_SIGNAL", iid, f"{key} repeats {identity!r}.")
                    continue
                seen.add(identity)
                index[identity].add(iid)
                signals += key != "model_families"
        if not signals:
            emit("NO_MATCH_SIGNALS", iid, "No valid OpenAlex ID/name, raw affiliation pattern, or GitHub owner.")

    collision(names, "OPENALEX_NAME_CONFLICT", emit)
    collision(provider, "OPENALEX_ID_CONFLICT", emit)
    collision(github, "SHARED_GITHUB_ORG", emit, warning=True)
    collision(families, "SHARED_MODEL_FAMILY", emit, warning=True)
    report.metrics["frontier_institutions"] = {"institution_count": len(ids),
        "by_category": dict(sorted(counts.items())),
        "by_category_and_tier": {key: dict(sorted(shares[key].items())) for key in sorted(shares)},
        "pinned_openalex_ids": len(provider)}


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--seed-taxonomy", type=Path, default=ROOT / "data/taxonomy/seed_taxonomy.yaml")
    cli.add_argument("--institutions", type=Path, default=ROOT / "data/taxonomy/frontier_institutions.yaml")
    cli.add_argument("--short-error-len", type=int, default=3)
    cli.add_argument("--short-warn-len", type=int, default=4)
    cli.add_argument("--strict", action="store_true")
    cli.add_argument("--json-report", type=Path)
    args = cli.parse_args(argv)
    if not 1 <= args.short_error_len <= args.short_warn_len <= 16:
        cli.error("Alias thresholds must satisfy 1 <= error <= warning <= 16.")
    report = Report()
    validate_seed(args.seed_taxonomy, report, args.short_error_len, args.short_warn_len)
    validate_institutions(args.institutions, report)
    output = report.as_json(strict=args.strict)
    print(json.dumps(report.metrics, indent=2, ensure_ascii=False))
    for item in [*report.warnings, *report.errors]:
        print(f"[{item.severity}] {item.file} | {item.code} | {item.target}: {item.message}")
    print(f"{'PASSED' if output['passed'] else 'FAILED'} ({len(report.errors)} errors, {len(report.warnings)} warnings)")
    if args.json_report:
        args.json_report.parent.mkdir(parents=True, exist_ok=True)
        args.json_report.write_text(json.dumps(output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return 0 if output["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
