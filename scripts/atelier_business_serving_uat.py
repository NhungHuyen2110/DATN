"""Bounded actual serving UAT on one accepted ring, no quote/order/provider."""
import asyncio
from datetime import datetime,timedelta,timezone
import hashlib,json
from pathlib import Path
import sys

import httpx
import deploy_atelier_business_delta6 as deployment
import verify_atelier_business_serving as readonly

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'.local-tmp/atelier-business-serving/uat'
OUT.mkdir(exist_ok=True)
BASE='http://127.0.0.1:18080'
RING='ce4d2f1b-4136-4781-bc5e-1e61ab4ed830'
ORIGINAL='4f8fd350-f08c-446f-baac-d52c6fa3bd01'
SELECTED='cdce36da-d2cc-4685-9f89-722ea7a0574b'


def save(name,data):
    with (OUT/name).open('x',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2)


def sessions(require_customer=True):
    candidates={'customer13':readonly.cookie()}
    path=ROOT/'.local-tmp/backups/loyalty-phase2/production-20261130-203043/private/acceptance-sessions.json'
    if path.exists():
        values=json.loads(path.read_text(encoding='utf-8-sig'))
        for role in ('admin','pro'):
            if isinstance(values.get(role),dict) and isinstance(values[role].get('token'),str):
                candidates['existing_'+role]=values[role]['token']
    path=ROOT/'.local-tmp/atelier-business-serving/private/role-sessions.dpapi.json'
    if path.exists():
        import subprocess
        code=r'''$ErrorActionPreference='Stop';$d=Get-Content -LiteralPath 'D:\LUMIERE-FINAL-TEST\.local-tmp\atelier-business-serving\private\role-sessions.dpapi.json' -Raw|ConvertFrom-Json;$out=@{};foreach($role in @('customer13','admin','staff')){if($d.$role){$s=ConvertTo-SecureString $d.$role;$p=[Runtime.InteropServices.Marshal]::SecureStringToBSTR($s);try{$out[$role]=[Runtime.InteropServices.Marshal]::PtrToStringBSTR($p)}finally{[Runtime.InteropServices.Marshal]::ZeroFreeBSTR($p);$s.Dispose()}}};$out|ConvertTo-Json -Compress'''
        p=subprocess.run(['powershell','-NoProfile','-NonInteractive','-Command',code],capture_output=True,timeout=20)
        assert p.returncode==0
        for role,token in json.loads(p.stdout.decode('utf-8-sig')).items():
            candidates['customer13' if role=='customer13' else 'secure_'+role]=token
    verified={};checks=[]
    for label,token in candidates.items():
        with httpx.Client(base_url=BASE+'/api',trust_env=False,timeout=15,cookies={'lumiere_session':token}) as client:
            r=client.get('/auth/me')
        checks.append({'source':label,'http_status':r.status_code})
        if r.status_code==200:
            actor=r.json();role=actor['role']
            if label=='customer13':assert actor['id']==13 and role=='customer'
            verified[label]={'cookie':token,'id':actor['id'],'role':role}
    if require_customer:assert 'customer13' in verified
    return verified,checks


def request(actor,method,path,body=None,expected=200):
    with httpx.Client(base_url=BASE+'/api',trust_env=False,timeout=15,
        cookies={'lumiere_session':actor['cookie']} if actor else {}) as client:
        r=client.request(method,path,**({'json':body} if body is not None else {}))
    assert r.status_code==expected,(method,path,r.status_code,r.text[:160])
    assert 'no-store' in r.headers.get('cache-control',''),(path,'private cache missing')
    return r


def invariant_detail(detail):
    d=detail['design']
    return dict(id=d['id'],requirements=d['requirements'],proposal=d['proposal'],proposal_sha256=d['proposal_sha256'],
        created_at=d['created_at'],runs=detail['runs'])


