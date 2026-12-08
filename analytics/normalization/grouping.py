"""Evidence-bounded release event grouping. A common PDF alone is not evidence."""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date
import hashlib
import re
from urllib.parse import urlsplit

from pydantic import Field

from analytics.schemas import Contract, DisclosureTier, Text, VariantRole


R = VariantRole
SIZE = r"[ea]?\d+(?:-\d+)?b(?:-?a\d+(?:-\d+)?b)?"
PACK_TOKENS = r"fp8|fp4|nvfp4|gguf|gptq|awq|int[248]|q[2-8]|quant|litert"
STAGE = r"base|midtrain|sft|stage-?[1-9]\d*"
PAPER_KINDS = {"technical report", "system card", "official technical page"}


class VariantOverride(Contract):
    anchor_catalog_id: Text
    reason: Text
    variant_role: VariantRole | None = None


class DocumentOverride(Contract):
    # Avoid applying an older decision to a different URL.
    expected_url: Text
    reason: Text
    disclosure_tier: DisclosureTier


class Overrides(Contract):
    version: int = Field(ge=1, le=1)
    variants: dict[Text, VariantOverride] = Field(default_factory=dict)
    documents: dict[Text, DocumentOverride] = Field(default_factory=dict)


@dataclass(frozen=True)
class Group:
    key: str
    name: str
    publisher: str


@dataclass(frozen=True)
class Assignment:
    group: Group
    role: VariantRole
    rule: str


@dataclass(frozen=True)
class Cohort:
    vendor: str
    key: str
    name: str
    pattern: str
    start: str
    end: str
    anchor: str | None = None
    require_any: tuple[str, ...] = ()


# Families with explicit release-scoped patterns and catalog time bounds.
# A later release or distinct role (e.g. Sigma's October originals) is not absorbed.
COHORTS = (
    Cohort("nvidia", "nemotron-labs-sigma-distill", "Nemotron-Labs-Sigma distillation",
           rf"nemotron-labs-sigma-distill-(?:spec-{SIZE}|{SIZE}-nfe[0-9]+)",
           "2026-11-09", "2026-11-09", require_any=("distill", "draft")),
    Cohort("openbmb", "minicpm5-15b-a2-5b", "MiniCPM5-15B-A2.5B",
           r"minicpm5-15b-a2-5b(?:-(?:sft|base|midtrain|litert|q[2-8]-[a-z0-9-]+-gguf|fp8|nvfp4))?",
           "2026-11-18", "2026-12-04", "minicpm5-15b-a2-5b"),
    Cohort("allenai", "molmoweb-2", "MolmoWeb 2",
           rf"molmoweb-2|molmoweb2-{SIZE}(?:-stage-?[1-9]\d*)?",
           "2026-11-26", "2026-12-02", "molmoweb-2"),
    *(Cohort("inclusionai", f"ling-3-0-{branch}-base", f"Ling-3.0-{branch}-Base",
             rf"ling-3-0-{branch}-base(?:-(?:midtrain|[0-9]+t|sft))?",
             "2026-08-11", "2026-08-11", f"ling-3-0-{branch}-base",
             ("checkpoints during the training process",))
      for branch in ("flash", "tiny")),
    Cohort("tencent", "wemm-ecom", "WeMM-Ecom", rf"wemm-ecom-{SIZE}",
           "2026-11-18", "2026-11-18"),
    Cohort("nvidia", "nemotron-labs-teacher", "NVIDIA Nemotron Labs Teacher",
           r"nvidia-nemotron-labs-teacher-(?:stem|instruction-following|competition-coding|chat|general-reasoning)",
           "2026-08-14", "2026-08-14"),
)


def catalog_key(value):
    return "/".join(re.sub(r"[^a-z0-9]+", "-", part.casefold()).strip("-") for part in value.split("/"))


def full_date(value):
    return date.fromisoformat(value) if len(value) == 10 else None


def within(left, right, days):
    a, b = full_date(left), full_date(right)
    return abs((a - b).days) <= days if a and b else left == right


def packaging(key):
    if re.search(r"(?:^|-)litert$", key):
        return "litert"
    if re.search(r"(?:^|-)gguf$", key):
        return "gguf"
    return None


def role_of(key, *, sized=False, domain=False):
    if re.search(rf"(?:^|-)(?:{PACK_TOKENS})(?:-|$)", key):
        return R.QUANTIZED  # LiteRT is packaging; the separate field disambiguates.
    if re.search(rf"(?:^|-)(?:{STAGE})(?:-|$)", key):
        return R.INTERMEDIATE_STAGE
    if re.search(r"(?:^|-)distill(?:ed)?(?:-|$)", key):
        return R.DISTILLED
    if domain:
        return R.DOMAIN_FINETUNE
    if sized:
        return R.SIZE_VARIANT
    return R.FLAGSHIP


def current_group(row):
    return Group(row["key"], row["model"], row["org"])


def event_role(row, cohort):
    slug = row["key"].split("/", 1)[1]
    return role_of(
        slug, sized=slug != cohort.anchor, domain=cohort.key == "nemotron-labs-teacher",
    )


