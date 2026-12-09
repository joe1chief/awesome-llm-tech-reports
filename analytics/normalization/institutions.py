"""Shared organization identities for catalog publishers and scholarly affiliations."""

from dataclasses import dataclass
from pathlib import Path
import re

import yaml

from analytics.extraction.taxonomy import ID, TaxonomyLoader, normalize_label

PATH = Path("data/taxonomy/frontier_institutions.yaml")
OPENALEX_ID = re.compile(r"(?:https://openalex\.org/)?(I[0-9]+)")
TIERS = {"tier_1_flagship", "tier_2_university", "tier_3_community"}


def provider_id(value):
    match = OPENALEX_ID.fullmatch(value) if isinstance(value, str) else None
    return match.group(1) if match else None


@dataclass(frozen=True)
class Institution:
    institution_id: str
    label: str
    tier: str
    aliases: tuple
    openalex_ids: tuple
    openalex_display_names: tuple
    model_families: tuple


def load_institutions(path):
    raw = yaml.load(path.read_text(encoding="utf-8"), Loader=TaxonomyLoader)
    if raw["version"] != 2 or not isinstance(raw["institutions"], list):
        raise ValueError("Unsupported institution vocabulary")
    rows = []
    for row in raw["institutions"]:
        code = row["institution_id"]
        if not ID.fullmatch(code) or row["tier"] not in TIERS or not row["label"].strip():
            raise ValueError("Invalid institution identity")
        values = [row.get(k, []) for k in ("aliases", "openalex_ids", "openalex_display_names", "model_families")]
        if any(not isinstance(items, list) or any(not isinstance(s, str) or not s.strip() for s in items)
               for items in values):
            raise ValueError("Invalid institution metadata")
        aliases, ids, names, models = values
        if any(provider_id(val) is None for val in ids):
            raise ValueError("Invalid OpenAlex institution ID")
        rows.append(Institution(code, row["label"], row["tier"], tuple(aliases),
                                tuple(provider_id(x) for x in ids), tuple(names), tuple(models)))
    indexes(rows)
    return rows


def indexes(rows, hydrated=None):
    by_id, by_alias, by_slug, by_family = {}, {}, {}, {}
    for row in rows:
        if row.institution_id in by_slug:
            raise ValueError("Duplicate institution identity")
        by_slug[row.institution_id] = row
        for code in row.openalex_ids or (hydrated or {}).get(row.institution_id, ()):
            if code in by_id and by_id[code] != row:
                raise ValueError("OpenAlex institution IDs conflict")
            by_id[code] = row
        for alias in (row.label, *row.aliases, *row.openalex_display_names):
            key = normalize_label(alias)
            if key in by_alias and by_alias[key] != row:
                raise ValueError("Institution alias belongs to multiple organizations")
            by_alias[key] = row
        for name in row.model_families:
            key = normalize_label(name)
            if key in by_family and by_family[key] != row:
                raise ValueError("Model family belongs to multiple organizations")
            by_family[key] = row
    return by_id, by_alias, by_slug, by_family


def resolve_publisher(organization, model_family, index):
    """Exact names and curated family IDs only; a family cannot override a contrary publisher."""
    _, aliases, _, families = index
    org = normalize_label(organization)
    family = normalize_label(model_family)
    return aliases.get(org) or (families.get(family) if not org else None)