async def browser(actor,before):
    sys.path.insert(0,str(ROOT/'.local-tmp/browser-python'))
    from playwright.async_api import async_playwright
    checks=[];errors=[];mutations=[]
    async with async_playwright() as p:
        b=await p.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
        try:
            context=await b.new_context()
            await context.add_cookies([dict(name='lumiere_session',value=actor['cookie'],url=BASE,httpOnly=True)])
            async def guard(route):
                req=route.request
                allowed=req.url.startswith(BASE+'/') and (req.method in ('GET','HEAD') or (
                    req.method=='POST' and req.url.split('?')[0] in [BASE+'/api/atelier/v1/designs/'+RING+'/'+x for x in ('selected-image','save','estimate','submit')]))
                if not allowed:await route.abort();return
                if req.method=='POST':mutations.append(req.url.removeprefix(BASE))
                await route.continue_()
            await context.route('**/*',guard)
            page=await context.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
            await page.goto(BASE+'/pages/account.html#designs/'+RING,wait_until='networkidle')
            await page.locator('.design-information h3').wait_for()
            await page.wait_for_function("document.querySelectorAll('.design-visual img').length===2 && [...document.querySelectorAll('.design-visual img')].every(x=>x.complete&&x.naturalWidth>0)")
            choose=page.get_by_role('button',name='Chọn ảnh này',exact=True)
            assert await choose.count()==1
            async with page.expect_response(lambda r:r.url.endswith('/selected-image') and r.request.method=='POST') as response:
                await choose.click()
            assert (await response.value).status==200
            await page.locator('.design-photo').filter(has_text='Phiên bản 3').get_by_role('button',name='Ảnh đang chọn',exact=True).wait_for()
            checks.append('Actual browser selected the accepted ring regeneration from older account history')
            async with page.expect_response(lambda r:r.url.endswith('/save') and r.request.method=='POST') as response:
                await page.get_by_role('button',name='Lưu thiết kế',exact=True).click()
            assert (await response.value).status==200
            await page.get_by_text('Thiết kế đã được lưu trên tài khoản.',exact=True).wait_for()
            async with page.expect_response(lambda r:r.url.endswith('/estimate') and r.request.method=='POST') as response:
                await page.get_by_role('button',name='Tính giá dự kiến',exact=True).click()
            response=await response.value;assert response.status==200
            estimate=await response.json();assert estimate['status'] in ('pricing_unavailable','requires_manual_quote') and estimate['total_vnd'] is None
            await page.wait_for_function("document.querySelectorAll('.design-photo button').length===2 && [...document.querySelectorAll('.design-photo button')].every(x=>x.disabled)")
            checks.append('Actual browser manual estimate NULL; both image selections frozen')
            async with page.expect_response(lambda r:r.url.endswith('/submit') and r.request.method=='POST') as response:
                await page.get_by_role('button',name='Gửi Admin duyệt',exact=True).click()
            response=await response.value;assert response.status==200
            submitted=await response.json();assert submitted['submission_revision']==1 and submitted['status']=='submitted'
            await page.locator('.design-state').filter(has_text='Chờ duyệt').wait_for()
            checks.append('Actual browser submitted ring revision1 for a real manual quote; no official price assigned')
            await page.reload(wait_until='networkidle')
            await page.locator('.design-state').filter(has_text='Chờ duyệt').wait_for()
            assert await page.get_by_role('button',name='Gửi Admin duyệt',exact=True).is_disabled()
            assert not errors,errors
            return dict(checks=checks,mutation_paths=mutations,errors=errors,estimate=estimate,
                no_dependency_overrides=True,no_intercepted_response_fixtures=True,actual_browser=True)
        finally:await b.close()


