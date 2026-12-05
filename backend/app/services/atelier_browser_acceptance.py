"""Server-owned browser authorization; no provider transport or secret export.

The signed confirmation is consumed by the existing locked reservation/claim
sequence, not treated as client permission. All database writes remain in the
existing admission/usage services. Permanent stop receipts use the private root.
"""
import hmac
import json
import os
from pathlib import Path
from uuid import UUID
from fastapi import HTTPException
from sqlalchemy import select, Integer, cast, func
from app.models import AtelierAIUsage as Usage, AtelierGenerationRun as Run, AtelierDesign as Design, UserSession
from app.models.design_intent import DesignIntent
from app.schemas.design_brief import normalize
from app.services import atelier_admission as admission, design_intent
from shared.atelier_dispatch import digest, sign, secret
from shared.atelier_local_campaign import configured, session_hash, PREFIX, BrowserBrief
from shared.atelier_image import ImageError

PROTOCOL='local-browser-acceptance-v3'


def authorize(user,cookie,now=None):
    try:
        c=configured(now)
        from app.services import atelier_recovery as recovery
        if not recovery.enabled() or recovery.Settings.load()!=recovery.Settings(30,25,5):
            raise ValueError('Approved persistence/recovery prerequisites required')
        secret()  # Business dispatch HMAC only; never provider credentials.
        if c.protocol_version!=PROTOCOL or user.id!=c.owner_id or not user.is_active or user.role.name!='customer' or not hmac.compare_digest(session_hash(cookie),c.session_token_sha256):
            raise ValueError('Unavailable browser scope')
        from app.services.atelier_local_acceptance import provider_policy
        provider_policy('groq',owner_id=user.id,cookie=cookie,now=now)
        provider_policy('cloudflare',owner_id=user.id,cookie=cookie,now=now)
        directory(c)  # Initialization/closure checks, no mkdir/arm here.
        return c
    except (ValueError,KeyError,OSError,TypeError,ImageError):
        raise HTTPException(503,'Phiên trải nghiệm AI chưa được phê duyệt hoặc đã đóng.') from None


def selected(user,cookie):
    """Only server configuration selects local mode; clients cannot opt in."""
    try:
        c=configured()
    except (ValueError,KeyError,OSError):
        return False
    if c.protocol_version!=PROTOCOL:
        return False
    authorize(user,cookie)
    return True


def directory(c,*,closed_ok=False):
    from app.services.atelier_image_storage import PrivateImages
    from shared.atelier_local_campaign import _private_configuration_bytes
    root=PrivateImages(os.environ[PREFIX+'ROOT'],persistent=True).root
    path=PrivateImages(root/c.campaign_id,persistent=True).root
    scope=json.loads(_private_configuration_bytes(str(path/'scope.json'),4096))
    if scope!=c.scope() or (not closed_ok and (path/'CLOSED').exists()):
        raise ValueError('Campaign is uninitialized, changed or closed')
    return path


def rows(db,c):
    return db.execute(select(Usage,Run).join(Run,Run.id==Usage.run_id).where(
        Usage.usage_details['acceptance']['scope']['campaign_id'].astext==c.campaign_id)
        .order_by(cast(Usage.usage_details['acceptance']['step'].astext,Integer))).all()


def prepare(db,user,cookie,request):
    # Available before activation, does not create a campaign or call AI.
    if user.id!=13 or not user.is_active or user.role.name!='customer':
        raise HTTPException(403,'Chỉ Customer13 chuẩn bị brief UAT.')
    design_intent.check_binding(cookie,request.session_binding)
    current=design_intent.read(db,user.id,cookie)
    if current['revision']!=request.expected_revision or not current['brief']:
        raise HTTPException(409,'Brief đã thay đổi; hãy lưu và xác nhận lại.')
    intent={k:v for k,v in normalize(current['brief']['form']).items() if k!='ignored_fields'}
    if intent!=current['brief'] or current['reference_unavailable']:
        raise HTTPException(409,'Brief cần chuẩn hóa và xác nhận lại.')
    design_intent.mappings(db,intent)
    value=BrowserBrief(intent=intent,intent_sha256=digest(intent),prepared_revision=current['revision'],
        reference_product_id=current['reference']['id'] if current['reference'] else None)
    return {'owner_id':user.id,'brief':value.model_dump(mode='json'),'provider_calls':0,
        'instruction':'Giữ đủ bốn brief theo thứ tự nhẫn, dây chuyền, bông tai, lắc tay để duyệt trước activation. Không phải phê duyệt gọi AI.'}


