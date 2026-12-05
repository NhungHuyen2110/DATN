"""Actual authenticated read-only HTTP/browser and accounting. Never provider I/O."""
import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'.local-tmp/atelier-business-e2e'
OUT.mkdir(exist_ok=True)
B='lumiere-business-atelier-images-20261203'
A='lumiere-ai-a1-scope-rebind-20261202'
BASE='http://127.0.0.1:18080'


def probe(container,code):
    prefix="import sys;sys.path[:0]=['/srv','/srv/backend','/srv/AI']\n"
    p=subprocess.run(['docker','exec','-i',container,'python','-B','-'],input=(prefix+code).encode(),capture_output=True,timeout=35)
    if p.returncode:
        (OUT/'serving-probe-error.private.txt').write_bytes(p.stderr)
        raise RuntimeError('Read-only runtime probe failed; private error retained')
    return json.loads(p.stdout.splitlines()[-1])


def cookie():
    # Decrypt only the existing Customer session, never provider credentials.
    script=r"""$ErrorActionPreference='Stop'
$doc=Get-Content -LiteralPath 'D:\LUMIERE-FINAL-TEST\.local-tmp\atelier-local-runtime\private\operator-input.dpapi.json' -Raw | ConvertFrom-Json
$secure=ConvertTo-SecureString $doc.customer_session_dpapi
$ptr=[Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
try {[Console]::Write([Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr))}
finally {[Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr);$secure.Dispose()}
"""
    p=subprocess.run(['powershell','-NoProfile','-NonInteractive','-Command',script],capture_output=True,timeout=20)
    if p.returncode:
        (OUT/'session-decryption-error.private.txt').write_bytes(p.stderr)
        raise RuntimeError('Existing Customer session unavailable')
    return p.stdout.decode('utf-8-sig').strip()