def run():
    assert not (OUT/'mutation-plan.json').exists(),'Never replay serving UAT without inspecting its durable state'
    deployed=json.loads((OUT.parent/'attempt-2/deployment-result.json').read_text(encoding='utf-8'))
    assert deployed['status']=='PASS_DELTA6_DEPLOYED_DATA_UNCHANGED'
    roles,session_checks=sessions();actor=roles['customer13'];save('session-availability.json',session_checks)
    before=deployment.probe(deployment.DATA)
    detail=request(actor,'GET','/atelier/v1/designs/'+RING).json()
    d=detail['design'];assert d['status']=='ready' and d['selected_generation_id']==ORIGINAL
    assert d['pricing_snapshot'] is None and d['submission_revision']==0 and d['confirmed_price_vnd'] is None
    expiry=datetime.now(timezone.utc)+timedelta(minutes=45)
    plan=dict(at=deployment.stamp(),scope='User-authorized bounded actual local serving UAT; one accepted ring only',
        authorization='../approval-receipt.json',execution_deadline_utc=expiry.isoformat(),customer_id=13,
        design_id=RING,current_state='ready',expected_state='submitted',revision='0 -> 1',
        selected_image_before=ORIGINAL,selected_image_after=SELECTED,
        impacts=['selected_generation_id','NULL manual pricing snapshot/priced_at','status/submission_revision/submission_snapshot/submitted_at/updated_at'],
        preserved=['Original and regenerated image bytes, all runs, human review receipts and feedback','Requirements/proposal/lineage','All other 3 accepted designs remain ready/unsubmitted; no orders'],
        official_quote='Not supplied; no Admin decision or synthetic price permitted',
        max_quote_requests=1,max_orders=0,max_ratings=0,max_provider_payment_webhook_calls=0,
        before=before)
    save('mutation-plan.json',plan)
    assert datetime.now(timezone.utc)<expiry
    browser_report=asyncio.run(browser(actor,detail));save('browser-result.json',browser_report)
    after_detail=request(actor,'GET','/atelier/v1/designs/'+RING).json();after_d=after_detail['design']
    assert invariant_detail(after_detail)==invariant_detail(detail)
    assert after_d['selected_generation_id']==SELECTED and after_d['status']=='submitted'
    assert after_d['submission_revision']==1 and after_d['estimated_price_vnd'] is None and after_d['confirmed_price_vnd'] is None
    frozen=after_d['submission_snapshot'];assert frozen['selected_generation_id']==SELECTED
    assert frozen['proposal_sha256']==d['proposal_sha256'] and frozen['selected_image_sha256']==next(r['sha256'] for r in json.loads((ROOT/'.local-tmp/atelier-business-e2e/serving-final-readonly.json').read_text())['designs'] if r['id']==RING for r in r['images'] if r['id']==SELECTED)
    body=dict(expected_submission_revision=0,selected_generation_id=SELECTED,pricing_sha256=after_d['pricing_snapshot']['sha256'])
    first=request(actor,'POST','/atelier/v1/designs/'+RING+'/submit',body).json()
    assert first['status']=='submitted' and first['submission_revision']==1
    request(actor,'POST','/atelier/v1/designs/'+RING+'/submit',{**body,'expected_submission_revision':3},expected=409)
    request(actor,'POST','/atelier/v1/designs/'+RING+'/selected-image',{'run_id':ORIGINAL},expected=409)
    request(actor,'GET','/admin/atelier/designs',expected=403)
    request(actor,'GET','/admin/atelier/research/export.csv',expected=403)
    request(actor,'GET','/staff/orders',expected=403)
    request(None,'GET','/orders/1',expected=401)
    request(None,'POST','/orders/0/payments/sepay/retry',{},expected=401)
    private_checks=[]
    for entry in roles.values():
        if entry['role']=='customer' and entry['id']!=13:
            request(entry,'GET','/atelier/v1/designs/'+RING,expected=404)
            request(entry,'GET','/atelier/v1/runs/'+SELECTED+'/image',expected=404)
            private_checks.append('Actual authenticated foreign Customer design/image access404')
        if entry['role']=='admin':
            admin_detail=request(entry,'GET','/admin/atelier/designs/'+RING).json()
            assert admin_detail['design']['submission_snapshot']==frozen
            image=request(entry,'GET','/admin/atelier/designs/'+RING+'/images/'+SELECTED)
            assert hashlib.sha256(image.content).hexdigest()==frozen['selected_image_sha256']
            request(entry,'POST','/admin/atelier/designs/'+RING+'/review',{'submission_revision':1,'decision':'approved','note':'Quote amount required'},expected=422)
            private_checks.append('Actual authenticated Admin reads exact request/image and missing quote is rejected422; no decision recorded')
        if entry['role']=='staff':
            request(entry,'GET','/admin/atelier/designs',expected=403)
            request(entry,'GET','/staff/orders')
            private_checks.append('Actual authenticated Staff reads orders and cannot review designs')
    after=deployment.probe(deployment.DATA)
    assert {k:v for k,v in before['seals'].items() if k!='atelier_designs'}=={k:v for k,v in after['seals'].items() if k!='atelier_designs'}
    remaining=0
    for old in before['designs']:
        new=next(r for r in after['designs'] if r['id']==old['id'])
        if old['id']!=RING:
            assert new==old
            if new['status']=='ready':remaining+=1
    assert remaining==3
    result=dict(at=deployment.stamp(),status='PASS_ACTUAL_CUSTOMER_RING_SUBMITTED_MANUAL_QUOTE_PENDING',
        customer_id=13,design_id=RING,selected_generation_id=SELECTED,submission_revision=1,
        browser=browser_report,private_checks=private_checks,sessions=[{'id':x['id'],'role':x['role']} for x in roles.values()],
        automatic_estimate=None,official_quote=None,three_other_accepted_designs_unchanged=True,
        all_other_tables_unchanged=True,orders_created=0,feedback_written=0,provider_payment_webhook_calls=0,
        before=before,after=after,
        pending=['Real positive VND quote entered by authorized Admin',
            *(['Admin session not available'] if not any(x['role']=='admin' for x in roles.values()) else []),
            *(['Staff session not available'] if not any(x['role']=='staff' for x in roles.values()) else []),
            'Custom tax/commerce evidence and exact activation remain incomplete'])
    save('result.json',result)
    print(json.dumps({k:v for k,v in result.items() if k in ('status','orders_created','feedback_written','three_other_accepted_designs_unchanged','private_checks','pending')}))


