"""Owner-scoped persistent workflow; reuses V5 validation without changing transient API."""
from datetime import datetime, timezone
from decimal import Decimal
import os
import time
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from app.core.database import SessionLocal
from app.models import AtelierDesign as Design, AtelierGenerationRun as Run, AtelierAIUsage as Usage, User
from app.services import atelier_admission as admission, atelier_usage as ledger, atelier_generation as generation
from app.routers.atelier_rag import RetrievalRequest
from shared.atelier_dispatch import VERSION, digest
from shared.atelier_generation_contract import validate_draft


def enabled():
    if os.getenv('LUMIERE_ATELIER_PERSISTENCE_ENABLED') != 'true':
        raise HTTPException(503, 'Atelier persistence is disabled.')


def customer(user):
    if not user.is_active or user.role.name != 'customer':
        raise HTTPException(403, 'Customer access required.')


def run_state(db, user_id, run_id):
    run = db.scalar(select(Run).where(Run.id == run_id, Run.user_id == user_id))
    if run is None:
        raise HTTPException(404, 'Not found')
    result = {'schema_version': VERSION, 'persistence':'postgresql', 'run':{
        'id':str(run.id), 'design_id':str(run.design_id), 'kind':run.kind, 'status':run.status,
        'stage':run.processing_stage, 'created_at':run.created_at, 'finished_at':run.finished_at,
        'safe_error_code':run.safe_error_code}}
    if run.kind == 'image':
        result['run'].update(parent_run_id=str(run.parent_run_id), version=run.version,
            image={'available':run.status=='succeeded',
                   'delivery':f'/atelier/v1/runs/{run.id}/image' if run.status=='succeeded' else None,
                   'mime':run.image_mime,'width':run.width,'height':run.height})
        result['run']['similarity'] = run.similarity_result
        result['run']['feedback'] = {'rating':run.rating, 'comment':run.feedback_comment,
                                     'feedback_at':run.feedback_at}
    return result


def detail(db, user_id, design_id):
    from app.services.atelier_review import fields
    design = db.scalar(select(Design).where(Design.id == design_id, Design.user_id == user_id))
    if design is None:
        raise HTTPException(404, 'Not found')
    runs = db.scalars(select(Run).where(Run.design_id==design_id, Run.user_id==user_id)
                      .order_by(Run.version)).all()
    return {'schema_version': VERSION, 'persistence':'postgresql',
            'runs':[run_state(db,user_id,r.id)['run'] for r in runs], 'design':{
        'id':str(design.id), 'status':design.status, 'intent_revision':design.intent_revision,
        'requirements':design.requirements_snapshot, 'proposal':design.validated_proposal,
        'proposal_sha256':design.proposal_sha256,
        'selected_generation_id':str(design.selected_generation_id) if design.selected_generation_id else None,
        'estimated_price_vnd':str(design.estimated_price_vnd) if design.estimated_price_vnd is not None else None,
        'confirmed_price_vnd':str(design.confirmed_price_vnd) if design.confirmed_price_vnd is not None else None,
        'created_at':design.created_at, **fields(design,db)}}


def history(db, user_id, page=1, page_size=20):
    if not 1 <= page <= 10000 or not 1 <= page_size <= 50:
        raise HTTPException(422, 'Invalid pagination.')
    rows = db.scalars(select(Design).where(Design.user_id == user_id)
        .order_by(Design.created_at.desc(), Design.id).offset((page-1)*page_size).limit(page_size+1)).all()
    return {'schema_version':VERSION, 'persistence':'postgresql', 'page':page, 'page_size':page_size,
            'has_more':len(rows)>page_size, 'designs':[{'id':str(d.id), 'status':d.status, 'created_at':d.created_at} for d in rows[:page_size]]}


def stage(factory, reservation, value):
    with factory.begin() as db:
        now, user, design, run, usage = ledger.locked(db, reservation['usage_id'])
        if run.status not in ('reserved','running'):
            raise HTTPException(409, 'Run is no longer active.')
        run.processing_stage, run.stage_updated_at = value, now


def stored_proposal(proposal):
    # Validation already ran via the existing DesignProposal + semantic validators.
    # The persistent envelope has its own contract and never stores a session binding.
    value = dict(proposal)
    value.pop('session_binding', None)
    value['persistence'] = 'postgresql'
    value['policy'] = dict(value['policy'], official_design_persisted=True)
    return value


