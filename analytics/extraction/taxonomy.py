"""Load the versioned, closed-set fact-extraction vocabulary."""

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


def load_taxonomy(path: str | Path) -> dict:
    """Load a strict seed set, returning the checked YAML data unchanged."""
    try:
        raw = yaml.load(Path(path).read_text(encoding="utf-8"), Loader=TaxonomyLoader)
    except yaml.YAMLError as exc:
        raise TaxonomyError("Invalid seed taxonomy YAML") from exc
    if not isinstance(raw, dict) or raw.keys() != {"version", "concepts"}:
        raise TaxonomyError("Seed taxonomy requires exactly version and concepts")
    if type(raw["version"]) is not int or raw["version"] < 1:
        raise TaxonomyError("Taxonomy version must be a positive integer")
    rows = raw["concepts"]
    if not isinstance(rows, list) or not 120 <= len(rows) <= 180:
        raise TaxonomyError("Seed taxonomy must have 120–180 concepts")

    ids = set()
    labels = {}
    covered_domains = set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or not _REQUIRED <= row.keys() <= _REQUIRED | {"definition"}:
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
        for value in [row["canonical_name"], *aliases]:
            label = normalize_label(value)
            if label in labels:
                raise TaxonomyError(f"Duplicate alias or name {value!r}: {labels[label]} and {concept_id}")
            labels[label] = concept_id

    if covered_domains != DOMAINS:
        raise TaxonomyError("Seed taxonomy must cover all four domains")
    return raw
