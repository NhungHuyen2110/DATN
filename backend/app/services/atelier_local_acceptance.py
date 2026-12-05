"""Local campaign admission on the existing Business ledger/locks.

No auto-arm, reset, provider I/O or public route. All usage rows remain immutable
history. Reserved/failed/unknown attempts consume the campaign ceiling forever.
"""
from decimal import Decimal
from datetime import timedelta
import os
from typing import Literal
from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import select, Integer, cast, text, func
from app.models import AtelierAIUsage as Usage, AtelierGenerationRun as Run, AtelierDesign as Design, UserSession
from app.services.atelier_admission import ContentLimits, ImageLimits
from app.services.atelier_policy import check_approval
from app.schemas.design_brief import normalize
from shared.atelier_dispatch import MODEL, IMAGE_MODEL
from shared.atelier_local_campaign import configured, session_hash, CASES, STEPS


class LocalContentPolicy(ContentLimits):
    acceptance: dict = Field(min_length=3, max_length=3)


class LocalImagePolicy(ImageLimits):
    bound_method: Literal['local_flux_estimate_stop_threshold_v1']
    acceptance: dict = Field(min_length=3, max_length=3)


def provider_policy(provider, *, owner_id=None, cookie=None, now=None):
    try:
        c = configured(now)
        if any(os.getenv('LUMIERE_ATELIER_'+key+'_ENABLED','false')!='false'
               for key in ('PERSISTENT_GENERATION','IMAGE_GENERATION','PERSISTENT_DISPATCH','CUSTOM_ORDER')):
            raise ValueError('Local acceptance requires production generation/commerce disabled')
        if owner_id is not None and owner_id != c.owner_id:
            raise ValueError('Wrong campaign owner')
        if cookie is not None and session_hash(cookie) != c.session_token_sha256:
            raise ValueError('Wrong campaign session')
        values = dict(approved=True, version=c.campaign_id, approved_by=c.approved_by,
            approved_at=c.approved_at,valid_until=c.valid_until,evidence_ref=c.evidence_ref,
            evidence_sha256=c.evidence_sha256,allocation_id=getattr(c,provider+'_allocation_id'),
            provider=provider,model=MODEL if provider=='groq' else IMAGE_MODEL,
            atelier_allocation_with_external_headroom=False,
            bound_evidence='EXPLICIT_EXPERIMENT_RISK_NOT_PROVIDER_BOUND',
            acceptance=c.scope(),global_concurrency=1,provider_concurrency=1,account_concurrency=1,
            rate_window_seconds=60,rate_max_requests=1,cooldown_seconds=30,window_seconds=86400,
            reservation_ttl_seconds=180,short_window_seconds=60,long_window_seconds=86400)
        if provider == 'groq':
            budget = dict(calls=c.continuation.cumulative_groq_calls if c.continuation else 4,tokens=24000)
            if c.browser_allocation:
                budget=dict(calls=c.browser_allocation.cumulative_groq_calls,tokens=c.browser_allocation.cumulative_groq_tokens)
            if c.demo_allocation:
                budget=dict(calls=c.demo_allocation.cumulative_groq_calls,tokens=c.demo_allocation.cumulative_groq_tokens)
            p = LocalContentPolicy(**values,bound_method='local_estimate_stop_threshold_v1',
                max_wire_bytes=16000,approved_overhead_tokens=1,reservation_tokens=6000,
                global_budget=budget,provider_budget=budget,account_budget=budget,
                short_window_budget=dict(calls=1,tokens=6000),long_window_budget=budget)
        elif provider == 'cloudflare':
            budget = dict(calls=5,neurons=Decimal('300'))
            if c.browser_allocation:
                budget=dict(calls=c.browser_allocation.cumulative_flux_calls,neurons=Decimal(c.browser_allocation.cumulative_flux_neurons))
            if c.demo_allocation:
                budget=dict(calls=c.demo_allocation.cumulative_flux_calls,neurons=Decimal(c.demo_allocation.cumulative_flux_neurons))
            p = LocalImagePolicy(**values,bound_method='local_flux_estimate_stop_threshold_v1',
                output_bound_verified=False,max_output_width=1024,max_output_height=1024,
                max_wire_bytes=12288,reservation_neurons=Decimal('60'),
                global_budget=budget,provider_budget=budget,account_budget=budget,
                short_window_budget=budget,long_window_budget=budget,
                per_design_limit=3,per_user_limit=12)
        else:
            raise ValueError('Unsupported provider')
        check_approval(p,now)
        return p
    except (ValueError,KeyError,TypeError,AttributeError):
        raise HTTPException(503,'Approved local experiment scope is unavailable.') from None


