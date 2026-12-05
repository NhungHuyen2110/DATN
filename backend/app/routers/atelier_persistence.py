"""Versioned customer persistence and narrowly authenticated AI callbacks."""
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Header, HTTPException, Query, Response, Request
from app.core.private_routes import PrivateRoute
from pydantic import BaseModel, ConfigDict, Field
from app.core.database import SessionLocal
from app.routers.customer_content import Customer, Database
from app.routers.design_intent import SessionCookie, private
from app.routers.atelier_generation import GenerateRequest
from app.services import atelier_persistence as service, atelier_admission as admission, atelier_usage as usage
from shared.atelier_dispatch import authenticate_callback
from app.services import atelier_images as images
from app.services import atelier_browser_acceptance as browser

router = APIRouter(tags=['Persistent Atelier v1'], route_class=PrivateRoute)

import threading as _threading
_recovery_probe_lock=_threading.Lock()
_recovery_probe_previous=None
_recovery_probe_revision=0


@router.get('/internal/atelier/v1/runtime-acceptance-status', include_in_schema=False)
def runtime_acceptance_status(request: Request,response: Response,authorization: Annotated[str | None,Header()]=None):
    """Observe actual worker state replacements; never invoke recovery here."""
    import os
    from app.services import atelier_recovery as recovery
    from shared.atelier_local_campaign import loaded_source_parity
    global _recovery_probe_previous,_recovery_probe_revision
    private(response);authenticate(authorization)
    state=getattr(request.app.state,'atelier_recovery',None)
    with _recovery_probe_lock:
        if state is not _recovery_probe_previous:
            _recovery_probe_previous=state;_recovery_probe_revision+=1
        revision=_recovery_probe_revision
    modules=['app.services.'+s for s in ('atelier_admission','atelier_local_acceptance','atelier_browser_acceptance','atelier_persistence','atelier_images','atelier_usage','atelier_generation')]
    modules+=['app.services.atelier_demo_acceptance','app.routers.atelier_persistence','shared.atelier_dispatch','shared.atelier_local_campaign','shared.atelier_image_prompt']
    modules+=['app.services.atelier_operations','app.services.atelier_orders','shared.atelier_operations']
    return {'pid':os.getpid(),'recovery_enabled':recovery.enabled(),'recovery_settings':vars(recovery.Settings.load()),
        'recovery_state':dict(state) if isinstance(state,dict) else None,'observed_state_revision':revision,
        'flags':{p:os.getenv('LUMIERE_ATELIER_'+p+'_ENABLED','false') for p in
            ('PERSISTENCE','RECOVERY','PERSISTENT_GENERATION','IMAGE_GENERATION','PERSISTENT_DISPATCH','CUSTOM_ORDER','LOCAL_ACCEPTANCE')},
        'loaded_sources':loaded_source_parity(modules)}

from app.services.atelier_feedback import Feedback, submit as submit_feedback
from app.services import atelier_demo_acceptance as demo
from app.services import atelier_operations as operations


@router.post('/atelier/v1/runs/{run_id}/feedback')
def feedback(run_id: UUID, body: Feedback, user: Customer, response: Response):
    private(response)
    return submit_feedback(SessionLocal, user, run_id, body)


@router.get('/atelier/v1/capabilities')
def capabilities(user: Customer, response: Response, db: Database, lumiere_session: SessionCookie):
    import os
    private(response); service.customer(user)
    persistent = os.getenv('LUMIERE_ATELIER_PERSISTENCE_ENABLED') == 'true'
    if operations.selected():
        try:
            return {'persistence_enabled':persistent,
                    **(operations.capabilities(db,user) if persistent else
                       {'content_enabled':False,'image_enabled':False,'mode':'account_daily','quota':{}})}
        finally:
            db.rollback()
    content = False
    image = False
    if persistent:
        try:
            admission.load_policy(); content = True
        except HTTPException:
            pass
        try:
            admission.load_image_policy()
            images.storage.configured()
            image = True
        except (HTTPException, images.ImageError, OSError):
            pass
    result={'persistence_enabled':persistent,'content_enabled':content,'image_enabled':image,
            'live_image_generation_validated':False}
    if persistent:
        try:
            if demo.selected(user,lumiere_session):
                result.update(demo.capabilities(db,user,lumiere_session))
            elif browser.selected(user,lumiere_session):
                result['local_acceptance']={'active':True,'action':None}
                c,action,_=browser.available(db,user,lumiere_session)
                result.update(content_enabled=action['operation']=='content_generate',image_enabled=action['operation']!='content_generate',local_acceptance={'active':True,'action':action})
        except (HTTPException,ValueError,KeyError,OSError):
            pass  # Fail closed; never expose private policy/credential metadata.
        finally:db.rollback()
    return result


