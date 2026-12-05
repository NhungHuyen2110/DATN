"""Bounded server-to-server DTO. Never forwards identity or free-form customer text."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr

Component = Literal['content', 'semantic', 'kg', 'behavior']


class Candidate(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    id: StrictInt = Field(ge=1, le=2147483647)
    attributes: dict[StrictStr, StrictInt] = Field(max_length=6)
    reviews: dict[StrictStr, dict] = Field(default_factory=dict, max_length=8)


class Anchor(Candidate):
    evidence_key: StrictStr = Field(pattern='^[a-f0-9]{64}$')
    source: Literal['wishlist', 'delivered_paid']


class SignalsRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    candidates: list[Candidate] = Field(max_length=1000)
    query: StrictStr = Field(max_length=1200)
    anchors: list[Anchor] = Field(default_factory=list, max_length=20)
    graph_key: StrictStr | None = Field(default=None, pattern='^[a-f0-9-]{36}$')
    profile_fingerprint: StrictStr | None = Field(default=None, pattern='^[a-f0-9]{64}$')
    suppressed_dimensions: list[StrictStr] = Field(default_factory=list, max_length=6)
    components: list[Component] = Field(default_factory=lambda: ['semantic', 'kg'], max_length=4)
