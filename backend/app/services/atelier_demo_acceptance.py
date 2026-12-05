"""Customer13 local demo: normal manual actions on unchanged ledger locks.

No fixed category order, manual UAT confirmation or provider transport here.
Every reservation/claim keeps session, current-intent, scope and lineage guards.
"""
import math,hmac
from datetime import timedelta
from fastapi import HTTPException
from sqlalchemy import select,func
from app.models import AtelierAIUsage as Usage,AtelierGenerationRun as Run,AtelierDesign as Design,UserSession
from app.models.design_intent import DesignIntent
from app.services import atelier_admission as admission
from shared.atelier_local_campaign import configured,DEMO_PROTOCOL,session_hash
from shared.atelier_dispatch import digest
from shared.atelier_image import ImageError

def authorize(user,cookie,now=None):
    from app.services.atelier_browser_acceptance import directory
    from app.services.atelier_local_acceptance import provider_policy
    from app.services import atelier_recovery as recovery
    try:
        c=configured(now)
        if c.protocol_version!=DEMO_PROTOCOL or user.id!=13 or not user.is_active or user.role.name!='customer' or not hmac.compare_digest(session_hash(cookie),c.session_token_sha256):
            raise ValueError('Wrong demo/session')
        if not recovery.enabled() or recovery.Settings.load()!=recovery.Settings(30,25,5):raise ValueError('Recovery required')
        for provider in ('groq','cloudflare'):provider_policy(provider,owner_id=13,cookie=cookie,now=now)
        directory(c)
        return c
    except (ValueError,KeyError,OSError,ImageError):raise HTTPException(503,'Phiên demo đã đóng, hết hạn hoặc không đúng tài khoản.') from None

def selected(user,cookie):
    try:c=configured()
    except (ValueError,KeyError,OSError):return False
    if c.protocol_version!=DEMO_PROTOCOL:return False
    authorize(user,cookie)
    return True

def history(db,c):
    return db.execute(select(Usage,Run).join(Run,Run.id==Usage.run_id).where(
        Usage.usage_details['acceptance']['scope']['campaign_id'].astext==c.campaign_id)
        .order_by(Usage.reserved_at,Usage.id)).all()

def inspect_history(c,rows,*,exclude=None):
    counts={'groq':0,'cloudflare':0}
    for usage,run in rows:
        if usage.provider not in counts or usage.user_id!=13 or run.user_id!=13:raise HTTPException(403,'Wrong demo history owner/provider.')
        if usage.usage_details.get('acceptance',{}).get('scope')!=c.scope():raise HTTPException(409,'Demo scope changed.')
        if exclude is not None and usage.id==exclude:continue
        counts[usage.provider]+=1
        if (run.status in ('queued','reserved','running','unknown') or usage.invocation_state in ('dispatch_claimed','outcome_unknown') or
                usage.usage_details.get('bound_exceeded') or
                (usage.invocation_state=='response_received' and usage.provider=='groq' and usage.reservation_settled_at is None)):
            raise HTTPException(409,'Kết quả đang chờ hoặc chưa rõ; không gửi thêm yêu cầu.')
    return counts