def normalized_case(index):
    return {k:v for k,v in normalize(CASES[index]).items() if k != 'ignored_fields'}


def regeneration_anchor(db,c):
    """Recheck the approved old image, owner, frozen content and human receipt.

    Old campaign closure is required, never reopened. This reads only immutable
    source rows and private audit files; the new reservation belongs to c.
    """
    from pathlib import Path
    from shared.atelier_local_campaign import _private_configuration_bytes,PREFIX
    from shared.atelier_dispatch import digest
    import hashlib,json
    if c.continuation is None:raise ValueError('Explicit continuation anchor required')
    a=c.continuation.anchor
    design=db.get(Design,a.design_id);content=db.get(Run,a.content_run_id);image=db.get(Run,a.image_run_id)
    if any(row is None or row.user_id!=c.owner_id for row in (design,content,image)):
        raise HTTPException(403,'Approved regeneration owner/source is unavailable.')
    if (design.requirements_snapshot['intent']!=normalized_case(0) or design.proposal_sha256!=a.proposal_sha256 or
            digest(design.validated_proposal)!=a.proposal_sha256 or
            content.kind!='content' or image.kind!='image' or
            any(r.status!='succeeded' or r.design_id!=design.id for r in (content,image)) or
            content.proposal_sha256 is not None or image.proposal_sha256!=a.proposal_sha256 or
            image.parent_run_id!=content.id or image.image_sha256!=a.image_sha256 or
            hashlib.sha256(image.validated_prompt.encode()).hexdigest()!=a.prompt_sha256):
        raise HTTPException(409,'Approved frozen regeneration source changed.')
    scope={'campaign_id':a.source_campaign_id,'policy_sha256':a.source_policy_sha256,'owner_id':c.owner_id}
    for run,step in ((content,0),(image,1)):
        u=db.scalar(select(Usage).where(Usage.run_id==run.id))
        if (u is None or u.usage_details.get('acceptance')!={'scope':scope,'step':step} or
                u.invocation_state!='response_received' or u.usage_details.get('bound_exceeded') or
                (step==0 and (u.total_tokens is None or u.usage_basis.get('total_tokens')!='provider_reported' or u.reservation_settled_at is None))):
            raise HTTPException(409,'Approved source usage/provenance changed.')
    root=Path(os.environ[PREFIX+'ROOT'])/a.source_campaign_id
    review_raw=_private_configuration_bytes(str(root/('human-'+str(image.id)+'.json')),4096)
    closed_raw=_private_configuration_bytes(str(root/'CLOSED'),4096)
    review=json.loads(review_raw)
    if (hashlib.sha256(review_raw).hexdigest()!=a.human_review_sha256 or
            hashlib.sha256(closed_raw).hexdigest()!=a.closed_sha256 or
            review.get('accepted') is not True or review.get('image_sha256')!=a.image_sha256 or
            not isinstance(review.get('reviewed_by'),str) or not review['reviewed_by'].strip()):
        raise HTTPException(409,'Approved source closure/human acceptance changed.')
    json.loads(closed_raw)  # A valid permanent closure receipt, never removed.
    return design,content,image