def _sequence(db,c,previous,index):
    if index>=len(c.steps()) or any(u.usage_details.get('acceptance',{}).get('scope')!=c.scope() or
            u.usage_details['acceptance']['step']!=i or r.status!='succeeded' or
            u.invocation_state!='response_received' or u.usage_details.get('bound_exceeded') or
            (u.provider=='groq' and (u.total_tokens is None or u.reservation_settled_at is None or u.usage_basis.get('total_tokens')!='provider_reported'))
            for i,(u,r) in enumerate(previous)):
        raise HTTPException(409,'Campaign đã dừng, hoàn tất hoặc có kết quả chưa rõ.')
    if db.scalar(select(UserSession.id).where(UserSession.user_id==c.owner_id,
            UserSession.token_hash==c.session_token_sha256,UserSession.expires_at>func.clock_timestamp())) is None:
        raise HTTPException(403,'Phiên đã duyệt không còn hợp lệ.')


def _action(db,c,previous,index,claiming=None):
    _sequence(db,c,previous,index)
    operation,case_index=c.steps()[index]
    brief=c.browser_briefs[case_index]
    value={'operation':operation,'step':index,'category':str(case_index+1),
        'previous_run_id':str(previous[-1][1].id) if previous else None,
        'design_id':None,'parent_run_id':None,'proposal_sha256':None,
        'intent_sha256':brief.intent_sha256,'reference_product_id':brief.reference_product_id,'valid_until':c.valid_until.isoformat()}
    if operation=='content_generate':
        current=db.get(DesignIntent,c.owner_id,populate_existing=True)
        if current is None or current.document!=brief.intent or current.reference_product_id!=brief.reference_product_id:
            raise HTTPException(409,'Brief hiện tại khác brief đã duyệt; cần khôi phục hoặc duyệt lại.')
        value['intent_revision']=current.revision
    else:
        source=previous[1 if operation=='image_regenerate' else index-1][1]
        design=db.get(Design,source.design_id,populate_existing=True)
        if design is None or design.user_id!=c.owner_id or design.status!='ready' or design.pricing_snapshot is not None or design.requirements_snapshot['intent']!=brief.intent:
            raise HTTPException(409,'Thiết kế không còn đủ điều kiện tạo ảnh.')
        if operation=='image_regenerate':
            # Step2's signed acknowledgment accepted the NEW ring image.
            receipt=previous[2][0].usage_details['acceptance'].get('browser',{})
            if receipt.get('previous_run_id')!=str(source.id):
                raise HTTPException(409,'Nhẫn mới chưa được xác nhận chấp nhận.')
        if db.scalar(select(func.count()).select_from(Run).where(Run.design_id==design.id,Run.kind=='image',*( (Run.id!=claiming.run_id,) if claiming else () )))>=3:
            raise HTTPException(429,'Thiết kế đã hết lượt ảnh.')
        value.update(design_id=str(design.id),parent_run_id=str(source.id),proposal_sha256=design.proposal_sha256,intent_revision=design.intent_revision)
    if db.scalar(select(func.count()).select_from(Run).where(Run.user_id==c.owner_id,Run.kind=='image',*( (Run.id!=claiming.run_id,) if claiming else () )))>=12:
        raise HTTPException(429,'Tài khoản đã hết lượt ảnh.')
    return value


