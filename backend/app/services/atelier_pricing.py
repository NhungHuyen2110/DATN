"""Operator-controlled estimate inputs. No catalog price inference or AI pricing.

Only a versioned, approved policy with an exact verified design/image binding can
produce an estimate. The default is unavailable; no production numbers ship here.
"""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import json
import os
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator, model_validator
from shared.atelier_dispatch import digest

VERSION = 'atelier-pricing-v1'
# Compatible with existing order_items Numeric(18,2), whole VND only.
MAX_VND = Decimal('9999999999999999')
HASH = r'^[0-9a-f]{64}$'


def decimal_value(value, *, maximum=MAX_VND):
    if isinstance(value, bool) or not isinstance(value, (str, int, Decimal)):
        raise ValueError('A decimal string or integer is required')
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError):
        raise ValueError('Invalid decimal') from None
    if not result.is_finite() or not 0 <= result <= maximum:
        raise ValueError('Amount outside supported limits')
    return result


def official_amount(value):
    amount = decimal_value(value)
    if amount <= 0 or amount != amount.to_integral_value():
        raise ValueError('Official price must be a positive whole VND amount')
    return amount


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')

    @field_validator('*')
    @classmethod
    def safe_text(cls,value):
        if isinstance(value,str) and (not value.strip() or any(ord(c)<32 and c not in '\n\t\r' for c in value)):
            raise ValueError('Nonblank text without control characters required')
        return value


class Component(StrictModel):
    kind: Literal['category','material','gemstone','labor','complexity','surcharge']
    label: StrictStr = Field(min_length=1, max_length=120)
    quantity: Decimal
    unit: Literal['item','gram','stone','hour']
    unit_price_vnd: Decimal
    evidence: StrictStr = Field(min_length=1, max_length=500)

    @field_validator('quantity', mode='before')
    @classmethod
    def quantity_decimal(cls, value):
        result = decimal_value(value, maximum=Decimal('1000000'))
        if result <= 0 or result.as_tuple().exponent < -6:
            raise ValueError('Positive quantity, at most six decimal places')
        return result

    @field_validator('unit_price_vnd', mode='before')
    @classmethod
    def rate_decimal(cls, value):
        result = decimal_value(value)
        if result.as_tuple().exponent < -2:
            raise ValueError('At most two decimal places')
        return result


class VerifiedInputs(StrictModel):
    design_id: UUID
    requirements_sha256: str = Field(pattern=HASH)
    proposal_sha256: str = Field(pattern=HASH)
    selected_generation_id: UUID
    category_id: int = Field(gt=0, strict=True)
    material_id: int = Field(gt=0, strict=True)
    gemstone_id: int | None = Field(default=None, gt=0, strict=True)
    stone_free: bool = Field(strict=True)
    verified_by: StrictStr = Field(min_length=1, max_length=120)
    basis: StrictStr = Field(min_length=1, max_length=1000)
    limitations: StrictStr = Field(min_length=1, max_length=1000)
    components: list[Component] = Field(min_length=1, max_length=20)

    @model_validator(mode='after')
    def coverage(self):
        kinds = {c.kind for c in self.components}
        required = {'category','material','labor','complexity','surcharge'}
        if not self.stone_free:
            required.add('gemstone')
        if not required <= kinds or (self.stone_free and ('gemstone' in kinds or self.gemstone_id is not None)) or (not self.stone_free and self.gemstone_id is None):
            raise ValueError('Every cost component needs an explicit verified basis, including zero fees')
        return self


class Policy(StrictModel):
    schema_version: Literal['atelier-pricing-v1']
    version: StrictStr = Field(min_length=1, max_length=64)
    approved: Literal[True]
    approved_by: StrictStr = Field(min_length=1, max_length=120)
    approval_evidence: StrictStr = Field(min_length=1, max_length=1000)
    approved_at: datetime
    valid_until: datetime
    currency: Literal['VND']
    rounding: Literal['component_half_up_whole_vnd']
    inputs: list[VerifiedInputs] = Field(min_length=1, max_length=100)

    @field_validator('approved', mode='before')
    @classmethod
    def approved_boolean(cls, value):
        if value is not True:
            raise ValueError('Explicit approval required')
        return value

    @model_validator(mode='after')
    def validate_policy(self):
        if any(v.utcoffset() is None for v in (self.approved_at, self.valid_until)) or self.valid_until <= self.approved_at:
            raise ValueError('Valid timezone-aware approval window required')
        if len({x.design_id for x in self.inputs}) != len(self.inputs):
            raise ValueError('Ambiguous design inputs')
        return self