SNAPSHOT=r'''
import json,os,hashlib
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
from sqlalchemy import select,text
from sqlalchemy.orm import Session
from app.core.database import engine
from app.models import AtelierDesign as D,AtelierGenerationRun as R,AtelierAIUsage as U
from app.services import atelier_admission as admission
from shared.atelier_dispatch import digest
with engine.connect() as conn:
 conn.execute(text('SET TRANSACTION READ ONLY'))
 assert tuple(conn.execute(text('SELECT current_database(),current_user')).one())==('lumiere_test_original_data','lumiere_test')
 assert conn.scalar(text('SELECT version_num FROM alembic_version'))=='20261203_0020'
 now=conn.scalar(text('SELECT clock_timestamp()'))
 seals={}
 for table in ('atelier_designs','atelier_generation_runs','atelier_ai_usage','orders','order_items','payment_transactions','user_sessions'):
  rows=conn.execute(text('SELECT md5(to_jsonb(t)::text) FROM '+table+' t ORDER BY md5(to_jsonb(t)::text)')).scalars().all()
  seals[table]={'rows':len(rows),'sha256':hashlib.sha256('|'.join(rows).encode()).hexdigest()}
 with Session(bind=conn) as db:
  designs=[]
  for d in db.scalars(select(D).where(D.user_id==13).order_by(D.created_at,D.id)):
   runs=db.scalars(select(R).where(R.design_id==d.id).order_by(R.version)).all()
   designs.append(dict(id=str(d.id),status=d.status,category_id=d.category_id,
    proposal_sha256=d.proposal_sha256,requirements_sha256=d.requirements_sha256,
    selected_generation_id=str(d.selected_generation_id) if d.selected_generation_id else None,
    submission_revision=d.submission_revision,estimated_price_vnd=str(d.estimated_price_vnd) if d.estimated_price_vnd is not None else None,
    images=[dict(id=str(r.id),version=r.version,sha256=r.image_sha256,parent=str(r.parent_run_id),
       rating_present=r.rating is not None) for r in runs if r.kind=='image' and r.status=='succeeded']))
  fixed={}
  for provider in ('groq','cloudflare'):
   policy=NS(provider=provider,window_seconds=86400)
   rows=db.scalars(select(U).where(U.provider==provider,admission.charged_in_window(policy,now))).all()
   fixed[provider]={'calls':len(rows),'tokens':sum(r.total_tokens or 0 for r in rows) if provider=='groq' else None,
      'held_neurons':sum(int(r.reservation_units.get('neurons',0)) for r in rows if r.reservation_settled_at is None)}
  trailing={}
  for provider in ('groq','cloudflare'):
   rows=db.scalars(select(U).where(U.provider==provider)).all()
   start_us=int((now-timedelta(seconds=86400)).timestamp()*1000000)
   def charged(r):
    observed=(r.usage_details or {}).get('response_observed_at_us')
    return r.reservation_settled_at is None or (r.invocation_state!='not_attempted' and (
       observed is None or r.dispatch_claimed_at is None or int(observed)<int(r.dispatch_claimed_at.timestamp()*1000000) or int(observed)>=start_us))
   current=[r for r in rows if charged(r)]
   trailing[provider]={'calls':len(current),'tokens':sum(r.total_tokens or 0 for r in current) if provider=='groq' else None,
    'held_neurons':sum(int(r.reservation_units.get('neurons',0)) for r in current if r.reservation_settled_at is None)}
  usage=db.scalars(select(U)).all()
  outstanding=sum(int(r.reservation_units.get('neurons',0)) for r in usage if r.reservation_settled_at is None)
  assert outstanding==300
  root=__import__('pathlib').Path(os.environ['LUMIERE_ATELIER_LOCAL_ACCEPTANCE_ROOT'])
  campaigns=[{'id':p.name,'closed':(p/'CLOSED').exists()} for p in root.iterdir() if p.is_dir() and p.name.startswith('local-ai-')]
  assert len(campaigns)==2 and all(p['closed'] for p in campaigns)
  result=dict(database='lumiere_test_original_data',revision='20261203_0020',now_utc=now.isoformat(),
   rollover_boundary_utc='2026-12-04T00:00:00+00:00',rollover_observed=now>=datetime(2026,12,4,tzinfo=timezone.utc),
   fixed_window=fixed,trailing86400=trailing,outstanding_neurons=outstanding,campaigns=campaigns,
   seals=seals,designs=designs,read_only_transaction=True,provider_requests=0)
print(json.dumps(result))
'''


def get(path,token=None):
    request=urllib.request.Request(BASE+path,headers={'Cookie':'lumiere_session='+token} if token else {})
    try:
        with urllib.request.urlopen(request,timeout=20) as response:
            return response.status,response.headers,response.read()
    except urllib.error.HTTPError as e:return e.code,e.headers,e.read()


async def browser(token,designs):
    sys.path.insert(0,str(ROOT/'.local-tmp/browser-python'))
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        b=await p.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
        context=await b.new_context()
        await context.add_cookies([{'name':'lumiere_session','value':token,'url':BASE,'httpOnly':True}])
        page=await context.new_page();errors=[];blocked=[]
        page.on('pageerror',lambda e:errors.append(str(e)))
        async def guard(route):
            req=route.request
            if req.url.startswith(BASE+'/') and req.method in ('GET','HEAD'):
                await route.continue_()
            else:
                blocked.append({'method':req.method,'path':req.url.split('?')[0].replace(BASE,'')})
                await route.abort()
        await context.route('**/*',guard)
        rendered=[]
        for d in designs:
            if not d['images']:continue
            await page.goto(BASE+'/pages/account.html#designs/'+d['id'],wait_until='networkidle')
            await page.locator('.design-information h3').wait_for(timeout=12000)
            await page.wait_for_function("document.querySelectorAll('.design-visual img').length > 0",timeout=12000)
            loaded=await page.locator('.design-visual img').evaluate_all('(xs)=>xs.map(x=>({complete:x.complete,width:x.naturalWidth}))')
            assert all(x['complete'] and x['width']>0 for x in loaded),loaded
            rendered.append({'id':d['id'],'images_rendered':len(loaded),'actual_browser':True})
        await b.close()
        return dict(designs=rendered,page_errors=errors,blocked_requests=blocked,
            no_mutations_allowed=True,no_response_fixtures=True,no_dependency_overrides=True)