def admit(db,c,rows,user_id,now,operation,*,requirements=None,design=None,parent=None,claiming=None):
    # Called under the same global/provider/owner locks on reserve AND claim.
    from app.services.atelier_browser_acceptance import directory
    directory(c)
    if user_id!=13 or c.owner_id!=13:raise HTTPException(403,'Wrong demo owner.')
    if operation not in ('content_generate','image_generate','image_regenerate'):raise HTTPException(409,'Unknown operation.')
    counts=inspect_history(c,rows,exclude=claiming.id if claiming else None)
    provider='groq' if operation=='content_generate' else 'cloudflare'
    ceiling=c.max_groq_posts if provider=='groq' else c.max_flux_posts
    if counts[provider]>=ceiling:raise HTTPException(429,'Demo đã hết lượt API được duyệt.')
    if claiming:
        binding=claiming.usage_details.get('acceptance',{}).get('demo')
        if not isinstance(binding,dict) or binding.get('operation')!=operation:raise HTTPException(409,'Demo reservation binding missing.')
        design=db.get(Design,claiming.design_id)
        if design is None or design.user_id!=13:raise HTTPException(403,'Wrong design owner.')
        if operation=='content_generate':requirements=design.requirements_snapshot
        else:parent=db.get(Run,db.get(Run,claiming.run_id).parent_run_id)
    binding_now={'operation':operation}
    if operation=='content_generate':
        current=db.get(DesignIntent,13,populate_existing=True)
        if (current is None or requirements is None or current.document!=requirements['intent'] or current.revision!=requirements['intent_revision'] or
                requirements['strategy']!='hybrid' or requirements['variation']!=0):raise HTTPException(409,'Brief đã thay đổi; lưu lại trước khi tạo.')
        binding_now.update(intent_sha256=digest(current.document),intent_revision=current.revision,reference_product_id=current.reference_product_id)
    else:
        if (design is None or parent is None or design.user_id!=13 or parent.user_id!=13 or parent.design_id!=design.id or
                design.status!='ready' or design.pricing_snapshot is not None or parent.status!='succeeded' or
                parent.kind!=('image' if operation=='image_regenerate' else 'content') or digest(design.validated_proposal)!=design.proposal_sha256):
            raise HTTPException(409,'Thiết kế hoặc ảnh nguồn không đủ điều kiện.')
        # Only designs produced by THIS new demo; historical designs remain untouched.
        if not any(u.design_id==design.id and u.provider=='groq' and r.status=='succeeded' for u,r in rows):
            raise HTTPException(409,'Chỉ tạo ảnh cho thiết kế thuộc demo hiện tại.')
        binding_now.update(design_id=str(design.id),parent_run_id=str(parent.id),proposal_sha256=design.proposal_sha256)
        if operation=='image_regenerate':binding_now.update(prompt_sha256=parent.prompt_sha256,image_sha256=parent.image_sha256)
    if claiming:
        if binding!=binding_now:raise HTTPException(409,'Brief hoặc frozen lineage đã thay đổi.')
        latest=db.scalar(select(func.max(Usage.dispatch_claimed_at)).where(Usage.user_id==13,Usage.id!=claiming.id))
        if latest and now-latest<timedelta(seconds=60):raise HTTPException(429,'Chờ đủ60 giây giữa các lượt AI.')
        return claiming.usage_details['acceptance']
    return {'scope':c.scope(),'step':len(rows),'demo':binding_now}

def capabilities(db,user,cookie):
    c=authorize(user,cookie);now=admission.locks(db,'groq',13);c=authorize(user,cookie,now)
    if db.scalar(select(UserSession.id).where(UserSession.user_id==13,UserSession.token_hash==c.session_token_sha256,UserSession.expires_at>now)) is None:
        raise HTTPException(403,'Session expired.')
    rows=history(db,c);counts={'groq':sum(u.provider=='groq' for u,r in rows),'cloudflare':sum(u.provider=='cloudflare' for u,r in rows)}
    remaining={'content':max(0,c.max_groq_posts-counts['groq']),'image':max(0,c.max_flux_posts-counts['cloudflare'])}
    latest=db.scalar(select(func.max(Usage.reserved_at)).where(Usage.user_id==13))
    claimed=db.scalar(select(func.max(Usage.dispatch_claimed_at)).where(Usage.user_id==13))
    wait=max(0,math.ceil(max(((v+timedelta(seconds=60)-now).total_seconds() for v in (latest,claimed) if v),default=0)))
    content=False;image=False;message=''
    try:inspect_history(c,rows)
    except HTTPException:message='Đang chờ xác minh kết quả trước; chưa thể gửi thêm.'
    if wait:message=f'Chờ {wait} giây trước lượt AI tiếp theo.'
    if not message:
        from app.services.atelier_local_acceptance import provider_policy
        for provider,check in (('groq',admission.check_capacity),('cloudflare',admission.check_image_capacity)):
            if remaining['content' if provider=='groq' else 'image']:
                try:
                    check(db,provider_policy(provider,owner_id=13,cookie=cookie,now=now),13,now)
                    if provider=='groq':content=True
                    else:image=True
                except HTTPException:pass
    eligible=list({str(u.design_id) for u,r in rows if u.provider=='groq' and r.status=='succeeded'})
    return {'content_enabled':content,'image_enabled':image,'local_acceptance':{'active':True,'mode':'demo','action':None,
        'remaining':remaining,'wait_seconds':wait,'status':message,'eligible_design_ids':eligible,'valid_until':c.valid_until.isoformat()}}

def stop_unsafe(factory):
    # Known failed responses consume allowance but are not redispatched. Unknown
    # outcomes/integrity or bound breaches close the demo permanently.
    try:c=configured()
    except (ValueError,KeyError,OSError):return
    if c.protocol_version!=DEMO_PROTOCOL:return
    with factory() as db:
        rows=history(db,c)
        if any(r.status=='unknown' or u.invocation_state=='outcome_unknown' or u.usage_details.get('bound_exceeded') for u,r in rows):
            from app.services.atelier_browser_acceptance import close
            close(c,'DEMO_STOP_UNKNOWN_OR_BOUND_NO_REPLAY')