def check_private_routes():
    roles,checks=sessions(require_customer=False)
    actor=roles.get('customer13')
    if actor is None:
        actor=next((x for x in roles.values() if x['role']=='staff'),None)
    assert actor is not None,'A genuine Customer or Staff session is required'
    before=deployment.probe(deployment.DATA)
    cases=(
        ('POST','/atelier/v1/designs/'+RING+'/save',{'unknown':'reject'},422),
        ('POST','/orders',{},422),
        ('GET','/atelier/v1/designs/'+RING+'/checkout',None,503),
        ('GET','/admin/orders',None,403),
        ('GET','/orders/2147483647',None,404),
        ('GET','/orders/2147483647/payments/sepay',None,404)) if actor['role']=='customer' else (
        ('GET','/staff/orders',None,200),
        ('PATCH','/staff/orders/2147483647/status',{},422),
        ('GET','/staff/orders/0',None,422),
        ('GET','/orders/2147483647',None,404),
        ('GET','/orders/2147483647/payments/sepay',None,403),
        ('GET','/admin/atelier/designs',None,403))
    for method,path,body,status in cases:
        request(actor,method,path,body,expected=status)
        checks.append(dict(method=method,path=path,status=status,private_cache=True))
    after=deployment.probe(deployment.DATA)
    assert before['seals']==after['seals']
    result=dict(at=deployment.stamp(),status='PASS_ACTUAL_PRIVATE_SUCCESS_DENIAL_AND_VALIDATION',
        actor_role=actor['role'],checks=checks,all_tables_unchanged=True,provider_calls=0,
        commerce_disabled=before['flags']['CUSTOM_ORDER']=='false')
    save('private-route-result.json',result);print(json.dumps({'status':result['status'],'checks':len(checks)}))


async def role_browser(entry):
    sys.path.insert(0,str(ROOT/'.local-tmp/browser-python'))
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        b=await p.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
        try:
            context=await b.new_context()
            await context.add_cookies([dict(name='lumiere_session',value=entry['cookie'],url=BASE,httpOnly=True)])
            async def guard(route):
                if route.request.url.startswith(BASE+'/') and route.request.method in ('GET','HEAD'):await route.continue_()
                else:await route.abort()
            await context.route('**/*',guard)
            page=await context.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            if entry['role']=='admin':
                await page.goto(BASE+'/pages/admin/designs.html#requests/'+RING,wait_until='networkidle')
                await page.locator('.design-information h3').wait_for()
                await page.wait_for_function("document.querySelectorAll('.design-visual img').length===1 && document.querySelector('.design-visual img').naturalWidth>0")
                assert await page.get_by_label('Giá chính thức (VND)',exact=True).input_value()==''
            else:
                await page.goto(BASE+'/pages/staff/orders.html',wait_until='networkidle')
                assert (await page.locator('body').inner_text()).strip()
            assert not errors,errors
            return dict(role=entry['role'],user_id=entry['id'],actual_browser=True,read_only=True,page_errors=errors,
                no_response_fixtures=True,no_dependency_overrides=True)
        finally:await b.close()


