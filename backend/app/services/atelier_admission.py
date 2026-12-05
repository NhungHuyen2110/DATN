"""Business-owned durable admission. All provider I/O happens after these commits."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING
import hashlib
import json
import os
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, case, cast, func, Numeric, or_, select, text

from app.models import AtelierDesign as Design, AtelierGenerationRun as Run, AtelierAIUsage as Usage, User
from shared.atelier_dispatch import MODEL, METRICS, digest
from shared.atelier_image import MODEL as IMAGE_MODEL, estimated_neurons
from typing import Literal
from app.services.atelier_policy import Approval, check_approval


class Budget(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    calls: int = Field(gt=0)
    tokens: int = Field(gt=0)


class ContentLimits(Approval):
    model_config = ConfigDict(extra='forbid', strict=True)
    approved: bool
    atelier_allocation_with_external_headroom: bool
    version: str = Field(min_length=1, max_length=64)
    provider: Literal['groq']
    model: Literal[MODEL]
    bound_method: str
    bound_evidence: str = Field(min_length=1, max_length=200)
    max_wire_bytes: int = Field(gt=0, le=65536)
    approved_overhead_tokens: int = Field(gt=0)
    reservation_tokens: int = Field(gt=0)
    global_budget: Budget
    provider_budget: Budget
    account_budget: Budget
    global_concurrency: int = Field(gt=0)
    provider_concurrency: int = Field(gt=0)
    account_concurrency: int = Field(ge=1, le=1)
    rate_window_seconds: int = Field(gt=0)
    rate_max_requests: int = Field(gt=0)
    cooldown_seconds: int = Field(ge=0)
    window_seconds: int = Field(gt=0)
    reservation_ttl_seconds: int = Field(ge=90, le=600)
    short_window_seconds: Literal[60]
    short_window_budget: Budget
    long_window_seconds: Literal[86400]
    long_window_budget: Budget

class Policy(ContentLimits):
    @model_validator(mode='after')
    def approved_bound(self):
        if (not self.approved or not self.atelier_allocation_with_external_headroom or
                self.provider != 'groq' or self.model != MODEL or
                self.bound_method != 'approved_utf8_bytes_plus_overhead_v1' or
                self.reservation_tokens < self.max_wire_bytes + self.approved_overhead_tokens + 640):
            raise ValueError('Approved model-specific conservative bound and Atelier allocation required')
        return self


def load_policy():
    from app.services import atelier_operations as operations
    if operations.selected():
        return operations.provider_policy('groq')
    if os.getenv('LUMIERE_ATELIER_PERSISTENT_GENERATION_ENABLED') != 'true':
        raise HTTPException(503, 'Persistent generation is disabled.')
    try:
        policy = Policy.model_validate_json(os.environ['LUMIERE_ATELIER_ADMISSION_POLICY'])
        check_approval(policy)
        return policy
    except (KeyError, ValueError):
        raise HTTPException(503, 'Approved admission policy/resource bound is unavailable.') from None


def lock_id(value):
    return int.from_bytes(hashlib.sha256(('lumiere:atelier:v1:' + value).encode()).digest()[:8], 'big', signed=True)


def locks(db, provider, user_id):
    if db.connection().get_isolation_level() != 'READ COMMITTED':
        raise HTTPException(503, 'Admission requires READ COMMITTED.')
    for scope in ('global', 'provider:' + provider, 'account:' + str(user_id)):
        db.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key': lock_id(scope)})
    # READ COMMITTED aggregate statements below see commits made while waiting.
    return db.scalar(select(func.clock_timestamp()))


def lock_rows(db, user_id, design_id=None, run_id=None):
    user = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if user is None:
        raise HTTPException(404, 'Not found')
    design = db.scalar(select(Design).where(Design.id == design_id, Design.user_id == user_id).with_for_update()) if design_id else None
    run = db.scalar(select(Run).where(Run.id == run_id, Run.user_id == user_id).with_for_update()) if run_id else None
    if (design_id and design is None) or (run_id and (run is None or run.design_id != design_id)):
        raise HTTPException(404, 'Not found')
    return user, design, run


def window(now, seconds):
    start = datetime.fromtimestamp(int(now.timestamp()) // seconds * seconds, timezone.utc)
    return start, start + timedelta(seconds=seconds)


def policy_fingerprint(policy):
    return digest(policy.model_dump(mode='json'))


def approval_snapshot(policy):
    return policy.model_dump(mode='json', include={
        'version', 'provider', 'model', 'approved_by', 'approved_at', 'valid_until',
        'evidence_ref', 'evidence_sha256', 'allocation_id'})


def revalidate(policy, now):
    if os.getenv('LUMIERE_ATELIER_PERSISTENCE_ENABLED') != 'true':
        raise HTTPException(503, 'Atelier persistence is disabled.')
    if getattr(policy, 'acceptance', None):
        from app.services.atelier_local_acceptance import provider_policy
        current = provider_policy(policy.provider, now=now)
    else:
        current = load_provider_policy(policy.provider)
    check_approval(current, now)
    if policy_fingerprint(current) != policy_fingerprint(policy):
        raise HTTPException(409, 'Admission policy changed; a new reservation is required.')


def check_provider_windows(db, policy, now, *, claiming=None):
    """Independent sliding 60s/24h guards, conservative about invocation time.

    They do not assert provider rolling/fixed implementation equivalence. A full
    trailing interval also covers any fixed bucket of the same duration. All
    unresolved bounds remain held across windows and policy/account changes.
    """
    resource = 'tokens' if policy.provider == 'groq' else 'neurons'
    exclude = (Usage.id != claiming,) if claiming else ()
    outstanding = Usage.reservation_settled_at.is_(None)
    observed = cast(Usage.usage_details['response_observed_at_us'].astext, Numeric)
    units = cast(Usage.reservation_units[resource].astext, Numeric)
    actual = case((Usage.usage_basis['total_tokens'].astext == 'provider_reported',
                   func.coalesce(Usage.total_tokens, units)), else_=units) if resource == 'tokens' else units
    requested = policy.reservation_tokens if resource == 'tokens' else policy.reservation_neurons.to_integral_value(rounding=ROUND_CEILING)
    for seconds, budget in ((policy.short_window_seconds, policy.short_window_budget),
                            (policy.long_window_seconds, policy.long_window_budget)):
        start = now - timedelta(seconds=seconds)
        chargeable = or_(outstanding, and_(Usage.invocation_state != 'not_attempted', or_(
            observed.is_(None), Usage.dispatch_claimed_at.is_(None),
            observed < func.extract('epoch', Usage.dispatch_claimed_at)*1000000,
            observed >= int(start.timestamp()*1000000))))
        predicates = (Usage.provider == policy.provider, *exclude, chargeable)
        if db.scalar(select(Usage.id).where(*predicates, or_(
                ~Usage.reservation_units.has_key('calls'), ~Usage.reservation_units.has_key(resource),
                Usage.reservation_units.has_key('cost'))).limit(1)):
            raise HTTPException(503, 'Unbounded provider-window usage; reconciliation required.')
        calls, used = db.execute(select(
            func.coalesce(func.sum(case((outstanding, cast(Usage.reservation_units['calls'].astext, Numeric)), else_=1)),0),
            func.coalesce(func.sum(case((outstanding, units), else_=actual)),0)
        ).where(*predicates)).one()
        if calls + 1 > budget.calls or used + requested > getattr(budget, resource):
            raise HTTPException(429, 'Provider short/long window allocation reached.')


def charged_in_window(policy, now):
    """An invocation lies between committed claim and durable response receipt.

    Neither bound claims to be the provider's billing timestamp. Missing evidence
    (including immutable legacy settlements) is charged in every window. All
    unsettled bounds survive rollover, regardless of expiry or terminal status.
    """
    start, end = window(now, policy.window_seconds)
    observed = cast(Usage.usage_details['response_observed_at_us'].astext, Numeric)
    return or_(Usage.reservation_settled_at.is_(None), and_(
        Usage.invocation_state != 'not_attempted', or_(
            observed.is_(None), Usage.dispatch_claimed_at.is_(None),
            observed < func.extract('epoch', Usage.dispatch_claimed_at) * 1000000,
            and_(Usage.dispatch_claimed_at < end, observed >= int(start.timestamp()) * 1000000))))


def totals(db, policy, now, *scope):
    outstanding = Usage.reservation_settled_at.is_(None)
    calls = cast(Usage.reservation_units['calls'].astext, Numeric)
    tokens = cast(Usage.reservation_units['tokens'].astext, Numeric)
    query = select(
        func.coalesce(func.sum(case((outstanding, calls), else_=1)), 0),
        func.coalesce(func.sum(case((outstanding, tokens),
            (Usage.usage_basis['total_tokens'].astext == 'provider_reported', func.coalesce(Usage.total_tokens, tokens)),
            else_=tokens)), 0),
        func.count().filter(outstanding),
    ).where(Usage.provider == policy.provider, *scope, charged_in_window(policy, now))
    return db.execute(query).one()


def check_capacity(db, policy, user_id, now, *, claiming=None):
    if getattr(policy, 'operations', None):
        from app.services.atelier_operations import check_capacity as check
        return check(db, policy, user_id, now, claiming=claiming)
    check_provider_windows(db, policy, now, claiming=claiming)
    exclude = (Usage.id != claiming,) if claiming else ()
    if db.scalar(select(Usage.id).where(Usage.usage_details.contains({'bound_exceeded': True})).limit(1)):
        raise HTTPException(503, 'Usage bound exceeded; reconciliation required.')
    if db.scalar(select(Usage.id).where(
            Usage.provider == policy.provider,
            charged_in_window(policy, now),
            or_(~Usage.reservation_units.has_key('calls'), ~Usage.reservation_units.has_key('tokens'),
                Usage.reservation_units.has_key('cost'))).limit(1)):
        raise HTTPException(503, 'Quota units cannot be bounded by the configured policy.')
    for predicates, budget, concurrent in (
        ((), policy.global_budget, policy.global_concurrency),
        ((Usage.provider == policy.provider,), policy.provider_budget, policy.provider_concurrency),
        ((Usage.user_id == user_id,), policy.account_budget, policy.account_concurrency),
    ):
        calls, tokens, active = totals(db, policy, now, *predicates, *exclude)
        active = db.scalar(select(func.count()).select_from(Usage).where(*predicates, *exclude,
            Usage.reservation_settled_at.is_(None), Usage.run_id.in_(select(Run.id).where(Run.status.in_(('reserved','running','unknown'))))))
        if calls + 1 > budget.calls or tokens + policy.reservation_tokens > budget.tokens or active >= concurrent:
            raise HTTPException(429, 'Atelier quota/capacity reached.')
    if claiming:
        return  # Rate/cooldown counts admission once, never a second claim attempt.
    count, latest = db.execute(select(func.count(), func.max(Usage.reserved_at)).where(
        Usage.user_id == user_id, Usage.reserved_at >= now - timedelta(seconds=policy.rate_window_seconds))).one()
    if count >= policy.rate_max_requests or (latest and (now-latest).total_seconds() < policy.cooldown_seconds):
        raise HTTPException(429, 'Atelier rate limit reached.')


def request_hash(user_id, revision, requirements_sha256, strategy, variation):
    return digest(dict(user_id=user_id, revision=revision, requirements_sha256=requirements_sha256,
                       strategy=strategy, variation=variation, operation='content_generate', model=MODEL))


def existing(db, user_id, key, revision, strategy, variation):
    run = db.scalar(select(Run).where(Run.user_id == user_id, Run.operation == 'content_generate', Run.idempotency_key == key))
    if not run:
        return None
    design = db.get(Design, run.design_id)
    expected = request_hash(user_id, revision, design.requirements_sha256, strategy, variation)
    if run.request_sha256 != expected:
        raise HTTPException(409, 'Idempotency key already belongs to another payload.')
    return {'run_id': run.id, 'design_id': run.design_id, 'existing': True}


def reserve(factory, policy, user_id, key, revision, requirements, strategy, variation, *, confirmation=None):
    with factory.begin() as db:
        now = locks(db, policy.provider, user_id)
        found = existing(db, user_id, key, revision, strategy, variation)
        if found:
            return found
        revalidate(policy, now)
        user, _, _ = lock_rows(db, user_id)
        if not user.is_active or user.role.name != 'customer':
            raise HTTPException(403, 'Customer access required.')
        check_capacity(db, policy, user_id, now)
        acceptance = None
        if getattr(policy, 'acceptance', None):
            from app.services.atelier_local_acceptance import admit
            acceptance = admit(db, policy, user_id, now, 'content_generate', requirements=requirements, confirmation=confirmation)
        form = requirements['intent']['form']
        design = Design(id=uuid4(), user_id=user_id, intent_revision=revision,
            requirements_snapshot=requirements, requirements_sha256=digest(requirements),
            category_id=int(form['category']), material_id=int(form['material']) if form.get('material') else None,
            gemstone_id=int(form['gemstone']) if form.get('gemstone') else None,
            stone_free=requirements['intent']['stone_policy'] == 'without_stones')
        db.add(design); db.flush()
        run = Run(id=uuid4(), design_id=design.id, user_id=user_id, kind='content', operation='content_generate',
                  version=1, idempotency_key=key, request_sha256=request_hash(user_id, revision, design.requirements_sha256, strategy, variation),
                  status='reserved', processing_stage='reservation', stage_updated_at=now)
        db.add(run); db.flush()
        start, end = window(now, policy.window_seconds)
        usage = Usage(id=uuid4(), run_id=run.id, design_id=design.id, user_id=user_id,
            provider=policy.provider, model=policy.model, usage_basis={k:'unknown' for k in METRICS},
            reservation_units={'calls':1, 'tokens':policy.reservation_tokens},
            reservation_basis=policy.bound_method + ':' + policy.bound_evidence,
            quota_window_start=start, quota_window_end=end, policy_version=policy.version,
            reservation_expires_at=now+timedelta(seconds=policy.reservation_ttl_seconds), reserved_at=now,
            usage_details={'max_wire_bytes':policy.max_wire_bytes, 'approved_overhead_tokens':policy.approved_overhead_tokens,
                           **({'operations':policy.operations} if getattr(policy, 'operations', None) else {}),
                           'policy_sha256':policy_fingerprint(policy), 'approval':approval_snapshot(policy),
                           'accounting_window_seconds':policy.window_seconds,
                           **({'acceptance':acceptance} if acceptance else {})})
        db.add(usage); db.flush()
        return {'run_id': run.id, 'design_id':design.id, 'usage_id':usage.id, 'existing':False,
                'request_sha256':run.request_sha256, 'expires':usage.reservation_expires_at.timestamp()}


class ImageBudget(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    calls: int = Field(gt=0)
    neurons: Decimal = Field(gt=0, allow_inf_nan=False, max_digits=30, decimal_places=8)


class ImageLimits(Approval):
    """No production defaults for quota or unverified provider output bounds."""
    model_config = ConfigDict(extra='forbid', strict=True)
    approved: bool
    atelier_allocation_with_external_headroom: bool
    output_bound_verified: bool
    bound_evidence: str = Field(min_length=1, max_length=200)
    bound_method: str
    version: str = Field(min_length=1, max_length=64)
    provider: Literal['cloudflare']
    model: Literal[IMAGE_MODEL]
    max_output_width: int = Field(gt=0, le=4096)
    max_output_height: int = Field(gt=0, le=4096)
    max_wire_bytes: int = Field(gt=0, le=12288)
    reservation_neurons: Decimal = Field(gt=0, allow_inf_nan=False, max_digits=30, decimal_places=8)
    global_budget: ImageBudget
    provider_budget: ImageBudget
    account_budget: ImageBudget
    global_concurrency: int = Field(gt=0)
    provider_concurrency: int = Field(gt=0)
    account_concurrency: int = Field(ge=1, le=1)
    rate_window_seconds: int = Field(gt=0)
    rate_max_requests: int = Field(gt=0)
    cooldown_seconds: int = Field(ge=0)
    window_seconds: int = Field(gt=0)
    reservation_ttl_seconds: int = Field(ge=90, le=600)
    per_design_limit: int = Field(gt=0)
    per_user_limit: int = Field(gt=0)
    similarity_threshold_percent: int = Field(default=90, ge=0, le=100)
    short_window_seconds: Literal[60]
    short_window_budget: ImageBudget
    long_window_seconds: Literal[86400]
    long_window_budget: ImageBudget

class ImagePolicy(ImageLimits):
    bound_method: Literal['approved_flux_max_dimensions_v1']
    @model_validator(mode='after')
    def approved_bound(self):
        if (not self.approved or not self.atelier_allocation_with_external_headroom or not self.output_bound_verified or
                self.reservation_neurons < estimated_neurons(self.max_output_width, self.max_output_height)):
            raise ValueError('Approved provider-specific output bound/headroom required')
        return self


def load_image_policy():
    from app.services import atelier_operations as operations
    if operations.selected():
        return operations.provider_policy('cloudflare')
    if (os.getenv('LUMIERE_ATELIER_IMAGE_GENERATION_ENABLED') != 'true' or
            os.getenv('LUMIERE_ATELIER_PERSISTENT_GENERATION_ENABLED') != 'true'):
        raise HTTPException(503, 'Persistent image generation is disabled.')
    try:
        policy = ImagePolicy.model_validate_json(os.environ['LUMIERE_ATELIER_IMAGE_ADMISSION_POLICY'])
        check_approval(policy)
        return policy
    except (KeyError, ValueError):
        raise HTTPException(503, 'Approved FLUX policy/output bound is unavailable.') from None


def load_provider_policy(provider, signed=None):
    if signed is not None:
        from shared.atelier_dispatch import verify
        body = verify(signed)
        if body.get('operations'):
            from app.services.atelier_operations import provider_policy
            policy = provider_policy(provider)
            if body['operations'] != policy.operations:
                raise HTTPException(409, 'Operations policy changed.')
            return policy
        if body.get('acceptance'):
            from app.services.atelier_local_acceptance import provider_policy
            policy = provider_policy(provider)
            if body['acceptance'] != policy.acceptance or body['user_id'] != policy.acceptance['owner_id']:
                raise HTTPException(409, 'Local acceptance scope mismatch.')
            return policy
    if provider == 'cloudflare':
        return load_image_policy()
    if provider == 'groq':
        return load_policy()
    raise HTTPException(409, 'Invalid invocation provider.')


def check_image_capacity(db, policy, user_id, now, *, claiming=None):
    if getattr(policy, 'operations', None):
        from app.services.atelier_operations import check_capacity as check
        return check(db, policy, user_id, now, claiming=claiming)
    check_provider_windows(db, policy, now, claiming=claiming)
    # Share lock order, all-provider concurrency, account rate/cooldown and
    # active-run uniqueness. Resource accounting remains unit/provider aware.
    if db.scalar(select(Usage.id).where(Usage.usage_details.contains({'bound_exceeded': True})).limit(1)):
        raise HTTPException(503, 'Usage bound exceeded; reconciliation required.')
    exclude = (Usage.id != claiming,) if claiming else ()
    outstanding = Usage.reservation_settled_at.is_(None)
    for scope, budget, concurrency in (
            ((), policy.global_budget, policy.global_concurrency),
            ((Usage.provider == policy.provider,), policy.provider_budget, policy.provider_concurrency),
            ((Usage.user_id == user_id,), policy.account_budget, policy.account_concurrency)):
        active = db.scalar(select(func.count()).select_from(Usage).where(*scope, *exclude, outstanding,
            Usage.run_id.in_(select(Run.id).where(Run.status.in_(('reserved','running','unknown'))))))
        predicates = (*scope, *exclude, Usage.provider == policy.provider, charged_in_window(policy, now))
        if db.scalar(select(Usage.id).where(*predicates, or_(
                ~Usage.reservation_units.has_key('neurons'), ~Usage.reservation_units.has_key('calls'),
                Usage.reservation_units.has_key('cost'))).limit(1)):
            raise HTTPException(503, 'Unbounded image usage; reconciliation required.')
        # No automatic refund using estimates: charge the conservative bound
        # until authoritative billed usage is reconciled by a future workflow.
        calls, neurons = db.execute(select(
            func.coalesce(func.sum(cast(Usage.reservation_units['calls'].astext, Numeric)), 0),
            func.coalesce(func.sum(cast(Usage.reservation_units['neurons'].astext, Numeric)), 0)
        ).where(*predicates)).one()
        if calls + 1 > budget.calls or neurons + policy.reservation_neurons.to_integral_value(rounding=ROUND_CEILING) > budget.neurons or active >= concurrency:
            raise HTTPException(429, 'Atelier image quota/capacity reached.')
    if claiming:
        return
    count, latest = db.execute(select(func.count(), func.max(Usage.reserved_at)).where(
        Usage.user_id == user_id, Usage.reserved_at >= now-timedelta(seconds=policy.rate_window_seconds))).one()
    if count >= policy.rate_max_requests or (latest and (now-latest).total_seconds() < policy.cooldown_seconds):
        raise HTTPException(429, 'Atelier rate limit reached.')


def reserve_image(factory, policy, user_id, design_id, parent_id, key, *, regenerate=False, confirmation=None):
    from shared.atelier_image_prompt import build, VERSION as PROMPT_VERSION
    from app.services.atelier_image_storage import new_key
    if not isinstance(key, str) or not key.strip() or len(key) > 128:
        raise HTTPException(422, 'A bounded Idempotency-Key is required.')
    with factory.begin() as db:
        now = locks(db, policy.provider, user_id)
        user, design, parent = lock_rows(db, user_id, design_id, parent_id)
        if not user.is_active or user.role.name != 'customer':
            raise HTTPException(403, 'Customer access required.')
        operation = 'image_regenerate' if regenerate else 'image_generate'
        request_hash = digest({'design_id':str(design_id), 'parent_id':str(parent_id),
            'proposal_sha256':design.proposal_sha256, 'operation':operation, 'model':IMAGE_MODEL})
        found = db.scalar(select(Run).where(Run.user_id == user_id, Run.operation == operation, Run.idempotency_key == key))
        if found:
            if found.request_sha256 != request_hash:
                raise HTTPException(409, 'Idempotency key already belongs to another payload.')
            return {'run_id':found.id, 'design_id':found.design_id, 'existing':True}
        revalidate(policy, now)
        if (design.status != 'ready' or parent.kind != ('image' if regenerate else 'content') or parent.status != 'succeeded' or
                not design.validated_proposal or not design.validation_version or
                digest(design.requirements_snapshot) != design.requirements_sha256):
            raise HTTPException(409, 'Accepted immutable content is required.')
        prompt = build(design.validated_proposal, design.requirements_snapshot, design.proposal_sha256)
        if regenerate:
            if (parent.proposal_sha256 != design.proposal_sha256 or
                    hashlib.sha256(parent.validated_prompt.encode()).hexdigest() != parent.prompt_sha256):
                raise HTTPException(409, 'Frozen image source is invalid.')
            prompt = parent.validated_prompt
        check_image_capacity(db, policy, user_id, now)
        acceptance = None
        if getattr(policy, 'acceptance', None):
            from app.services.atelier_local_acceptance import admit
            acceptance = admit(db, policy, user_id, now, operation, design=design, parent=parent, confirmation=confirmation)
        # Lifetime attempt limits include failed/unknown runs; changing keys never bypasses them.
        limits = [((Run.design_id == design_id,), policy.per_design_limit)]
        if not getattr(policy, 'operations', None):
            limits.append(((Run.user_id == user_id,), policy.per_user_limit))
        for predicates, limit in limits:
            if db.scalar(select(func.count()).select_from(Run).where(Run.kind=='image', *predicates)) >= limit:
                raise HTTPException(429, 'Approved image attempt limit reached.')
        version = (db.scalar(select(func.max(Run.version)).where(Run.design_id == design_id)) or 0) + 1
        run = Run(id=uuid4(), design_id=design_id, user_id=user_id, kind='image', operation=operation,
            parent_run_id=parent_id, version=version, idempotency_key=key, request_sha256=request_hash,
            status='reserved', processing_stage='reservation', stage_updated_at=now,
            validated_prompt=prompt, prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
            proposal_sha256=design.proposal_sha256, generation_parameters={'count':1,'steps':4,'prompt_builder':PROMPT_VERSION})
        db.add(run); db.flush()
        start, end = window(now, policy.window_seconds)
        usage = Usage(id=uuid4(), run_id=run.id, design_id=design_id, user_id=user_id,
            provider=policy.provider, model=policy.model, usage_basis={k:'unknown' for k in METRICS},
            reservation_units={'calls':1,'neurons':int(policy.reservation_neurons.to_integral_value(rounding=ROUND_CEILING))},
            reservation_basis=policy.bound_method+':'+policy.bound_evidence, policy_version=policy.version,
            quota_window_start=start, quota_window_end=end, reserved_at=now,
            reservation_expires_at=now+timedelta(seconds=policy.reservation_ttl_seconds),
            usage_details={'max_wire_bytes':policy.max_wire_bytes,'max_output_width':policy.max_output_width,
                           **({'operations':policy.operations} if getattr(policy, 'operations', None) else {}),
                           'max_output_height':policy.max_output_height,'artifact_key':new_key(),
                           'reservation_rounding':'ceiling_integer_neurons',
                           'similarity_threshold_percent':policy.similarity_threshold_percent,
                           'policy_sha256':policy_fingerprint(policy), 'approval':approval_snapshot(policy),
                           'accounting_window_seconds':policy.window_seconds,
                           **({'acceptance':acceptance} if acceptance else {})})
        db.add(usage); db.flush()
        return {'run_id':run.id,'design_id':design_id,'usage_id':usage.id,'existing':False,
                'input':{'prompt':prompt,'steps':4},'artifact_key':usage.usage_details['artifact_key']}
