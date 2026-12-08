"""Phase 1 contracts. These do not replace the live Observatory input schemas."""

from datetime import date
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints, field_validator, model_validator


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
ReleaseDate = Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}(-\d{2})?$")]
ArxivId = Annotated[str, StringConstraints(pattern=r"^\d{4}\.\d{4,5}(v[1-9]\d*)?$")]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    @field_validator("*", mode="after")
    @classmethod
    def validate_date_precision(cls, value, info):
        if info.field_name in ("released_on", "first_catalog_date"):
            date.fromisoformat(value if len(value) == 10 else value + "-01")
        return value


class VariantRole(StrEnum):
    FLAGSHIP = "flagship"
    SIZE_VARIANT = "size_variant"
    QUANTIZED = "quantized"
    INTERMEDIATE_STAGE = "intermediate_stage"
    DISTILLED = "distilled"
    DOMAIN_FINETUNE = "domain_finetune"


class DisclosureTier(StrEnum):
    FULL_REPORT = "tier_1_full_report"
    SYSTEM_CARD_OR_BLOG = "tier_2_system_card_or_blog"
    MODEL_CARD = "tier_3_model_card"
    STUB_OR_EMPTY = "tier_4_stub_or_empty"


class Domain(StrEnum):
    DATA = "data"
    ALGORITHM = "algorithm"
    INFRASTRUCTURE = "infrastructure"
    EVALUATION = "evaluation"


class NodeType(StrEnum):
    PROBLEM = "problem"
    MECHANISM = "mechanism"
    INFRA_COMPONENT = "infra_component"
    EVAL_PARADIGM = "eval_paradigm"


class SourceType(StrEnum):
    EXPLICIT_DISCLOSURE = "explicit_disclosure"
    EXTERNAL_ESTIMATE = "external_estimate"
    INDEPENDENT_EVAL = "independent_eval"
    UNKNOWN = "unknown"
    CONFLICT = "conflict"


class Stance(StrEnum):
    ADOPTED_PRODUCTION = "adopted_production"
    ABLATED_REJECTED = "ablated_rejected"
    BASELINE_COMPARED = "baseline_compared"
    CITED_ONLY = "cited_only"
    NOT_DISCLOSED = "not_disclosed"


class ReleaseUnit(Contract):
    release_unit_id: Text
    name: Text
    publisher: Text
    first_catalog_date: ReleaseDate
    variant_ids: list[Text] = Field(min_length=1)


class ModelVariant(Contract):
    variant_id: Text
    catalog_key: Text
    name: Text
    publisher: Text
    released_on: ReleaseDate
    release_url: HttpUrl
    release_unit_id: Text
    variant_role: VariantRole
    assignment_rule: Text
    packaging: Literal["litert", "gguf"] | None = None
    base_model: Text | None = None
    document_id: Text


class Document(Contract):
    doc_id: Text
    disclosure_tier: DisclosureTier
    tier_basis: Text
    url: HttpUrl | None = None
    arxiv_id: ArxivId | None = None
    published_date: date | None = None
    fetched_date: date | None = None
    content_sha256: Sha256 | None = None
    archive_path: Text | None = None
    source_document_id: Text | None = None
    source_kind: Text | None = None
    source_revision: Text | None = None


class Concept(Contract):
    concept_id: Text
    canonical_name: Text
    aliases: list[Text] = Field(default_factory=list)
    domains: list[Domain] = Field(min_length=1)
    node_type: NodeType
    parent_id: Text | None = None

    @model_validator(mode="after")
    def refined(self):
        if self.parent_id == self.concept_id or len(set(self.domains)) != len(self.domains):
            raise ValueError("Invalid concept parent or duplicate domains")
        names = [self.canonical_name, *self.aliases]
        if len({x.casefold() for x in names}) != len(names):
            raise ValueError("Duplicate concept label")
        return self


class Evidence(Contract):
    evidence_id: Text
    doc_id: Text
    section_path: list[Text] = Field(min_length=1)
    page_or_anchor: Annotated[int, Field(strict=True, ge=1)] | Text
    # Keep source whitespace and punctuation intact.
    verbatim_quote: Annotated[str, StringConstraints(min_length=1, pattern=r"\S")]
    extraction_method: Text
    source_type: SourceType
    verified_in_source: Annotated[bool, Field(strict=True)]
    human_reviewed: Annotated[bool, Field(strict=True)]