def main():
    before=probe(B,SNAPSHOT)
    (OUT/'serving-before.json').write_text(json.dumps(before,indent=2),encoding='utf-8')
    token=cookie();checks=[]
    for path in ('/api/auth/me','/api/atelier/v1/capabilities','/api/atelier/v1/designs','/api/orders/my','/api/cart','/api/wishlist'):
        status,headers,raw=get(path,token)
        assert status==200,(path,status)
        if path=='/api/auth/me':assert json.loads(raw)['id']==13
        if path=='/api/atelier/v1/capabilities':
            assert json.loads(raw)==dict(persistence_enabled=True,content_enabled=False,image_enabled=False,live_image_generation_validated=False)
        checks.append({'path':path,'status':status})
    for d in before['designs']:
        status,headers,raw=get('/api/atelier/v1/designs/'+d['id'],token)
        assert status==200 and 'no-store' in headers['cache-control']
        detail=json.loads(raw)
        assert detail['design']['proposal_sha256']==d['proposal_sha256']
        for img in d['images']:
            path='/api/atelier/v1/runs/'+img['id']+'/image'
            status,headers,raw=get(path,token)
            assert status==200 and hashlib.sha256(raw).hexdigest()==img['sha256']
            assert 'no-store' in headers['cache-control'] and headers['content-type'].startswith('image/')
            assert get(path)[0]==401
            checks.append({'run_id':img['id'],'owner':200,'anonymous':401,'sha256_match':True})
    result_browser=asyncio.run(browser(token,before['designs']))
    assert not result_browser['page_errors'],result_browser['page_errors']
    # Observe actual loaded runtime and flags without reading/printing secrets.
    states={}
    for name,role,port,path,key in ((B,'Business',8001,'/internal/atelier/v1/runtime-acceptance-status','LUMIERE_ATELIER_DISPATCH_SECRET'),
        (A,'AI',8000,'/internal/atelier/runtime-acceptance-status','LUMIERE_AI_DIAGNOSTICS_TOKEN')):
        states[role]=probe(name,"import os,json,httpx\nr=httpx.get('http://127.0.0.1:"+str(port)+path+"',headers={'Authorization':'Bearer '+os.environ['"+key+"']},trust_env=False);assert r.status_code==200;print(json.dumps(r.json()))")
        assert all(x['loaded_parity'] for x in states[role]['loaded_sources'])
        assert all(states[role]['flags'][k]=='false' for k in ('PERSISTENT_GENERATION','IMAGE_GENERATION','PERSISTENT_DISPATCH'))
    assert states['Business']['flags']['CUSTOM_ORDER']=='false'
    after=probe(B,SNAPSHOT)
    assert before['seals']==after['seals'],'Read-only probe changed protected records'
    report=dict(at=datetime.now(timezone(timedelta(hours=7))).isoformat(),status='PASS_READONLY_ACTUAL_SERVING',
        http_checks=checks,browser=result_browser,runtime=states,accounting=after,
        protected_records_unchanged=True,provider_requests=0,serving_business_mutations=0,
        rollover_status='PASS_ACTUAL_FIXED_WINDOW' if after['rollover_observed'] else 'PENDING_BEFORE_07_00_GMT7')
    (OUT/'serving-result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps({'status':report['status'],'http_checks':len(checks),'browser_designs':len(result_browser['designs']),
        'rollover':report['rollover_status'],'outstanding_neurons':after['outstanding_neurons'],'records_unchanged':True}))


if __name__=='__main__':main()