def create(db, user, cookie, request, key, *, factory=None, acceptance=False, confirmation=None):
    factory = factory or SessionLocal
    enabled(); customer(user)
    ident = user.id
    if not key or len(key) > 128 or not key.strip():
        raise HTTPException(422, 'A bounded Idempotency-Key is required.')
    # The repeat path precedes retrieval and policy changes; it never redispatches.
    found = admission.existing(db, ident, key, request.expected_revision, request.strategy, request.variation)
    if found:
        return run_state(db, ident, found['run_id'])
    if acceptance:
        from app.services.atelier_local_acceptance import provider_policy
        policy = provider_policy('groq', owner_id=ident, cookie=cookie)
    else:
        policy = admission.load_policy()
    initial = generation.current_snapshot(db, user, cookie, request)
    requirements = {'intent':initial['current_design_intent']['brief'], 'intent_revision':request.expected_revision,
                    'strategy':request.strategy, 'variation':request.variation}
    db.rollback()
    reservation = admission.reserve(factory, policy, ident, key, request.expected_revision, requirements, request.strategy, request.variation, confirmation=confirmation)
    if reservation['existing']:
        return run_state(db, ident, reservation['run_id'])
    start = time.monotonic()
    finalizing = False
    try:
        stage(factory, reservation, 'retrieval')
        grounded = generation.rag.retrieve(db, user, cookie, RetrievalRequest(expected_revision=request.expected_revision,
            session_binding=request.session_binding, mode='design_inspiration', strategy=request.strategy, limit=3))
        generation.verify_fresh(db, user, cookie, request, initial, grounded, start)
        names, taxonomy_hash = generation.taxonomy(db)
        inputs, aliases = generation.make_model_input(grounded, initial, request.variation, {k:sorted(v) for k,v in names.items()})
        generation.check_ttl(grounded, start)
        db.rollback()  # No auth/retrieval transaction crosses provider I/O either.
        signed = ledger.bind_input(factory, reservation, inputs.model_dump(mode='json'))
        generated = generation.ai_request('persistent-generate', {'input':inputs.model_dump(mode='json'), **signed})
        if generated['generation']['llm_generated'] is not True:
            raise ValueError('Not generated')
        validate_draft(generated['draft'], inputs)
        stage(factory, reservation, 'validation')
        latest = generation.verify_fresh(db, user, cookie, request, initial, grounded, start)
        fresh_names, fresh_hash = generation.taxonomy(db)
        if taxonomy_hash != fresh_hash:
            raise HTTPException(409, 'Taxonomy changed.')
        proposal = generation.assemble_proposal(inputs, aliases, grounded, latest, fresh_names, request, generated, cookie)
        db.rollback()
        finalizing = True
        ledger.finish(factory, reservation['usage_id'], stored_proposal(proposal))
    except Exception as error:
        db.rollback()
        if finalizing:
            # Never replace a failed result commit with an automatic settlement.
            # The separately committed observation/bound remains for recovery.
            raise HTTPException(503, 'Finalization failed; durable reservation retained.') from None
        try:
            ledger.finish(factory, reservation['usage_id'], safe_error_code='validation_failed' if isinstance(error, (ValueError,KeyError,TypeError)) else 'internal_error')
        except Exception:
            # The committed reservation/observation survives a failed finalize.
            # Recovery never invokes the provider again.
            raise HTTPException(503, 'Finalization failed; durable reservation retained.') from None
        if isinstance(error, HTTPException):
            raise
        raise HTTPException(503, 'Generation result rejected; usage retained.') from None
    return run_state(db, ident, reservation['run_id'])


def approve_official_price(db, actor, design_id, amount, pricing_snapshot, note=None, *, reviewed_at=None):
    """Atomic write-once official quote; caller owns transaction and review scope."""
    reviewer = db.get(User, actor.id)
    if not reviewer or not reviewer.is_active or reviewer.role.name != 'admin':
        raise HTTPException(403, 'Admin review required.')
    design = db.scalar(select(Design).where(Design.id == design_id).with_for_update())
    if design is None:
        raise HTTPException(404, 'Not found')
    if design.status != 'submitted' or design.confirmed_price_vnd is not None:
        raise HTTPException(409, 'Official price can only be confirmed once at approval.')
    from app.services.atelier_pricing import official_amount
    try:
        official_amount(amount)
    except ValueError:
        raise HTTPException(422, 'A positive whole VND amount within supported limits is required.') from None
    if not isinstance(amount, Decimal) or not isinstance(pricing_snapshot, dict) or not pricing_snapshot:
        raise HTTPException(422, 'A real official price and pricing basis are required.')
    design.confirmed_price_vnd, design.confirmed_pricing_snapshot = amount, pricing_snapshot
    design.status, design.reviewed_by, design.reviewed_role = 'approved', reviewer.id, 'admin'
    design.reviewed_at, design.review_note = reviewed_at or datetime.now(timezone.utc), note
    db.flush()