def roles_readonly():
    assert not (OUT/'roles-result.json').exists(),'Preserve completed role acceptance'
    roles,checks=sessions(require_customer=False)
    chosen={x['role']:x for x in roles.values() if x['role'] in ('admin','staff')}
    if not chosen:
        print(json.dumps({'status':'PENDING_SECURE_LOCAL_ROLE_SESSIONS','no_mutations':True}));return
    before=deployment.probe(deployment.DATA)
    sql="SELECT submission_snapshot,confirmed_price_vnd FROM atelier_designs WHERE id='"+RING+"'"
    state=deployment.probe("from sqlalchemy import text;from app.core.database import engine;import json\nwith engine.connect() as db:\n db.execute(text('SET TRANSACTION READ ONLY'));r=db.execute(text("+repr(sql)+")).one();assert r[1] is None;print(json.dumps({'snapshot':r[0]}))")
    frozen=state['snapshot']
    completed=[]
    for role,entry in chosen.items():
        if role=='admin':
            response=request(entry,'GET','/admin/atelier/designs/'+RING).json()
            assert response['design']['submission_snapshot']==frozen
            image=request(entry,'GET','/admin/atelier/designs/'+RING+'/images/'+SELECTED)
            assert hashlib.sha256(image.content).hexdigest()==frozen['selected_image_sha256']
            request(entry,'POST','/admin/atelier/designs/'+RING+'/review',{
                'submission_revision':1,'decision':'approved','note':'Quote amount required'},expected=422)
            checks.append({'role':role,'request_and_selected_image_binding':True,'missing_official_quote_rejected':422,'decision_recorded':False})
        else:
            request(entry,'GET','/staff/orders')
            request(entry,'GET','/admin/atelier/designs',expected=403)
            request(entry,'GET','/admin/atelier/research/export.csv',expected=403)
            request(entry,'GET','/atelier/v1/designs/'+RING,expected=403)
            checks.append({'role':role,'staff_order_reads':200,'admin_design_research_denied':403,'customer_design_denied':403})
        completed.append(asyncio.run(role_browser(entry)))
    after=deployment.probe(deployment.DATA)
    # The operator may legitimately log in another role while these reads run.
    assert {k:v for k,v in before['seals'].items() if k!='user_sessions'}=={k:v for k,v in after['seals'].items() if k!='user_sessions'}
    result=dict(at=deployment.stamp(),status='PASS_ACTUAL_AVAILABLE_ADMIN_STAFF_READONLY',
        roles=completed,checks=checks,missing_roles=sorted({'admin','staff'}-set(chosen)),
        official_quote=None,review_decisions=0,orders_created=0,provider_payment_calls=0,
        business_data_unchanged=True,session_records_changed_during_operator_login=before['seals']['user_sessions']!=after['seals']['user_sessions'])
    if len(chosen)==2:save('roles-result.json',result)
    else:
        name='roles-partial-'+next(iter(chosen))+'-result.json'
        if not (OUT/name).exists():save(name,result)
        parts=[json.loads(p.read_text(encoding='utf-8')) for p in OUT.glob('roles-partial-*-result.json')]
        completed_roles={r['role'] for part in parts for r in part['roles']}
        if completed_roles=={'admin','staff'} and not (OUT/'roles-result.json').exists():
            aggregate=dict(at=deployment.stamp(),status='PASS_ACTUAL_ADMIN_AND_STAFF_SEPARATE_AUTHENTICATED_SESSIONS',
                evidence_parts=[p.name for p in OUT.glob('roles-partial-*-result.json')],
                roles=[r for part in parts for r in part['roles']],
                official_quote=None,review_decisions=0,orders_created=0,provider_payment_calls=0,
                no_simultaneous_session_claim=True,business_data_unchanged=True)
            save('roles-result.json',aggregate)
            result=aggregate
    print(json.dumps({k:v for k,v in result.items() if k not in ('checks',)}))


if __name__=='__main__':
    if sys.argv[1:]==['--private-routes']:check_private_routes()
    elif sys.argv[1:]==['--roles-readonly']:roles_readonly()
    elif not sys.argv[1:]:run()
    else:raise SystemExit('Unsupported UAT operation')
