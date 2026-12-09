"""Load the versioned, closed-set fact-extraction vocabulary."""

from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata

import yaml


DOMAINS = frozenset({"data", "algorithm", "infrastructure", "evaluation"})
NODE_TYPES = frozenset({"problem", "mechanism", "infra_component", "eval_paradigm"})
ID = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)*")
_REQUIRED = frozenset({"concept_id", "canonical_name", "aliases", "domains", "node_type", "problem_group"})
_DASHES = str.maketrans("‐‑‒–—−", "------")


class TaxonomyError(ValueError):
    """Invalid seed vocabulary; never default to a partially loaded vocabulary."""


class TaxonomyLoader(yaml.SafeLoader):
    """Reject duplicate YAML keys and YAML aliases to keep vocabulary literal."""

    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise TaxonomyError("YAML aliases are not allowed in the seed taxonomy")
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in result:
                raise TaxonomyError(f"Non-string or duplicate YAML key: {key!r}")
            result[key] = self.construct_object(value_node, deep=deep)
        return result


def normalize_label(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).translate(_DASHES).casefold().split())


def _text(value):
    return isinstance(value, str) and bool(value) and value.strip() == value and not any(
        unicodedata.category(char).startswith("C") for char in value
    )


def _slug(value):
    return _text(value) and bool(ID.fullmatch(value))


SEED_PATH = Path("data/taxonomy/seed_taxonomy.yaml")
LEGACY_PATH = Path("data/taxonomy/seed_taxonomy_phase2_v1.yaml")
EXTENDED_KEYS = {"version", "concepts", "schema_version", "updated_at", "domains", "node_types", "problem_groups"}


def short_term(value):
    return len("".join(c for c in value if c.isalnum())) <= 4


def validate_disambiguation(row):
    identifier = row["concept_id"]
    config = row.get("disambiguation", {})
    required = {"ambiguous_terms", "require_any_anchor"}
    if "disambiguation" in row:
        if not isinstance(config, dict) or not required <= config.keys() <= required | {"exclude_anchors"}:
            raise TaxonomyError(f"Invalid disambiguation fields for {identifier}")
        for key, values in config.items():
            if (not isinstance(values, list) or (key in required and not values)
                    or any(not _text(term) for term in values)
                    or len({normalize_label(term) for term in values}) != len(values)):
                raise TaxonomyError(f"Invalid {key} for {identifier}")
    declared = {normalize_label(term) for term in config.get("ambiguous_terms", [])}
    if any(short_term(term) and normalize_label(term) not in declared
           for term in [row["canonical_name"], *row["aliases"]]):
        raise TaxonomyError(f"Short label requires disambiguation: {identifier}")


def taxonomy_digest(vocabulary):
    body = json.dumps(vocabulary, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(body.encode()).hexdigest()


def sealed_taxonomy(root, manifest):
    """Use exactly the vocabulary reviewed with a sealed fact set, not today's seed."""
    wanted = manifest.get("taxonomy_sha256")
    for path in (SEED_PATH, LEGACY_PATH):
        candidate = root / path
        if candidate.is_file():
            vocabulary = load_taxonomy(candidate)
            if taxonomy_digest(vocabulary) == wanted:
                return candidate, vocabulary
    raise TaxonomyError("sealed Phase 2 taxonomy hash mismatch")


def load_taxonomy(path: str | Path) -> dict:
    """Load a strict seed set, returning the checked YAML data unchanged."""
    try:
        raw = yaml.load(Path(path).read_text(encoding="utf-8"), Loader=TaxonomyLoader)
    except yaml.YAMLError as exc:
        raise TaxonomyError("Invalid seed taxonomy YAML") from exc
    if not isinstance(raw, dict) or (raw.keys() != {"version", "concepts"} and raw.keys() != EXTENDED_KEYS):
        raise TaxonomyError("Unexpected seed taxonomy fields")
    extended = "schema_version" in raw
    groups = {}
    if extended:
        if raw["schema_version"] != "2.0" or not _text(raw["version"]) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", raw["version"]):
            raise TaxonomyError("Invalid extended taxonomy version")
        try:
            if date.fromisoformat(raw["updated_at"]).isoformat() != raw["updated_at"]:
                raise ValueError
        except (ValueError, TypeError):
            raise TaxonomyError("Invalid taxonomy date") from None
        for key, allowed in (("domains", DOMAINS), ("node_types", NODE_TYPES)):
            vals = raw[key]
            if not isinstance(vals, list) or any(not _text(x) for x in vals) or len(vals) != len(allowed) or set(vals) != allowed:
                raise TaxonomyError(f"Invalid declared {key}")
        if not isinstance(raw["problem_groups"], list) or not raw["problem_groups"]:
            raise TaxonomyError("Missing problem groups")
        for group in raw["problem_groups"]:
            if (not isinstance(group, dict) or group.keys() != {"id", "domain", "label"}
                    or not _slug(group["id"]) or group["id"] in groups
                    or not _text(group["domain"]) or group["domain"] not in DOMAINS or not _text(group["label"])):
                raise TaxonomyError("Invalid or duplicate problem group")
            groups[group["id"]] = group["domain"]
    elif type(raw["version"]) is not int or raw["version"] < 1:
        raise TaxonomyError("Taxonomy version must be a positive integer")
    rows = raw["concepts"]
    if not isinstance(rows, list) or (not rows if extended else not 120 <= len(rows) <= 180):
        raise TaxonomyError("Invalid seed taxonomy size")

    ids = set()
    labels = {}
    covered_domains = set()
    for index, row in enumerate(rows):
        required = _REQUIRED | ({"definition"} if extended else set())
        allowed = _REQUIRED | {"definition"} | ({"disambiguation"} if extended else set())
        if not isinstance(row, dict) or not required <= row.keys() <= allowed:
            raise TaxonomyError(f"Malformed concept fields at index {index}")
        concept_id = row["concept_id"]
        if not _slug(concept_id) or concept_id in ids:
            raise TaxonomyError(f"Invalid or duplicate concept ID: {concept_id!r}")
        ids.add(concept_id)
        if not _slug(row["problem_group"]):
            raise TaxonomyError(f"Invalid problem group for {concept_id}")
        if not _text(row["node_type"]) or row["node_type"] not in NODE_TYPES:
            raise TaxonomyError(f"Invalid node type for {concept_id}")
        domains = row["domains"]
        if (
            not isinstance(domains, list) or not domains
            or any(not _text(domain) or domain not in DOMAINS for domain in domains)
            or len(set(domains)) != len(domains)
        ):
            raise TaxonomyError(f"Invalid or duplicate domains for {concept_id}")
        covered_domains.update(domains)
        aliases = row["aliases"]
        if not isinstance(aliases, list) or any(not _text(label) for label in aliases):
            raise TaxonomyError(f"Invalid aliases for {concept_id}")
        if not _text(row["canonical_name"]) or ("definition" in row and not _text(row["definition"])):
            raise TaxonomyError(f"Invalid name or definition for {concept_id}")
        if extended:
            if groups.get(row["problem_group"]) not in domains:
                raise TaxonomyError(f"Unknown problem group or missing primary domain for {concept_id}")
            validate_disambiguation(row)
        for value in [row["canonical_name"], *aliases]:
            label = normalize_label(value)
            if label in labels:
                raise TaxonomyError(f"Duplicate alias or name {value!r}: {labels[label]} and {concept_id}")
            labels[label] = concept_id

    if covered_domains != DOMAINS:
        raise TaxonomyError("Seed taxonomy must cover all four domains")
    return raw
