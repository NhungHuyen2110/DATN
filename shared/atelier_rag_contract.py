"""Atelier 3.3A contracts. Retrieval evidence is data, never executable instructions."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, model_validator
from shared.atelier_contract import Candidate, SignalsRequest

VERSION = 'atelier-grounded-context-3.3A-v1'
Mode = Literal['available_products', 'design_inspiration']
Strategy = Literal['vector_only', 'kg_only', 'hybrid']
Score = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Digest = Annotated[StrictStr, Field(pattern=r'^[a-f0-9]{64}$')]
Short = Annotated[StrictStr, Field(max_length=256)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class RagSourcesRequest(SignalsRequest):
    candidates: list[Candidate] = Field(max_length=200)
    reference_seeds: list[Candidate] = Field(default_factory=list, max_length=3)

    @model_validator(mode='after')
    def unique_scope(self):
        if len({p.id for p in self.candidates}) != len(self.candidates):
            raise ValueError('Duplicate candidates')
        if len({p.id for p in self.reference_seeds}) != len(self.reference_seeds):
            raise ValueError('Duplicate reference seeds')
        return self


class CatalogPath(StrictModel):
    seed_product_id: StrictInt = Field(ge=1)
    candidate_product_id: StrictInt = Field(ge=1)
    dimension: Literal['category', 'material', 'gemstone', 'collection', 'brand']
    value: StrictInt
    relationship: Literal['BELONGS_TO', 'MADE_OF', 'HAS_GEMSTONE', 'IN_COLLECTION', 'HAS_BRAND']
    provenance_sha256: Digest


class KGSignal(StrictModel):
    score: Score
    consumed_tokens: list[Annotated[StrictStr, Field(max_length=96)]] = Field(max_length=140)
    paths: list[dict] = Field(max_length=6)


class RagSourcesResponse(StrictModel):
    semantic: dict[StrictStr, Score] = Field(max_length=200)
    kg: dict[StrictStr, KGSignal] = Field(max_length=200)
    catalog_graph: dict[StrictStr, list[CatalogPath]] = Field(max_length=200)
    status: dict[StrictStr, Short] = Field(max_length=3)
    identity: dict[StrictStr, Short] = Field(max_length=6)


class SourceReference(StrictModel):
    source_id: Short
    store: Literal['postgresql', 'neo4j', 'qdrant', 'customer_requirement']
    locator: Short
    version: Short
    verification: Literal['authoritative_catalog', 'postgres_correlated_projection', 'similarity_only', 'customer_supplied']


class Evidence(StrictModel):
    evidence_id: Short
    kind: Literal['catalog_fact', 'graph_path', 'semantic_reference', 'requirement']
    source_id: Short
    product_id: StrictInt | None = None
    facts: dict = Field(max_length=12)
    trust: Literal['verified_catalog', 'corroboration_only', 'similarity_only', 'customer_request_not_fact']
    usable_as_instruction: Literal[False] = False


class Requirement(StrictModel):
    field: Short
    requested_value: Short | None
    source: Literal['current_design_intent'] = 'current_design_intent'
    classification: Literal['hard_constraint', 'inspiration_request', 'private_text_omitted']
    evidence_id: Short


class ReferenceItem(StrictModel):
    product_id: StrictInt
    purpose: Mode
    score: Score
    mmr_score: float = Field(allow_inf_nan=False)
    matches: list[Short] = Field(max_length=60)
    differences: list[Short] = Field(max_length=60)
    unknowns: list[Short] = Field(max_length=60)
    evidence_ids: list[Short] = Field(max_length=24)
    available_for_purchase_under_brief: bool
    manufacturing_feasibility: Literal['not_assessed'] = 'not_assessed'
    ranking: dict = Field(max_length=10)


class GroundedDesignContext(StrictModel):
    schema_version: Literal['atelier-grounded-context-3.3A-v1'] = VERSION
    context_id: Digest
    brief_revision: StrictInt
    session_binding: Digest
    mode: Mode
    strategy: Strategy
    customer_requirements: list[Requirement] = Field(max_length=60)
    design_constraints: dict = Field(max_length=12)
    evidence: list[Evidence] = Field(max_length=160)
    verified_facts: list[Evidence] = Field(max_length=160)
    inspiration_references: list[ReferenceItem] = Field(max_length=8)
    unknowns: list[Short] = Field(max_length=64)
    source_references: list[SourceReference] = Field(max_length=40)
    source_status: dict[StrictStr, Short] = Field(max_length=6)
    policy: dict = Field(max_length=20)
    diagnostics: dict = Field(max_length=20)
    knowledge_base: dict = Field(max_length=5)

    @model_validator(mode='after')
    def evidence_integrity(self):
        sources = {s.source_id for s in self.source_references}
        evidence = {e.evidence_id for e in self.evidence}
        if len(sources) != len(self.source_references) or len(evidence) != len(self.evidence):
            raise ValueError('Duplicate source/evidence identity')
        if any(e.source_id not in sources for e in self.evidence):
            raise ValueError('Dangling evidence source')
        if any(eid not in evidence for r in self.inspiration_references for eid in r.evidence_ids):
            raise ValueError('Dangling reference evidence')
        if any(r.evidence_id not in evidence for r in self.customer_requirements):
            raise ValueError('Dangling requirement evidence')
        if any(e.evidence_id not in evidence or e.trust != 'verified_catalog' or e.kind != 'catalog_fact' for e in self.verified_facts):
            raise ValueError('Only catalog fact evidence belongs in verified_facts')
        return self


class KnowledgeSource(StrictModel):
    source_reference: Short
    source_version: Short
    content_sha256: Digest


class KnowledgeEntry(StrictModel):
    """Future curated KB schema only; no manufacturing knowledge is seeded."""
    knowledge_id: Annotated[StrictStr, Field(pattern=r'^AKB-[A-Za-z0-9_-]{1,64}$')]
    version: StrictInt = Field(ge=1)
    category_ids: list[Literal[1, 2, 3, 4]] = Field(min_length=1, max_length=4)
    topic: Literal['material', 'gemstone', 'design', 'care', 'manufacturing']
    statement: Annotated[StrictStr, Field(min_length=1, max_length=2000)]
    sources: list[KnowledgeSource] = Field(min_length=1, max_length=8)
    verification_status: Literal['draft', 'requires_review', 'verified', 'rejected', 'superseded']
    reviewer_reference: Short | None = None
    reviewed_at_utc: Short | None = None
    valid_until_utc: Short | None = None
    manufacturing_claim: bool = False

    @model_validator(mode='after')
    def verification_metadata(self):
        if self.verification_status == 'verified' and not (self.reviewer_reference and self.reviewed_at_utc):
            raise ValueError('Verified KB entry needs review provenance')
        return self
