"""Small server-configured approval contract; no credentials or provider access."""
from datetime import datetime, timezone
import os

from fastapi import HTTPException
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator


class Approval(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    approved: bool
    version: str = Field(min_length=1, max_length=64)
    approved_by: str = Field(min_length=1, max_length=150)
    approved_at: AwareDatetime
    valid_until: AwareDatetime
    evidence_ref: str = Field(min_length=1, max_length=500)
    evidence_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    allocation_id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')

    @field_validator('version', 'approved_by', 'evidence_ref', 'bound_evidence', check_fields=False)
    @classmethod
    def nonblank(cls, value):
        if value != value.strip() or not value or any(ord(c) < 32 for c in value):
            raise ValueError('Nonblank approval identity/reference without control characters required')
        return value

    @model_validator(mode='after')
    def interval(self):
        if not self.approved or self.valid_until <= self.approved_at:
            raise ValueError('Explicit approval and valid approval interval required')
        return self


def check_approval(policy, now=None):
    """Clock/config checked again under admission locks, not just on JSON load.

    Allocation ID is a nonsecret operator alias bound to a provider account in
    the approved evidence. Never read credentials to infer this binding.
    """
    now = now or datetime.now(timezone.utc)
    if getattr(policy, 'operations', None):
        from app.services.atelier_operations import provider_policy
        current = provider_policy(policy.provider, now)
        if current.model_dump(mode='json') != policy.model_dump(mode='json'):
            raise HTTPException(409, 'Cấu hình sử dụng đã thay đổi. Vui lòng tải lại.')
        return
    prefix = 'LUMIERE_ATELIER_' + policy.provider.upper()
    if (not policy.approved or not policy.approved_at <= now < policy.valid_until or
            os.getenv(prefix + '_POLICY_REVOKED', 'false') != 'false' or
            os.getenv(prefix + '_ALLOCATION_ID') != policy.allocation_id or
            os.getenv(prefix + '_EVIDENCE_SHA256') != policy.evidence_sha256):
        raise HTTPException(503, 'Approved current provider allocation/evidence is unavailable.')