def classify_groups(rows, overrides):
    by_id = {row["id"]: row for row in rows}
    if len(by_id) != len(rows) or len({r["key"] for r in rows}) != len(rows):
        raise ValueError("Duplicate catalog identity")
    unknown = (set(overrides.variants) | set(overrides.documents)) - by_id.keys()
    if unknown:
        raise ValueError(f"Unknown override catalog IDs: {sorted(unknown)}")
    result = {row["id"]: Assignment(current_group(row), role_of(row["key"].split("/")[1]), "singleton") for row in rows}
    by_key = {row["key"]: row for row in rows}

    for c in COHORTS:
        if c.anchor and f"{c.vendor}/{c.anchor}" not in by_key:
            continue
        matches = []
        for row in rows:
            vendor, slug = row["key"].split("/", 1)
            highlight = ((row["report"] or {}).get("highlights") or "").casefold()
            if (
                vendor == c.vendor and re.fullmatch(c.pattern, slug) and
                c.start <= row["released_on"] <= c.end and
                (slug == c.anchor or not c.require_any or any(x in highlight for x in c.require_any))
            ):
                matches.append(row)
        if len(matches) < 2 or c.anchor and not any(r["key"] == f"{c.vendor}/{c.anchor}" for r in matches):
            continue
        group = Group(f"{c.vendor}/{c.key}", c.name, matches[0]["org"])
        for row in matches:
            if result[row["id"]].rule != "singleton":
                raise ValueError("Ambiguous event cohort")
            result[row["id"]] = Assignment(group, event_role(row, c), f"registered-cohort:{c.key}")

    # Shared source + an exact size-only family stem + a bounded, complete cohort.
    # Different family names, preview flags, unrelated domains, and same-paper revisions don't match.
    paper_groups = defaultdict(list)
    for row in rows:
        report = row["report"] or {}
        if result[row["id"]].rule != "singleton" or report.get("kind") not in PAPER_KINDS:
            continue
        candidate = re.fullmatch(rf"(.+?)-{SIZE}", row["key"])
        if candidate and report.get("url"):
            paper_groups[(candidate.group(1), report["url"], report.get("revision"))].append(row)
    for (family, url, revision), group_rows in sorted(paper_groups.items(), key=lambda x: repr(x[0])):
        if len(group_rows) < 2:
            continue
        dates = [r["released_on"] for r in group_rows]
        if not within(min(dates), max(dates), 14):
            continue
        version = hashlib.sha256(f"{url}\n{revision or ''}".encode()).hexdigest()[:16]
        group = Group(f"{family}@{version}", family.split("/", 1)[1], group_rows[0]["org"])
        for row in group_rows:
            result[row["id"]] = Assignment(group, R.SIZE_VARIANT, "same-family-size-and-source")

    # Resolve close, exact parent matches without transitive suffix guessing.
    # HF repository refs are used only when the input explicitly records a packaging parent.
    by_hf = defaultdict(list)
    for row in rows:
        loc = urlsplit(row["release_url"])
        parts = loc.path.strip("/").split("/")
        if loc.hostname == "huggingface.co" and len(parts) >= 2:
            by_hf[catalog_key("/".join(parts[:2]))].append(row)

    automatic = result.copy()
    for row in rows:
        rid, key = row["id"], row["key"]
        if automatic[rid].rule != "singleton":
            continue
        role = automatic[rid].role
        parent = None
        why = ""
        if row.get("base_model") and role == R.QUANTIZED:
            ref = catalog_key(row["base_model"])
            choices = by_hf.get(ref) or ([by_key[ref]] if ref in by_key else [])
            if len(choices) == 1:
                parent, why = choices[0], "explicit-packaging-parent"
        if parent is None:
            match = re.fullmatch(rf"(.+?)-(?:{PACK_TOKENS}|{STAGE})", key)
            if match:
                stem = match.group(1)
                parent, why = by_key.get(stem), "exact-name-checkpoint-or-packaging"
                # Match a full-precision anchor only when the packaging stem is exact and unambiguous.
                if parent is None and role == R.QUANTIZED:
                    same = [by_key[x] for x in (f"{stem}-bf16", f"{stem}-fp16") if x in by_key]
                    if len(same) == 1:
                        parent = same[0]
            if parent is None and role == R.INTERMEDIATE_STAGE:
                base = re.fullmatch(rf"(.+?)-(?:{STAGE})-(bf16|fp16)", key)
                if base:
                    parent, why = by_key.get(f"{base.group(1)}-{base.group(2)}"), "exact-name-checkpoint-or-packaging"
        if parent and parent["id"] != rid and within(row["released_on"], parent["released_on"], 35):
            if automatic[parent["id"]].role not in {R.QUANTIZED, R.INTERMEDIATE_STAGE}:
                result[rid] = Assignment(automatic[parent["id"]].group, role, why)

    # Overrides point to an existing anchor. A self-anchor forces its own release group.
    # Prohibit chains to make overrides independent of key/order and easier to review.
    for rid, rule in sorted(overrides.variants.items()):
        target = rule.anchor_catalog_id
        if target not in by_id:
            raise ValueError(f"Unknown override anchor: {target}")
        linked = overrides.variants.get(target)
        if target != rid and linked and linked.anchor_catalog_id != target:
            raise ValueError(f"Chained override anchor: {target}")
    original = result.copy()
    isolated_groups = {}
    for rid, rule in sorted(overrides.variants.items()):
        if rule.anchor_catalog_id != rid:
            continue
        group = current_group(by_id[rid])
        if any(key != rid and other.group.key == group.key and key not in overrides.variants
               for key, other in original.items()):
            group = replace(group, key=f"{group.key}@manual-split")
        isolated_groups[rid] = group
    for rid, rule in sorted(overrides.variants.items()):
        target = rule.anchor_catalog_id
        group = isolated_groups.get(target, original[target].group)
        result[rid] = Assignment(group, rule.variant_role or original[rid].role, f"override: {rule.reason}")
    return result