@router.post('/atelier/v1/local-acceptance/prepare-brief')
def prepare_brief(body: GenerateRequest,user: Customer,db: Database,lumiere_session: SessionCookie,response: Response):
    private(response)
    return browser.prepare(db,user,lumiere_session,body)


class BrowserConfirmation(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    accepted_previous_run_id: str | None = Field(default=None,max_length=36)


@router.post('/atelier/v1/local-acceptance/confirm')
def confirm_action(body: BrowserConfirmation,user: Customer,db: Database,lumiere_session: SessionCookie,response: Response):
    private(response)
    return browser.confirm(db,user,lumiere_session,body.accepted_previous_run_id)


@router.post('/atelier/v1/local-acceptance/close')
def close_browser_campaign(user: Customer,db: Database,lumiere_session: SessionCookie,response: Response):
    private(response)
    c=demo.authorize(user,lumiere_session) if demo.selected(user,lumiere_session) else browser.authorize(user,lumiere_session)
    # Serialize closure against reservation/claim. In-flight outcomes are not replayed.
    now=admission.locks(db,'groq',user.id)
    c=demo.authorize(user,lumiere_session,now) if c.demo_allocation else browser.authorize(user,lumiere_session,now)
    return browser.close(c,'OPERATOR_CLOSED_NO_REPLAY')


@router.post('/atelier/v1/designs', status_code=202)
def create(body: GenerateRequest, user: Customer, db: Database, lumiere_session: SessionCookie,
           response: Response, idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
           x_atelier_confirmation: Annotated[str | None, Header(max_length=8192)]=None):
    private(response)
    local=not operations.selected() and (demo.selected(user,lumiere_session) or browser.selected(user,lumiere_session))
    try:return service.create(db, user, lumiere_session, body, idempotency_key,acceptance=local,confirmation=x_atelier_confirmation)
    finally:
        db.rollback()
        if local:browser.stop_failed(SessionLocal);demo.stop_unsafe(SessionLocal)


@router.get('/atelier/v1/designs')
def history(user: Customer, db: Database, response: Response,
            page: Annotated[int, Query(ge=1, le=10000)]=1, page_size: Annotated[int, Query(ge=1, le=50)]=20):
    private(response); service.enabled(); service.customer(user)
    return service.history(db, user.id, page, page_size)


@router.get('/atelier/v1/designs/{design_id}')
def detail(design_id: UUID, user: Customer, db: Database, response: Response):
    private(response); service.enabled(); service.customer(user)
    return service.detail(db, user.id, design_id)


@router.get('/atelier/v1/runs/{run_id}')
def run(run_id: UUID, user: Customer, db: Database, response: Response):
    private(response); service.enabled(); service.customer(user)
    return service.run_state(db, user.id, run_id)


@router.get('/atelier/v1/requests/{key}')
def request_state(key: str, user: Customer, db: Database, response: Response,
                  operation: str = Query(pattern='^(content_generate|image_generate|image_regenerate)$')):
    from sqlalchemy import select
    from app.models import AtelierGenerationRun as Run
    private(response); service.enabled(); service.customer(user)
    if not 1 <= len(key) <= 128:
        raise HTTPException(422, 'Invalid request key.')
    found = db.scalar(select(Run.id).where(Run.user_id==user.id, Run.operation==operation, Run.idempotency_key==key))
    if found is None:
        raise HTTPException(404, 'Not found')
    return service.run_state(db,user.id,found)


class ImageRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    parent_content_run_id: UUID


@router.post('/atelier/v1/designs/{design_id}/images', status_code=202)
def create_image(design_id: UUID, body: ImageRequest, user: Customer, response: Response,lumiere_session: SessionCookie,
                 idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
                 x_atelier_confirmation: Annotated[str | None, Header(max_length=8192)]=None):
    private(response)
    local=not operations.selected() and (demo.selected(user,lumiere_session) or browser.selected(user,lumiere_session))
    try:return images.create(user, design_id, body.parent_content_run_id, idempotency_key,acceptance=local,confirmation=x_atelier_confirmation)
    finally:
        if local:browser.stop_failed(SessionLocal);demo.stop_unsafe(SessionLocal)


@router.post('/atelier/v1/runs/{run_id}/regenerate', status_code=202)
def regenerate(run_id: UUID, user: Customer, response: Response,lumiere_session: SessionCookie,
               idempotency_key: Annotated[str, Header(min_length=1, max_length=128)],
               x_atelier_confirmation: Annotated[str | None, Header(max_length=8192)]=None):
    private(response)
    local=not operations.selected() and (demo.selected(user,lumiere_session) or browser.selected(user,lumiere_session))
    try:return images.regenerate(user, run_id, idempotency_key,acceptance=local,confirmation=x_atelier_confirmation)
    finally:
        if local:browser.stop_failed(SessionLocal);demo.stop_unsafe(SessionLocal)


class Selection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    run_id: UUID


@router.post('/atelier/v1/designs/{design_id}/selected-image')
def select_image(design_id: UUID, body: Selection, user: Customer, response: Response):
    private(response)
    return images.select_image(SessionLocal, user, design_id, body.run_id)


@router.get('/atelier/v1/runs/{run_id}/image')
def image(run_id: UUID, user: Customer, db: Database):
    raw, mime = images.deliver(db, user, run_id)
    response = Response(content=raw, media_type=mime, headers={'X-Content-Type-Options':'nosniff'})
    private(response)
    return response


class Claim(BaseModel):
    model_config = ConfigDict(extra='forbid')
    invocation: dict
    signature: str = Field(pattern='^[0-9a-f]{64}$')
    wire_bytes: int = Field(gt=0, le=65536, strict=True)


class Observation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    invocation: dict
    signature: str = Field(pattern='^[0-9a-f]{64}$')
    claim_token: UUID
    metrics: dict[str, int | None]
    provider_request_id: str | None = Field(default=None, pattern=r'^[A-Za-z0-9_.:-]{1,256}$')
    latency_ms: int | None = Field(default=None, ge=0, strict=True)


def authenticate(authorization):
    try:
        valid = authenticate_callback(authorization)
    except ValueError:
        valid = False
    if not valid:
        raise HTTPException(404, 'Not found')


@router.post('/internal/atelier/v1/claim', include_in_schema=False)
def claim(body: Claim, response: Response, authorization: Annotated[str | None, Header()]=None):
    private(response); authenticate(authorization)
    try:
        return usage.claim(SessionLocal, {'invocation':body.invocation, 'signature':body.signature}, body.wire_bytes,
                           admission.load_provider_policy(body.invocation.get('provider'),
                               {'invocation':body.invocation, 'signature':body.signature}))
    except (ValueError,KeyError,TypeError):
        raise HTTPException(409, 'Invalid invocation.') from None


@router.post('/internal/atelier/v1/observe', include_in_schema=False)
def observe(body: Observation, response: Response, authorization: Annotated[str | None, Header()]=None):
    private(response); authenticate(authorization)
    try:
        return usage.observe(SessionLocal, {'invocation':body.invocation, 'signature':body.signature}, body.claim_token,
                             body.metrics, body.provider_request_id, body.latency_ms)
    except (ValueError,KeyError,TypeError):
        raise HTTPException(409, 'Invalid observation.') from None