def admit(db, policy, user_id, now, operation, *, requirements=None, design=None, parent=None, claiming=None, confirmation=None):
    """Invoked inside global/provider/account advisory transaction locks."""
    c = configured(now)
    scope = c.scope()
    from pathlib import Path
    root=os.getenv('LUMIERE_ATELIER_LOCAL_ACCEPTANCE_ROOT')
    if root and (Path(root)/c.campaign_id/'CLOSED').exists():
        raise HTTPException(409,'Campaign is permanently closed.')
    if policy.acceptance != scope or user_id != c.owner_id:
        raise HTTPException(409,'Campaign approval/owner changed.')
    identity=db.execute(text('SELECT current_database(),current_user')).one()
    if tuple(identity) != (c.expected_database,c.expected_database_role):
        raise HTTPException(503,'Campaign database scope mismatch.')
    if db.scalar(select(UserSession.id).where(UserSession.user_id==user_id,
            UserSession.token_hash==c.session_token_sha256,UserSession.expires_at>now)) is None:
        raise HTTPException(403,'Approved Customer session is unavailable.')
    rows = db.execute(select(Usage,Run).join(Run,Run.id==Usage.run_id).where(
        Usage.usage_details['acceptance']['scope']['campaign_id'].astext==c.campaign_id)
        .order_by(cast(Usage.usage_details['acceptance']['step'].astext,Integer))).all()
    # No operator policy edit/redeploy can rearm or replenish a prior campaign.
    if any(u.usage_details['acceptance']['scope'] != scope for u,r in rows):
        raise HTTPException(409,'Campaign identity already belongs to another approval.')
    if c.demo_allocation:
        from app.services.atelier_demo_acceptance import admit as demo_admit
        return demo_admit(db,c,rows,user_id,now,operation,requirements=requirements,design=design,parent=parent,claiming=claiming)
    previous = [(u,r) for u,r in rows if claiming is None or u.id != claiming.id]
    if any(r.status != 'succeeded' or u.invocation_state != 'response_received' or
           u.usage_details.get('bound_exceeded') or
           (u.provider=='groq' and (u.total_tokens is None or u.usage_basis.get('total_tokens')!='provider_reported' or u.reservation_settled_at is None))
           for u,r in previous):
        raise HTTPException(409,'Campaign stopped: pending, failed, unknown or unaccounted attempt.')
    index = len(previous)
    steps=c.steps()
    if index >= len(steps) or any(u.usage_details['acceptance']['step']!=i for i,(u,r) in enumerate(previous)):
        raise HTTPException(409,'Campaign is closed or its durable sequence is invalid.')
    expected_op, case_index = steps[index]
    if operation != expected_op:
        raise HTTPException(409,'Campaign operation is out of order.')
    browser=c.protocol_version=='local-browser-acceptance-v3'
    if browser:
        from app.services.atelier_browser_acceptance import validate_admission
        binding=validate_admission(db,c,previous,index,now,operation,requirements,design,parent,claiming,confirmation)
    if c.continuation:
        anchored,_,anchor_image=regeneration_anchor(db,c)
        if operation=='image_regenerate':
            target=claiming and db.get(Run,claiming.run_id)
            if claiming is not None:
                if target.design_id!=anchored.id or target.parent_run_id!=anchor_image.id:
                    raise HTTPException(409,'Continuation dispatch source differs from approved anchor.')
            elif design.id!=anchored.id or parent.id!=anchor_image.id:
                raise HTTPException(409,'Continuation regeneration source differs from approved anchor.')
    if claiming is not None:
        if claiming.usage_details.get('acceptance') != {'scope':scope,'step':index,**({'browser':binding} if browser else {})}:
            raise HTTPException(409,'Campaign claim does not match its reservation.')
        # Admission time alone cannot rate-bound a delayed dispatch. Count the
        # committed claims across both providers again, excluding this row.
        latest=db.scalar(select(func.max(Usage.dispatch_claimed_at)).where(
            Usage.user_id==user_id,Usage.id!=claiming.id))
        if latest is not None and now-latest < timedelta(seconds=60):
            raise HTTPException(429,'Local campaign dispatch rate/cooldown reached.')
    else:
        if operation=='content_generate':
            if not browser and requirements['intent'] != normalized_case(case_index):
                raise HTTPException(409,'Campaign brief differs from the approved case.')
        elif not (operation=='image_regenerate' and c.continuation):
            source = previous[0 if operation=='image_regenerate' else index-1][1]
            if design.id != source.design_id or parent.id != (previous[1][1].id if operation=='image_regenerate' else source.id):
                raise HTTPException(409,'Campaign image source differs from its approved content.')
    for provider, ceiling in (('groq',c.max_groq_posts),('cloudflare',c.max_flux_posts)):
        count = sum(u.provider==provider for u,r in rows)
        if count + (claiming is None and provider==policy.provider) > ceiling:
            raise HTTPException(429,'Campaign provider allowance exhausted.')
    return {'scope':scope,'step':index,**({'browser':binding} if browser else {})}
