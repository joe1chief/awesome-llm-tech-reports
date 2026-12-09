"""Shared organization identities for catalog publishers and scholarly affiliations."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
import re

import yaml

from analytics.extraction.taxonomy import ID, TaxonomyLoader, normalize_label

PATH = Path("data/taxonomy/frontier_institutions.yaml")
OPENALEX_ID = re.compile(r"(?:https://openalex\.org/)?(I[0-9]+)")
FLAGSHIP = "tier_1_flagship"
FIELDS = {"institution_id", "canonical_name", "category", "signal_tier", "region", "model_families",
          "github_orgs", "openalex_ids", "openalex_display_names", "raw_affiliation_patterns", "exclude_patterns"}


def provider_id(value):
    match = OPENALEX_ID.fullmatch(value) if isinstance(value, str) else None
    return match.group(1) if match else None


@dataclass(frozen=True)
class Institution:
    institution_id: str
    label: str
    tier: str
    category: str
    region: str
    openalex_ids: tuple
    openalex_display_names: tuple
    model_families: tuple
    github_orgs: tuple
    raw_patterns: tuple
    exclude_patterns: tuple


def load_institutions(path):
    raw = yaml.load(path.read_text(encoding="utf-8"), Loader=TaxonomyLoader)
    if raw["schema_version"] != "2.0" or not re.fullmatch(r"\d+\.\d+\.\d+", str(raw["version"])):
        raise ValueError("Unsupported institution vocabulary")
    if date.fromisoformat(raw["updated_at"]).isoformat() != raw["updated_at"] or not raw["institutions"]:
        raise ValueError("Invalid institution registry metadata")
    rows = []
    for row in raw["institutions"]:
        if set(row) != FIELDS:
            raise ValueError("Unexpected institution fields")
        code = row["institution_id"]
        if (not ID.fullmatch(code) or row["signal_tier"] not in raw["signal_tiers"]
                or row["category"] not in raw["categories"] or not row["canonical_name"].strip()
                or not re.fullmatch(r"(?:[A-Z]{2}|Global)", row["region"])):
            raise ValueError(f"Invalid institution identity: {code}")
        keys = ("openalex_ids", "openalex_display_names", "model_families", "github_orgs",
                "raw_affiliation_patterns", "exclude_patterns")
        values = [row[k] for k in keys]
        if any(not isinstance(items, list) or any(not isinstance(s, str) or not s.strip() for s in items)
               for items in values):
            raise ValueError("Invalid institution metadata")
        ids, names, models, github, patterns, exclude = values
        if any(provider_id(val) is None for val in ids):
            raise ValueError("Invalid OpenAlex institution ID")
        if any(not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,38})", v) for v in github):
            raise ValueError("Invalid GitHub owner")
        rows.append(Institution(code, row["canonical_name"], row["signal_tier"], row["category"], row["region"],
                                tuple(provider_id(x) for x in ids), tuple(names), tuple(models), tuple(github),
                                tuple(re.compile(p, re.I) for p in patterns),
                                tuple(re.compile(p, re.I) for p in exclude)))
    indexes(rows)
    return rows


def indexes(rows, hydrated=None):
    by_id, by_name, by_slug, by_family = {}, {}, {}, {}
    conflicting_families = set()
    for row in rows:
        if row.institution_id in by_slug:
            raise ValueError("Duplicate institution identity")
        by_slug[row.institution_id] = row
        for code in row.openalex_ids or (hydrated or {}).get(row.institution_id, ()):
            if code in by_id and by_id[code] != row:
                raise ValueError("OpenAlex institution IDs conflict")
            by_id[code] = row
        for alias in (row.label, *row.openalex_display_names):
            key = normalize_label(alias)
            if key in by_name and by_name[key] != row:
                raise ValueError("Institution alias belongs to multiple organizations")
            by_name[key] = row
        for name in row.model_families:
            key = normalize_label(name)
            if key in by_family and by_family[key] != row:
                conflicting_families.add(key)
            by_family[key] = row
    # Shared family names are reportable warnings, not sufficient attribution.
    for key in conflicting_families:
        del by_family[key]
    return by_id, by_name, by_slug, by_family


def matches_affiliation(text, rows):
    """Use raw affiliation text only, never infer employers from title or abstract."""
    if not isinstance(text, str) or len(text) > 4096:
        return ()
    return tuple(row for row in rows
                 if not any(p.search(text) for p in row.exclude_patterns)
                 and any(p.search(text) for p in row.raw_patterns))


def github_index(rows):
    owners = defaultdict(set)
    for row in rows:
        for owner in row.github_orgs:
            owners[owner.casefold()].add(row.institution_id)
    return {owner: tuple(sorted(ids)) for owner, ids in owners.items()}


def resolve_publisher(organization, model_family, index):
    """Use the catalog's own publisher, with a curated exact family only when missing."""
    _, names, rows, families = index
    org, family = normalize_label(organization), normalize_label(model_family)
    if org in names:
        return names[org]
    if not org:
        return families.get(family)
    # Strip a registry's explanatory suffix for a catalog publisher (never an affiliation).
    matches = {row for name, row in names.items()
               if name.split(" (", 1)[0] == org and not any(p.search(organization) for p in row.exclude_patterns)}
    matches.update(matches_affiliation(organization, rows.values()))
    return next(iter(matches)) if len(matches) == 1 else None


def publisher_reference(organization, index):
    match = resolve_publisher(organization, "", index)
    return {"institution_id": match.institution_id if match else None,
            "publisher": match.label if match else organization}