class AdoptionFact(Contract):
    record_type: Literal["adoption_fact"] = "adoption_fact"
    fact_id: Text
    release_unit_id: Text
    concept_id: Text
    evidence_ids: list[Text] = Field(min_length=1)
    stance: Stance = Field(description=(
        "Only finalized use is production adoption. Ablations, baselines and citations are not adoption. "
        "Non-disclosure is an explicit source statement, not absence of a match."
    ))


class Experiment(Contract):
    record_type: Literal["experiment"] = "experiment"
    experiment_id: Text
    release_unit_id: Text
    evidence_ids: list[Text] = Field(min_length=1)
    metric: Text
    value: Annotated[float, Field(strict=True)]
    unit: Text
    conditions: dict[Text, Text | None]


class Hypothesis(Contract):
    record_type: Literal["hypothesis"] = "hypothesis"
    hypothesis_id: Text
    statement: Text
    proposed_on: date
    falsification_criterion: Text
    status: Literal["untested", "supported", "not_supported", "inconclusive"] = "untested"


class Phase1Snapshot(Contract):
    release_units: list[ReleaseUnit]
    model_variants: list[ModelVariant]
    documents: list[Document]
    concepts: list[Concept] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    adoption_facts: list[AdoptionFact] = Field(default_factory=list)
    experiments: list[Experiment] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)

    @model_validator(mode="after")
    def foreign_keys(self):
        def index(records, field):
            result = {getattr(record, field): record for record in records}
            if len(result) != len(records):
                raise ValueError(f"Duplicate {field}")
            return result

        units = index(self.release_units, "release_unit_id")
        variants = index(self.model_variants, "variant_id")
        documents = index(self.documents, "doc_id")
        concepts = index(self.concepts, "concept_id")
        evidence = index(self.evidence, "evidence_id")
        index(self.adoption_facts, "fact_id")
        index(self.experiments, "experiment_id")
        index(self.hypotheses, "hypothesis_id")
        memberships = {}
        unit_documents = {unit_id: set() for unit_id in units}
        for unit in units.values():
            for member in unit.variant_ids:
                if member not in variants or member in memberships:
                    raise ValueError(f"Unknown or repeated release membership: {member}")
                memberships[member] = unit.release_unit_id
        for variant in variants.values():
            if memberships.get(variant.variant_id) != variant.release_unit_id or variant.document_id not in documents:
                raise ValueError(f"Orphan or inconsistent variant: {variant.variant_id}")
            unit_documents[variant.release_unit_id].add(variant.document_id)
        for concept in concepts.values():
            parents = {concept.concept_id}
            parent_id = concept.parent_id
            while parent_id is not None:
                if parent_id in parents or parent_id not in concepts:
                    raise ValueError("Unknown or cyclic concept parent")
                parents.add(parent_id)
                parent_id = concepts[parent_id].parent_id
        if any(item.doc_id not in documents for item in evidence.values()):
            raise ValueError("Evidence references an unknown document")
        for record in [*self.adoption_facts, *self.experiments]:
            if record.release_unit_id not in units or any(ref not in evidence for ref in record.evidence_ids):
                raise ValueError("Unknown factual subject or evidence")
            if len(set(record.evidence_ids)) != len(record.evidence_ids):
                raise ValueError("Duplicate evidence references")
        for fact in self.adoption_facts:
            if fact.concept_id not in concepts:
                raise ValueError("Adoption fact references unknown concept")
            if fact.stance in (Stance.ADOPTED_PRODUCTION, Stance.NOT_DISCLOSED) and not any(
                evidence[key].verified_in_source and evidence[key].source_type == SourceType.EXPLICIT_DISCLOSURE
                and evidence[key].doc_id in unit_documents[fact.release_unit_id]
                for key in fact.evidence_ids
            ):
                raise ValueError("Production adoption and explicit non-disclosure require verified disclosure evidence")
        return self