def load_policy(now=None):
    if os.getenv('LUMIERE_ATELIER_PRICING_POLICY_REVOKED', 'false') != 'false':
        return None
    raw = os.getenv('LUMIERE_ATELIER_PRICING_POLICY')
    if not raw:
        return None
    try:
        if len(raw.encode()) > 262144:
            return None
        policy = Policy.model_validate(json.loads(raw))
        now = now or datetime.now(timezone.utc)
        return policy if policy.approved_at <= now < policy.valid_until else None
    except (ValueError, TypeError):
        return None


def binding(design):
    return dict(design_id=str(design.id), requirements_sha256=design.requirements_sha256,
                proposal_sha256=design.proposal_sha256, selected_generation_id=str(design.selected_generation_id),
                category_id=design.category_id, material_id=design.material_id,
                gemstone_id=design.gemstone_id, stone_free=design.stone_free)


def manual_snapshot(design,image,now,status,missing):
    snapshot = dict(schema_version=VERSION,status=status,currency='VND',policy_version=None,
        inputs=binding(design),components=[],total_vnd=None,missing=missing,calculated_at=now.isoformat(),
        selected_image_sha256=image.image_sha256 if image else None,
        selected_image_version=image.version if image else None,
        estimate_basis='Manual manufacturing quote required; no estimated amount is asserted.',
        limitations='Material weight, stone specifications and manufacturing costs are not inferred from concept images.')
    snapshot['sha256'] = digest(snapshot)
    return snapshot


def calculate(design, image, policy, now):
    if policy is None:
        return manual_snapshot(design,image,now,'pricing_unavailable',['approved_pricing_policy',
            'verified_material_quantity_and_rates',
            'verified_stone_specification_and_rates' if not design.stone_free else 'verified_stone_free_basis',
            'category_labor_complexity_surcharge_basis'])
    inputs = next((x for x in policy.inputs if str(x.design_id) == str(design.id)), None)
    if inputs is None or any(inputs.model_dump(mode='json')[k] != v for k,v in binding(design).items()):
        return manual_snapshot(design,image,now,'requires_manual_quote',['verified_material_quantity_and_rates',
            'verified_stone_specification_and_rates' if not design.stone_free else 'verified_stone_free_basis',
            'category_labor_complexity_surcharge_basis', 'exact_design_image_policy_binding'])
    if not (image and image.design_id == design.id and image.user_id == design.user_id and image.kind == 'image'
            and image.status == 'succeeded' and image.id == design.selected_generation_id
            and image.proposal_sha256 == design.proposal_sha256):
        return manual_snapshot(design,image,now,'requires_manual_quote',['successful_selected_image'])
    lines = []
    with localcontext() as ctx:
        ctx.prec = 60
        for component in inputs.components:
            amount = (component.quantity * component.unit_price_vnd).quantize(Decimal('1'), rounding=ROUND_HALF_UP)
            decimal_value(amount)
            lines.append({**component.model_dump(mode='json'), 'amount_vnd':str(amount)})
        total = sum((Decimal(x['amount_vnd']) for x in lines), Decimal(0))
        official_amount(total)
    snapshot = dict(schema_version=VERSION, status='estimated', currency='VND',
        policy_version=policy.version, policy_sha256=digest(policy.model_dump(mode='json')),
        policy_approval={'by':policy.approved_by,'at':policy.approved_at.isoformat(),'evidence':policy.approval_evidence},
        rounding=policy.rounding, inputs=inputs.model_dump(mode='json'), components=lines,
        total_vnd=str(total), calculated_at=now.isoformat(), selected_image_sha256=image.image_sha256,
        selected_image_version=image.version, estimate_basis=inputs.basis, limitations=inputs.limitations)
    snapshot['sha256'] = digest(snapshot)
    if len(json.dumps(snapshot, ensure_ascii=False).encode()) > 30000:
        raise ValueError('Pricing snapshot exceeds supported size')
    return snapshot


def valid_snapshot(design, image):
    snapshot = design.pricing_snapshot
    if not isinstance(snapshot, dict) or snapshot.get('status') not in ('estimated','pricing_unavailable','requires_manual_quote'):
        return False
    try:
        copy = dict(snapshot); sha = copy.pop('sha256')
        amount_valid = (official_amount(snapshot['total_vnd']) == design.estimated_price_vnd if snapshot['status']=='estimated'
            else snapshot.get('total_vnd') is None and design.estimated_price_vnd is None and bool(snapshot.get('missing')))
        return (sha == digest(copy) and snapshot['schema_version'] == VERSION and snapshot['currency'] == 'VND' and amount_valid
            and all(snapshot['inputs'][k] == v for k,v in binding(design).items())
            and image is not None and image.status == 'succeeded' and image.kind == 'image'
            and image.id == design.selected_generation_id and image.design_id == design.id and image.user_id == design.user_id
            and image.proposal_sha256 == design.proposal_sha256 and snapshot['selected_image_version'] == image.version
            and snapshot['selected_image_sha256'] == image.image_sha256)
    except (KeyError, ValueError, TypeError):
        return False