def available(db,user,cookie):
    c=authorize(user,cookie)
    provider='groq'
    # Read-only transaction: same serialization lock order as admission.
    now=admission.locks(db,provider,user.id)
    c=authorize(user,cookie,now)
    previous=rows(db,c);action=_action(db,c,previous,len(previous))
    provider='groq' if action['operation']=='content_generate' else 'cloudflare'
    from app.services.atelier_local_acceptance import provider_policy
    p=provider_policy(provider,owner_id=user.id,cookie=cookie,now=now)
    check=admission.check_capacity if provider=='groq' else admission.check_image_capacity
    check(db,p,user.id,now)
    if action['operation']!='content_generate':
        from app.services.atelier_images import storage
        storage.configured()
    action['valid_until']=c.valid_until.isoformat()
    return c,action,now


def confirm(db,user,cookie,accepted_previous_run_id):
    c,action,now=available(db,user,cookie)
    if accepted_previous_run_id!=action['previous_run_id']:
        raise HTTPException(409,'Cần xác nhận kết quả đúng của bước trước.')
    body={'purpose':'atelier-browser-confirmation-v1','scope':c.scope(),
        'session_sha256':c.session_token_sha256,**action,
        'expires':min(int(c.valid_until.timestamp()),int(now.timestamp())+180)}
    # Hash/scope/session internals are not returned separately to the UI.
    return {'confirmation':json.dumps({'body':body,'signature':sign(body)},ensure_ascii=False,separators=(',',':')),'action':action}


def validate_admission(db,c,previous,index,now,operation,requirements,design,parent,claiming,confirmation):
    directory(c)
    action=_action(db,c,previous,index,claiming)
    if claiming is not None:
        binding=claiming.usage_details['acceptance'].get('browser')
    else:
        try:
            token=json.loads(confirmation or '')
            binding=token['body']
            if not hmac.compare_digest(sign(binding),token['signature']):raise ValueError()
        except (ValueError,TypeError,KeyError):
            raise HTTPException(409,'Cần xác nhận thao tác mới trên browser.') from None
    expected={'purpose':'atelier-browser-confirmation-v1','scope':c.scope(),'session_sha256':c.session_token_sha256,**action}
    if not isinstance(binding,dict) or set(binding)!=(set(expected)|{'expires'}) or any(binding[k]!=v for k,v in expected.items()) or type(binding['expires']) is not int or binding['expires']<=int(now.timestamp()):
        raise HTTPException(409,'Xác nhận đã hết hạn hoặc brief/phiên/thao tác thay đổi.')
    if operation=='content_generate':
        if claiming is not None:
            requirements=db.get(Design,claiming.design_id).requirements_snapshot
        if requirements['intent']!=c.browser_briefs[c.steps()[index][1]].intent or requirements['intent_revision']!=binding['intent_revision'] or requirements['strategy']!='hybrid' or requirements['variation']!=0:
            raise HTTPException(409,'Brief/revision không khớp xác nhận.')
    elif claiming is None and (str(design.id)!=binding['design_id'] or str(parent.id)!=binding['parent_run_id']):
        raise HTTPException(409,'Nguồn ảnh không khớp xác nhận.')
    elif claiming is not None:
        run=db.get(Run,claiming.run_id)
        if str(run.design_id)!=binding['design_id'] or str(run.parent_run_id)!=binding['parent_run_id']:
            raise HTTPException(409,'Lineage đã thay đổi.')
    return binding


def close(c,reason):
    path=directory(c,closed_ok=True)/'CLOSED'
    if not path.exists():
        from datetime import datetime,timezone
        raw=json.dumps({'scope':c.scope(),'reason':reason,'closed_at':datetime.now(timezone.utc).isoformat()}).encode()
        try:fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
        except FileExistsError:return {'closed':True,'provider_calls':0}
        with os.fdopen(fd,'wb') as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        if os.name=='posix':
            fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(fd)
            finally:os.close(fd)
    return {'closed':True,'provider_calls':0}


def stop_failed(factory):
    """Failure/unknown permanently stops v3 even if late recovery later succeeds."""
    try:c=configured()
    except (ValueError,KeyError,OSError):return
    if c.protocol_version!=PROTOCOL:return
    with factory() as db:
        if any(r.status in ('failed','unknown','cancelled') for u,r in rows(db,c)):
            close(c,'STOP_FAILURE_OR_UNKNOWN_NO_REPLAY')
