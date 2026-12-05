"""Real isolated HTTP/PG/browser with mocked provider transport ONLY.

Synthetic operator input/acknowledgments are test data, never real human UAT.
No dependency overrides. Serving data and provider APIs are inaccessible.
"""
import asyncio,hashlib,json,os,socket,threading,time,unittest,copy
from pathlib import Path
from types import SimpleNamespace as NS
from datetime import timedelta
from uuid import UUID,uuid4
from unittest.mock import patch
import sqlalchemy as sa
import httpx
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pg_atelier_enabled_acceptance import LocalEnabled,models,Usage,Run,admission,ledger,persistence,design_intent,images
from app.routers.atelier_generation import GenerateRequest
from app.schemas.design_brief import IntentWrite,normalize
from shared.atelier_dispatch import digest
from shared.atelier_local_campaign import Campaign,PREFIX,CASES,session_hash
from app.services import atelier_browser_acceptance as browser

ROOT=Path(__file__).resolve().parents[2]


class BrowserAcceptancePG(LocalEnabled):
    def setUp(self):
        super().setUp()
        # Move the synthetic historical owner to Customer13 for lifetime tests.
        with self.factory.begin() as db:
            db.add(models.User(id=13,role_id=1,full_name='SYNTHETIC Customer13',email='fixture13@example.com',password_hash='unused',is_active=True));db.flush()
            db.add(models.UserSession(user_id=13,token_hash=session_hash('cookie-13'),expires_at=self.now+timedelta(days=1)))
        self.user=NS(id=13,is_active=True,role=NS(name='customer'))
        self.c=self.c.model_copy(update={'owner_id':13,'session_token_sha256':session_hash('cookie-13')});self.install(self.c)
        self.historical=[]
        for i in range(4):
            content=self.legacy_content(i);self.next();image=images.create(self.user,UUID(content['run']['design_id']),UUID(content['run']['id']),'old-image-'+str(i),factory=self.factory,acceptance=True)
            self.historical.append(image);self.next()
        images.regenerate(self.user,UUID(self.historical[0]['run']['id']),'old-regen',factory=self.factory,acceptance=True);self.next()
        # Fifth historical Groq row is a failed response: count it, never dispatch it.
        with self.factory.begin() as db:
            old=db.scalar(sa.select(Usage).where(Usage.provider=='groq'));run=db.get(Run,old.run_id)
            values={c.name:getattr(run,c.name) for c in Run.__table__.columns};values.update(id=uuid4(),version=4,idempotency_key='synthetic-old-failure',status='failed',processing_stage='failed',safe_error_code='validation_failed')
            failed=Run(**values);db.add(failed);db.flush()
            values={c.name:getattr(old,c.name) for c in Usage.__table__.columns};values.update(id=uuid4(),run_id=failed.id,status='reserved',invocation_state='not_attempted',reservation_settled_at=None,dispatch_claimed_at=None,dispatch_claim_token=None,finished_at=None,
                input_tokens=None,output_tokens=None,total_tokens=None,reasoning_tokens=None,usage_basis={k:'unknown' for k in old.usage_basis},safe_error_code=None)
            historical=Usage(**values);db.add(historical);db.flush()
            historical.invocation_state='dispatch_claimed';historical.dispatch_claimed_at=old.dispatch_claimed_at;historical.dispatch_claim_token=uuid4();db.flush()
            historical.invocation_state='response_received';historical.status='failed';historical.input_tokens=4003;historical.output_tokens=100;historical.total_tokens=4103
            historical.usage_basis=dict(historical.usage_basis,input_tokens='provider_reported',output_tokens='provider_reported',total_tokens='provider_reported')
            historical.finished_at=old.finished_at;historical.reservation_settled_at=old.reservation_settled_at;historical.safe_error_code='validation_failed'
        self.old_snapshot=self.snapshot_usage();self.old_post_count=len(self.posts)
        self.forms=[{**CASES[i],'notes':f'Operator authored SYNTHETIC brief {i}: flowing lines, quiet balance.'} for i in range(4)]
        briefs=[]
        for form in self.forms:
            saved=self.save_form(form)
            with self.factory() as db:
                briefs.append(browser.prepare(db,self.user,'cookie-13',GenerateRequest(expected_revision=saved['revision'],session_binding=saved['session_binding']))['brief'])
        self.save_form(self.forms[0])
        data=self.c.model_dump(mode='json')
        data.update(protocol_version=browser.PROTOCOL,campaign_id='local-ai-'+'e'*32,browser_briefs=briefs,case_pack_sha256=digest(briefs),
            browser_allocation={'historical_groq_calls':5,'historical_groq_tokens':5303,'historical_flux_calls':5,'historical_flux_holds':300,
            'cumulative_groq_calls':9,'cumulative_groq_tokens':29303,'cumulative_flux_calls':10,'cumulative_flux_neurons':600})
        self.c=Campaign.model_validate_json(json.dumps(data));self.install(self.c)
        self.campaign_root=Path(self.temp.name)/'campaigns';self.campaign_root.mkdir(mode=0o700)
        self.campaign_dir=self.campaign_root/self.c.campaign_id;self.campaign_dir.mkdir(mode=0o700)
        (self.campaign_dir/'scope.json').write_text(json.dumps(self.c.scope()));os.chmod(self.campaign_dir/'scope.json',0o600)
        self.stack.enter_context(patch.dict(os.environ,{PREFIX+'ROOT':str(self.campaign_root),'LUMIERE_ATELIER_CUSTOM_ORDER_ENABLED':'false','LUMIERE_ATELIER_RECOVERY_ENABLED':'true'}))
        # Candidate code, real dependency/auth/DB wiring, no dependency overrides.
        from app.core import database
        from app.routers import atelier_persistence as router,auth,design_intent as intent_router
        self.stack.enter_context(patch.object(database,'SessionLocal',self.factory))
        self.stack.enter_context(patch.object(router,'SessionLocal',self.factory))
        self.stack.enter_context(patch.object(persistence,'SessionLocal',self.factory))
        self.stack.enter_context(patch.object(images,'SessionLocal',self.factory))
        app=FastAPI();app.include_router(auth.router,prefix='/api');app.include_router(intent_router.router,prefix='/api');app.include_router(router.router,prefix='/api')
        assert not app.dependency_overrides
        @app.get('/isolated',response_class=HTMLResponse)
        def page():
            return '''<form id="form"><input type="radio" name="category" value="1" checked><input name="material" value="1"><input name="ring-shape" value="Trơn"><input name="budget"><textarea name="notes"></textarea><p id="atelier-form-note"></p><p id="atelier-summary-status"></p><button id="atelier-explore" type="button">Khám phá thiết kế của bạn</button></form><section id="panel"><div data-exclusive-body></div><p data-exclusive-status></p><button type="button" data-exclusive-create>Tạo phương án AI</button><button type="button" data-exclusive-save>Tạo ảnh</button></section><script type="module">
            import {mountImageWorkflow} from '/assets/js/design-atelier-images.js';
            import {mountBriefBackend} from '/assets/js/design-atelier-backend.js';
            window.LUMIERE_API={base:location.origin+'/api',me:async()=>{const r=await fetch('/api/auth/me');return r.json()},request:async(path,options={})=>{const r=await fetch('/api'+path,{...options,headers:{'Content-Type':'application/json'}});if(!r.ok)throw Error('fixture HTTP '+r.status);return r.json()}};
            const form=document.querySelector('form');
            await mountBriefBackend(form,{getReference:()=>null,hide:()=>{},isShowing:()=>false,restoreReference:async()=>{},showRestored:()=>{}},{customerId:13});
            window.flow=mountImageWorkflow(document.querySelector('#panel'),{form,customerId:13,account:async()=>{const u=await LUMIERE_API.me();if(u.id!==13)throw Error('wrong owner')},render:p=>'<div class="design-visual"></div><h3>'+p.design_name+'</h3>'});await flow.ready;window.ready=true;
            </script>'''
        app.mount('/',StaticFiles(directory=ROOT/'frontend',html=True))
        import uvicorn
        listener=socket.socket();listener.bind(('127.0.0.1',0));self.port=listener.getsockname()[1]
        self.server=uvicorn.Server(uvicorn.Config(app,log_level='error',access_log=False,lifespan='off'))
        self.worker=threading.Thread(target=self.server.run,kwargs={'sockets':[listener]},daemon=True);self.worker.start()
        def stop():
            self.server.should_exit=True;self.worker.join(10);listener.close();assert not self.worker.is_alive()
        self.addCleanup(stop)
        for _ in range(100):
            if self.server.started:break
            time.sleep(.025)
        assert self.server.started
        self.base=f'http://127.0.0.1:{self.port}'
        self.client=httpx.Client(base_url=self.base+'/api',cookies={'lumiere_session':'cookie-13'},trust_env=False,timeout=30)
        self.addCleanup(self.client.close)

    def snapshot_usage(self):
        with self.factory() as db:return db.execute(sa.text('SELECT md5(to_jsonb(t)::text) FROM atelier_ai_usage t ORDER BY id')).scalars().all()

    def save_form(self,form):
        with self.factory() as db:
            saved=design_intent.read(db,13,'cookie-13')
            return design_intent.write(db,13,'cookie-13',IntentWrite(brief=form,expected_revision=saved['revision'],session_binding=saved['session_binding']))

    def legacy_content(self,index):
        saved=self.save_form(CASES[index])
        with self.factory() as db:return persistence.create(db,db.get(models.User,13),'cookie-13',GenerateRequest(expected_revision=saved['revision'],session_binding=saved['session_binding']),'old-content-'+str(index),factory=self.factory,acceptance=True)

    def action(self):
        reply=self.client.get('/atelier/v1/capabilities');self.assertEqual(reply.status_code,200,reply.text)
        return reply.json().get('local_acceptance',{}).get('action')

    def confirmation(self):
        action=self.action();self.assertIsNotNone(action)
        r=self.client.post('/atelier/v1/local-acceptance/confirm',json={'accepted_previous_run_id':action['previous_run_id']})
        self.assertEqual(r.status_code,200,r.text);return action,r.json()['confirmation']

    def perform(self,key=None):
        action,token=self.confirmation();op=action['operation'];body=None
        if op=='content_generate':
            current=self.client.get('/atelier/design-brief').json()
            path='/atelier/v1/designs';body={'expected_revision':current['revision'],'session_binding':current['session_binding']}
        elif op=='image_generate':path=f"/atelier/v1/designs/{action['design_id']}/images";body={'parent_content_run_id':action['parent_run_id']}
        else:path=f"/atelier/v1/runs/{action['parent_run_id']}/regenerate"
        headers={'Idempotency-Key':key or uuid4().hex,'X-Atelier-Confirmation':token}
        r=self.client.post(path,**({'json':body} if body else {}),headers=headers)
        return r,(path,body,headers)

    def test_http_full_nine_ordered_operations_history_holds_and_close(self):
        new=[]
        for step in range(9):
            if step%2==0 and step<8:self.save_form(self.forms[step//2])
            before=self.retrieval.call_count
            r,args=self.perform();self.assertEqual(r.status_code,202,r.text);new.append(r.json()['run'])
            if step==8:self.assertEqual(self.retrieval.call_count,before)
            # Same exact key is observation only, never a second provider POST.
            calls=len(self.posts);path,body,headers=args
            duplicate=self.client.post(path,**({'json':body} if body else {}),headers=headers)
            self.assertEqual(duplicate.status_code,202,duplicate.text);self.assertEqual(len(self.posts),calls)
            self.next()
        self.assertIsNone(self.action())
        self.assertEqual([p[0] for p in self.posts[self.old_post_count:]].count('groq'),4)
        self.assertEqual([p[0] for p in self.posts[self.old_post_count:]].count('cloudflare'),5)
        with self.factory() as db:
            rows=db.scalars(sa.select(Usage)).all();self.assertEqual(len(rows),19)
            self.assertEqual(sum(u.reservation_units.get('neurons',0) for u in rows if u.reservation_settled_at is None),600)
            old=db.execute(sa.text("SELECT md5(to_jsonb(t)::text) FROM atelier_ai_usage t WHERE usage_details->'acceptance'->'scope'->>'campaign_id' != :id ORDER BY id"),{'id':self.c.campaign_id}).scalars().all()
            self.assertEqual(old,self.old_snapshot)
            last=db.get(Run,UUID(new[-1]['id']));parent=db.get(Run,UUID(new[1]['id']))
            self.assertEqual(last.parent_run_id,parent.id);self.assertEqual(last.validated_prompt,parent.validated_prompt)
        close=self.client.post('/atelier/v1/local-acceptance/close');self.assertEqual(close.status_code,200,close.text)
        self.assertTrue((self.campaign_dir/'CLOSED').exists());self.assertIsNone(self.action())

    def test_auth_expiry_revocation_missing_campaign_and_client_flags_fail_closed(self):
        calls=len(self.posts)
        with self.factory.begin() as db:db.add(models.UserSession(user_id=13,token_hash=session_hash('cookie-13-other'),expires_at=self.now+timedelta(days=1)))
        for cookie in ('cookie-2','cookie-13-other','missing'):
            r=self.client.get('/atelier/v1/capabilities',headers={'Cookie':'lumiere_session='+cookie})
            if r.status_code==200:self.assertFalse(r.json()['content_enabled'])
            r=self.client.post('/atelier/v1/local-acceptance/confirm',json={},headers={'Cookie':'lumiere_session='+cookie})
            self.assertIn(r.status_code,(401,403,503));self.assertIn('no-store',r.headers.get('cache-control',''))
        for env in ({PREFIX+'REVOKED':'true'},{PREFIX+'POLICY':'{}'},{PREFIX+'SHA256':'0'*64},{'LUMIERE_ATELIER_RECOVERY_ENABLED':'false'},{'LUMIERE_ATELIER_DISPATCH_SECRET':''}):
            with patch.dict(os.environ,env):self.assertIsNone(self.action())
        expired=self.c.model_copy(update={'valid_until':self.now-timedelta(seconds=1)});self.install(expired);self.assertIsNone(self.action());self.install(self.c)
        r=self.client.post('/atelier/v1/designs',json={'expected_revision':1,'session_binding':'0'*64,'acceptance':True,'owner_id':13},headers={'Idempotency-Key':'spoof'})
        self.assertEqual(r.status_code,422);self.assertNotIn('SYNTHETIC-PROVIDER',r.text)
        self.assertEqual(len(self.posts),calls)
        with patch.object(browser,'directory',side_effect=browser.ImageError('storage_root_permissions')):
            self.assertIsNone(self.action())

    def test_changed_brief_confirmation_tampering_lineage_and_order_rejected(self):
        action,token=self.confirmation();saved=self.save_form({**self.forms[0],'notes':'Different operator request'})
        r=self.client.post('/atelier/v1/designs',json={'expected_revision':saved['revision'],'session_binding':saved['session_binding']},headers={'Idempotency-Key':'changed','X-Atelier-Confirmation':token})
        self.assertEqual(r.status_code,409,r.text);self.assertEqual(len(self.posts),self.old_post_count)
        self.save_form(self.forms[0]);a,token=self.confirmation();obj=json.loads(token);obj['body']['step']=2
        saved=self.client.get('/atelier/design-brief').json()
        r=self.client.post('/atelier/v1/designs',json={'expected_revision':saved['revision'],'session_binding':saved['session_binding']},headers={'Idempotency-Key':'tampered','X-Atelier-Confirmation':json.dumps(obj)})
        self.assertEqual(r.status_code,409,r.text)
        r=self.client.post('/atelier/v1/runs/'+self.historical[0]['run']['id']+'/regenerate',headers={'Idempotency-Key':'old-ring','X-Atelier-Confirmation':token})
        self.assertEqual(r.status_code,409,r.text);self.assertEqual(len(self.posts),self.old_post_count)

    def test_failure_unknown_permanent_stop_and_old_image_preservation(self):
        self.invalid_semantics=True;r,_=self.perform();self.assertEqual(r.status_code,503,r.text)
        self.assertTrue((self.campaign_dir/'CLOSED').exists());self.next();self.assertIsNone(self.action())
        self.invalid_semantics=False
        for image in self.historical:
            r=self.client.get('/atelier/v1/runs/'+image['run']['id']+'/image');self.assertEqual(r.status_code,200)
        self.assertEqual(len(self.posts)-self.old_post_count,1)

    def test_provider_rejection_stops_without_retry_or_old_hold_release(self):
        self.provider_status=429;r,_=self.perform();self.assertEqual(r.status_code,503,r.text)
        self.assertTrue((self.campaign_dir/'CLOSED').exists());self.assertIsNone(self.action())
        self.assertEqual(len(self.posts)-self.old_post_count,1)
        with self.factory() as db:
            historical=db.scalars(sa.select(Usage).where(Usage.provider=='cloudflare')).all()
            self.assertEqual(sum(u.reservation_units['neurons'] for u in historical if u.reservation_settled_at is None),300)

    def test_cumulative_fixed_trailing_rate_concurrency_and_one_use_claim(self):
        from app.services.atelier_local_acceptance import provider_policy
        p=provider_policy('groq');image=provider_policy('cloudflare')
        with self.factory() as db:
            admission.check_capacity(db,p,13,self.clock);admission.check_image_capacity(db,image,13,self.clock)
            low=image.model_copy(update={k:getattr(image,k).model_copy(update={'calls':5,'neurons':__import__('decimal').Decimal(300)}) for k in ('global_budget','provider_budget','account_budget','short_window_budget','long_window_budget')})
            for edge in (self.clock,self.clock+timedelta(days=2)):
                with self.assertRaises(Exception):admission.check_image_capacity(db,low,13,edge)
        a,token=self.confirmation();saved=self.client.get('/atelier/design-brief').json()
        requirements={'intent':self.c.browser_briefs[0].intent,'intent_revision':saved['revision'],'strategy':'hybrid','variation':0}
        values=self.race(lambda i:admission.reserve(self.factory,p,13,'race-'+str(i),saved['revision'],requirements,'hybrid',0,confirmation=token))
        good=[v for v in values if isinstance(v,dict)];self.assertEqual(len(good),1)
        signed=ledger.bind_input(self.factory,good[0],{'synthetic':'fixture'})
        values=self.race(lambda i:ledger.claim(self.factory,signed,100,p));self.assertEqual(sum(isinstance(v,dict) for v in values),1)
        self.clock+=timedelta(seconds=181)
        with patch.object(ledger,'func',NS(clock_timestamp=lambda:sa.literal(self.clock))):
            self.assertEqual(ledger.recover(self.factory,25,time_budget_seconds=5),1)
        browser.stop_failed(self.factory);self.assertTrue((self.campaign_dir/'CLOSED').exists());self.assertIsNone(self.action())
        self.assertIsNone(self.usage(good[0]).reservation_settled_at)

    def test_real_isolated_browser_buttons_cross_real_backend_and_preparation(self):
        asyncio.run(self.browser_flow())

    async def browser_flow(self):
        import sys
        sys.path.insert(0,str(ROOT/'.local-tmp/browser-python'))
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            b=await pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
            try:
                ctx=await b.new_context();await ctx.add_cookies([{'name':'lumiere_session','value':'cookie-13','url':self.base}])
                await ctx.route('**/*',lambda route:route.continue_() if route.request.url.startswith(self.base+'/') else route.abort())
                page=await ctx.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                page.on('dialog',lambda d:d.accept()) # Synthetic operator acknowledgment ONLY.
                phase='load'
                try:
                    await page.goto(self.base+'/isolated');await page.wait_for_function('window.ready===true')
                    phase='prepare'
                    await page.get_by_text('Xác nhận brief cho UAT',exact=True).click()
                    await page.wait_for_function("document.querySelector('.atelier-local-uat pre').textContent.includes('Operator authored SYNTHETIC')")
                    calls=len(self.posts);phase='content'
                    await page.locator('[data-exclusive-create]').click()
                    await page.wait_for_function("document.querySelector('[data-exclusive-status]').textContent.includes('hoàn thành nội dung')")
                    self.assertEqual(len(self.posts)-calls,1)
                    self.next();phase='reload'
                    await page.reload();await page.wait_for_function('window.ready===true')
                    phase='image';await page.locator('[data-exclusive-save]').click()
                    await page.wait_for_function("document.querySelector('.design-photo img')?.naturalWidth>0")
                    self.assertEqual(len(self.posts)-calls,2)
                    await page.wait_for_function("[...document.querySelectorAll('button')].some(b=>b.textContent==='Dừng trải nghiệm AI'&&!b.hidden)")
                    async with page.expect_response(lambda r:r.url.endswith('/local-acceptance/close')) as closing:
                        await page.get_by_text('Dừng trải nghiệm AI',exact=True).click()
                    self.assertEqual((await closing.value).status,200)
                    self.assertTrue((self.campaign_dir/'CLOSED').exists())
                    self.assertEqual(errors,[])
                except Exception:
                    print(json.dumps({'phase':phase,'page_errors':errors,'body':(await page.locator('body').inner_text())[-3500:]},ensure_ascii=False));raise
                await ctx.close()
            finally:await b.close()
