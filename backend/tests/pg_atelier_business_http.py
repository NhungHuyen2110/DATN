"""Isolated authenticated HTTP/browser E2E. Real cookies/routers, synthetic data.

The server uses explicit test database wiring, with no dependency_overrides and
no mocked HTTP responses. This is not actual serving or payment settlement.
"""
import asyncio
import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import importlib
import io
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
from unittest.mock import patch

import httpx
import sqlalchemy as sa
from pg_atelier_custom_orders import CustomOrderPG, models
from app.services import atelier_pricing as pricing, atelier_review as review

ROOT=Path(__file__).resolve().parents[2]


class BusinessHTTP(CustomOrderPG):
    def setUp(self):
        CustomOrderPG.setUp(self)
        self.policy_data.update(shipping_vnd='30000',fulfillment_enabled=True,
            fulfillment_evidence='SYNTHETIC ISOLATED FULFILLMENT; NOT MANUFACTURING CAPACITY')
        env=patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY':json.dumps(self.policy_data),
            'COOKIE_SECURE':'false','LUMIERE_ATELIER_PRICING_POLICY':'',
            'LUMIERE_ATELIER_PERSISTENT_GENERATION_ENABLED':'false',
            'LUMIERE_ATELIER_IMAGE_GENERATION_ENABLED':'false',
            'LUMIERE_ATELIER_PERSISTENT_DISPATCH_ENABLED':'false'})
        env.start();self.addCleanup(env.stop)
        p=patch.object(pricing,'load_policy',return_value=None);p.start();self.addCleanup(p.stop)
        from app.core.security import hash_password
        self.password='Isolated-business-test-123!'
        hashed=hash_password(self.password)
        with self.factory.begin() as db:
            db.add(models.Role(id=3,name='staff'));db.flush()
            db.add(models.User(id=4,role_id=3,full_name='ISOLATED Staff',email='test4@example.com',password_hash=hashed,is_active=True))
            for ident in (1,2,3):
                user=db.get(models.User,ident);user.password_hash=hashed;user.email=f'test{ident}@example.com'
        from fastapi import FastAPI
        from fastapi.staticfiles import StaticFiles
        from fastapi.responses import HTMLResponse
        from app.core import database
        app=FastAPI()
        # get_db is the original generator, resolving this test-only SessionLocal.
        p=patch.object(database,'SessionLocal',self.factory);p.start();self.addCleanup(p.stop)
        modules=['auth','atelier_persistence','atelier_review','atelier_orders','atelier_research',
            'customer_atelier_chat','orders','payments','cart','catalog','customer_content','loyalty',
            'design_intent','atelier_recommendation']
        for name in modules:
            module=importlib.import_module('app.routers.'+name)
            if hasattr(module,'SessionLocal'):
                p=patch.object(module,'SessionLocal',self.factory);p.start();self.addCleanup(p.stop)
            app.include_router(module.router,prefix='/api')
        assert not app.dependency_overrides
        @app.get('/isolated/designs',response_class=HTMLResponse)
        def customer_page():
            return '''<div id="root"></div><script type="module">
            import {mountDesigns} from '/assets/js/customer-designs.js';
            window.LUMIERE_API={base:location.origin+'/api',me:async()=>{const r=await fetch('/api/auth/me');return r.json()}};
            const user=await window.LUMIERE_API.me();const view=mountDesigns(document.querySelector('#root'),user.id);
            addEventListener('hashchange',()=>view.render());view.render();</script>'''
        @app.get('/isolated/review',response_class=HTMLResponse)
        def admin_page():
            return '''<div id="root"></div><script type="module">
            import {mountAdminDesigns} from '/assets/js/admin-designs.js';
            window.LUMIERE_API={base:location.origin+'/api',me:async()=>{const r=await fetch('/api/auth/me');return r.json()}};
            mountAdminDesigns(document.querySelector('#root'));</script>'''
        app.mount('/',StaticFiles(directory=ROOT/'frontend',html=True))
        import uvicorn
        listener=socket.socket();listener.bind(('127.0.0.1',0));self.port=listener.getsockname()[1]
        self.server=uvicorn.Server(uvicorn.Config(app,log_level='critical',access_log=False,lifespan='off'))
        worker=threading.Thread(target=self.server.run,kwargs={'sockets':[listener]},daemon=True);worker.start()
        def stop():
            self.server.should_exit=True;worker.join(timeout=10);listener.close()
            assert not worker.is_alive(),'Isolated HTTP server must stop before schema cleanup'
        self.addCleanup(stop)
        for _ in range(100):
            if self.server.started:break
            time.sleep(.025)
        assert self.server.started
        self.base=f'http://127.0.0.1:{self.port}'
        self.clients={}
        for ident in (1,2,3,4):
            client=httpx.Client(base_url=self.base+'/api',trust_env=False,timeout=15)
            self.addCleanup(client.close)
            response=client.post('/auth/login',json={'email':f'test{ident}@example.com','password':self.password})
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(response.json()['user']['id'],ident)
            self.clients[ident]=client
        self.customer,self.other,self.admin_client,self.staff=[self.clients[i] for i in (1,2,3,4)]
        self.path=f'/atelier/v1/designs/{self.design}'

    def call(self,client,method,path,body=None,status=200):
        response=client.request(method,path,**({'json':body} if body is not None else {}))
        self.assertEqual(response.status_code,status,response.text[:1000])
        if path.startswith(('/atelier/','/admin/atelier/','/orders','/staff/orders')):
            self.assertIn('no-store',response.headers.get('cache-control',''))
        return response

    def submit_http(self):
        self.call(self.customer,'POST',self.path+'/save',{})
        estimate=self.call(self.customer,'POST',self.path+'/estimate',{}).json()
        self.assertEqual(estimate['status'],'pricing_unavailable');self.assertIsNone(estimate['total_vnd'])
        data=self.call(self.customer,'GET',self.path).json()['design']
        body=dict(expected_submission_revision=data['submission_revision'],
            selected_generation_id=data['selected_generation_id'],pricing_sha256=estimate['sha256'])
        result=self.call(self.customer,'POST',self.path+'/submit',body).json()
        return result,body

    def approve_http(self,revision=1):
        body=dict(submission_revision=revision,decision='approved',note='ISOLATED MANUAL QUOTE ONLY',official_price_vnd='1200000')
        return self.call(self.admin_client,'POST',f'/admin/atelier/designs/{self.design}/review',body).json()

    def purchase_body(self,method='cod'):
        q=self.call(self.customer,'GET',self.path+'/checkout').json()
        self.assertEqual(Decimal(q['total_vnd']),Decimal('1230000'))
        return dict(recipient_name='ISOLATED Customer',phone='0912345678',address='ISOLATED address only',
            payment_method=method,expected_submission_revision=q['submission_revision'],
            official_quote_sha256=q['official_quote_sha256'],expected_total_vnd=q['total_vnd'].split('.')[0],policy_sha256=q['policy_sha256'])

    def test_http_revoked_policy_blocks_new_work_preserves_owner_reads_and_unpaid_cancel(self):
        self.submit_http();self.approve_http()
        order=self.call(self.customer,'POST',self.path+'/orders',self.purchase_body(),status=201).json()
        ident=order['id']
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED':'true'}):
            self.call(self.customer,'GET',self.path+'/checkout',status=503)
            self.call(self.staff,'PATCH',f'/staff/orders/{ident}/status',{'status':'confirmed'},status=409)
            self.call(self.customer,'PATCH',f'/staff/orders/{ident}/status',{'status':'confirmed'},status=403)
            detail=self.call(self.customer,'GET',f'/orders/{ident}').json()
            self.assertEqual(detail['status'],'pending');self.assertEqual(detail['payment_status'],'unpaid')
            self.call(self.other,'GET',f'/orders/{ident}',status=404)
            self.call(self.staff,'PATCH',f'/staff/orders/{ident}/status',{'status':'cancelled'})
        self.assertEqual(self.order(ident).status,'cancelled')

    def test_http_custom_sepay_revocation_hides_qr_blocks_renewal_and_preserves_reads(self):
        self.submit_http();self.approve_http()
        order=self.call(self.customer,'POST',self.path+'/orders',self.purchase_body('sepay'),status=201).json()
        path=f'/orders/{order["id"]}/payments/sepay'
        session=self.call(self.customer,'GET',path).json()
        self.assertIsNotNone(session['qr_url'])
        with self.factory.begin() as db:
            payment=db.scalar(sa.select(models.PaymentTransaction).where(models.PaymentTransaction.order_id==order['id']))
            payment.status='failed'
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED':'true'}):
            self.call(self.customer,'POST',path+'/retry',status=409)
            paused=self.call(self.customer,'GET',path).json()
            self.assertIsNone(paused['qr_url']);self.assertFalse(paused['can_retry'])
            self.assertEqual(paused['transaction']['reference'],session['transaction']['reference'])
            self.call(self.other,'GET',path,status=404)
        self.assertEqual(self.order(order['id']).payment_status,'unpaid')

    def test_http_customer_admin_staff_manual_quote_cod_lifecycle(self):
        history=self.call(self.customer,'GET','/atelier/v1/designs').json()
        self.assertIn(str(self.design),[d['id'] for d in history['designs']])
        self.call(self.other,'GET',self.path,status=404)
        self.call(self.staff,'GET',f'/admin/atelier/designs/{self.design}',status=403)
        selected=self.call(self.customer,'POST',self.path+'/selected-image',{'run_id':str(self.second)}).json()
        self.image=self.second
        feedback_path=f'/atelier/v1/runs/{self.image}/feedback'
        first=self.call(self.customer,'POST',feedback_path,{'rating':4,'comment':'ISOLATED fixture rating'}).json()
        self.assertEqual(first,self.call(self.customer,'POST',feedback_path,{'rating':4,'comment':'ISOLATED fixture rating'}).json())
        self.call(self.customer,'POST',feedback_path,{'rating':5,'comment':'overwrite'},status=409)
        self.call(self.other,'POST',feedback_path,{'rating':4},status=404)
        submitted,body=self.submit_http()
        self.assertEqual(submitted,self.call(self.customer,'POST',self.path+'/submit',body).json())
        review_path=f'/admin/atelier/designs/{self.design}/review'
        self.call(self.staff,'POST',review_path,dict(submission_revision=1,decision='rejected',note='ISOLATED'),status=403)
        rejected=dict(submission_revision=1,decision='rejected',note='ISOLATED verify manufacturing')
        self.call(self.admin_client,'POST',review_path,rejected)
        self.assertEqual(self.call(self.customer,'POST',self.path+'/submit',body).json()['status'],'rejected')
        body['expected_submission_revision']=1
        self.call(self.customer,'POST',self.path+'/submit',body)
        self.call(self.admin_client,'POST',review_path,rejected,status=409)
        for value in ('-1','0','1.5'):
            self.call(self.admin_client,'POST',review_path,dict(submission_revision=2,decision='approved',note='ISOLATED',official_price_vnd=value),status=422)
        self.approve_http(2)
        self.call(self.admin_client,'POST',review_path,dict(submission_revision=2,decision='approved',note='ISOLATED MANUAL QUOTE ONLY',official_price_vnd='1200001'),status=409)
        detail=self.call(self.customer,'GET',self.path).json()['design']
        self.assertIsNone(detail['estimated_price_vnd']);self.assertEqual(Decimal(detail['confirmed_price_vnd']),Decimal('1200000'))
        self.assertEqual(len(detail['submission_history']),1)
        self.assertEqual(detail['submission_snapshot']['selected_generation_id'],str(self.image))
        purchase=self.purchase_body()
        self.call(self.other,'GET',self.path+'/checkout',status=404)
        self.call(self.customer,'POST',self.path+'/orders',{**purchase,'expected_total_vnd':'1'},status=409)
        barrier=threading.Barrier(2)
        def buy(_):
            barrier.wait();return self.customer.post(self.path+'/orders',json=purchase)
        with ThreadPoolExecutor(2) as pool:responses=list(pool.map(buy,(0,1)))
        self.assertEqual([r.status_code for r in responses],[201,201])
        order=responses[0].json();self.assertEqual(order,responses[1].json())
        self.assertEqual(order['source'],'custom');self.assertEqual(len(order['items']),1)
        self.assertEqual(order['items'][0]['quantity'],1);self.assertIsNone(order['items'][0]['product_id'])
        self.assertEqual(order['payment_status'],'unpaid')
        ident=order['id']
        self.call(self.other,'GET',f'/orders/{ident}',status=404)
        self.call(self.staff,'GET',f'/staff/orders/{ident}')
        self.call(self.customer,'PATCH',f'/staff/orders/{ident}/status',{'status':'confirmed'},status=403)
        self.call(self.staff,'PATCH',f'/staff/orders/{ident}/status',{'status':'delivered'},status=409)
        for state in ('confirmed','packing','shipping','delivered'):
            self.call(self.staff,'PATCH',f'/staff/orders/{ident}/status',{'status':state})
        # Internal, synthetic collection receipt, never an external payment.
        receipt={'collection_reference':'ISOLATED-COD-RECEIPT'}
        paid=self.call(self.staff,'POST',f'/staff/orders/{ident}/cod/confirm',receipt).json()
        self.assertEqual(paid,self.call(self.staff,'POST',f'/staff/orders/{ident}/cod/confirm',receipt).json())
        self.call(self.admin_client,'PATCH',f'/admin/orders/{ident}/status',{'status':'cancelled'},status=409)
        track=self.call(self.customer,'POST','/customer/ai/atelier/query',{'query':f'Đơn {order["code"]} đã thanh toán chưa?'}).json()
        self.assertEqual(len(track['data']['orders']),1)
        private=self.call(self.other,'POST','/customer/ai/atelier/query',{'query':f'Đơn {order["code"]}','conversation_id':track['conversation_id']}).json()
        self.assertEqual(private['data']['orders'],[])
        with self.factory() as db:
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.Order)),1)
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(models.LoyaltyAccount)),0)

    def test_http_sepay_initiation_unpaid_owner_and_unknown_fail_closed(self):
        self.submit_http();self.approve_http()
        order=self.call(self.customer,'POST',self.path+'/orders',self.purchase_body('sepay'),status=201).json();ident=order['id']
        path=f'/orders/{ident}/payments/sepay'
        session=self.call(self.customer,'GET',path).json()
        self.assertTrue(session.get('transfer_content'));self.assertEqual(session['payment_status'],'unpaid')
        self.call(self.other,'GET',path,status=404)
        self.assertEqual(self.call(self.customer,'GET',f'/orders/{ident}').json()['payment_status'],'unpaid')
        with self.factory.begin() as db:
            payment=db.scalar(sa.select(models.PaymentTransaction).where(models.PaymentTransaction.order_id==ident))
            payment.review_required=True  # Explicit isolated uncertainty fixture, not a provider receipt.
        self.call(self.admin_client,'PATCH',f'/admin/orders/{ident}/status',{'status':'cancelled'},status=409)
        self.assertEqual(self.call(self.customer,'GET',f'/orders/{ident}').json()['payment_status'],'unpaid')

    def test_http_legacy_cart_wishlist_quickadd_cod_stock_and_catalog_recommendation(self):
        self.seed_catalog()
        product=self.call(self.customer,'GET','/products/1').json()
        self.assertEqual(product['id'],1)
        self.call(self.customer,'POST','/wishlist/items',{'product_id':1})
        self.call(self.customer,'POST','/wishlist/items',{'product_id':1})
        self.assertEqual(self.call(self.other,'GET','/wishlist').json()['total'],0)
        self.call(self.customer,'POST','/cart/items',{'product_id':1,'quantity':1})
        cart=self.call(self.customer,'GET','/cart').json();self.assertEqual(cart['total_quantity'],1)
        self.assertEqual(self.call(self.other,'GET','/cart').json()['total_quantity'],0)
        request=dict(recipient_name='ISOLATED Customer',phone='0912345678',address='ISOLATED address',payment_method='cod',cart_item_ids=[cart['items'][0]['id']])
        order=self.call(self.customer,'POST','/orders',request,status=201).json()
        self.assertEqual(order['source'],'catalog')
        self.assertEqual(self.call(self.customer,'GET','/cart').json()['total_quantity'],0)
        self.assertEqual(self.call(self.customer,'GET','/products/1').json()['stock'],4)
        self.call(self.admin_client,'PATCH',f'/admin/orders/{order["id"]}/status',{'status':'cancelled'})
        self.assertEqual(self.call(self.customer,'GET','/products/1').json()['stock'],5)
        # Content ranking uses real isolated catalog rows, no provider or remote signals.
        from app.services.design_intent import binding
        token=self.customer.cookies.get('lumiere_session')
        # A ring-shape constraint in the design fixture has no verified catalog
        # evidence, so it correctly returns no candidates. Use a separate,
        # taxonomy-only catalog brief through the real intent API.
        current=self.call(self.customer,'PUT','/atelier/design-brief',{
            'expected_revision':1,'session_binding':binding(token),'brief':{'category':str(product['category']['id'])}}).json()
        body=dict(expected_revision=current['revision'],session_binding=binding(token),components=['content'])
        result=self.call(self.customer,'POST','/atelier/recommendations',body).json()
        self.assertTrue(result['business_revalidated']);self.assertFalse(result['constraints_relaxed'])
        for row in result['items']:
            p=self.call(self.customer,'GET',f'/products/{row["product_id"]}').json()
            self.assertEqual(row['product']['stock'],p['stock'])
            self.assertEqual(Decimal(str(row['product']['price_vnd'])),Decimal(str(p['price_vnd'])))
        self.assertGreater(result['returned'],0)

    def test_http_research_fresh_hmac_formula_and_human_assessment_scope(self):
        with self.factory.begin() as db:
            db.get(models.Category,1).name='=ISOLATED_FORMULA'
        path='/admin/atelier/research/export.csv'
        self.call(self.customer,'GET',path,status=403)
        self.call(self.staff,'GET',path,status=403)
        first=self.call(self.admin_client,'GET',path)
        second=self.call(self.admin_client,'GET',path)
        rows=list(csv.DictReader(io.StringIO(first.content.decode('utf-8-sig'))))
        again=list(csv.DictReader(io.StringIO(second.content.decode('utf-8-sig'))))
        self.assertEqual(len(rows),2)
        self.assertNotEqual(rows[0]['run_id'],again[0]['run_id'])
        self.assertEqual(rows[0]['category'],"'=ISOLATED_FORMULA")
        self.assertNotIn(str(self.design),first.text)
        for forbidden in ('password_hash','image_path','validated_prompt','test1@example.com','feedback_comment'):
            self.assertNotIn(forbidden,list(rows[0]))
        for row in rows:
            self.assertEqual(row['human_attribute_adherence_status'],'not_evaluated')

    def test_browser_customer_manual_quote_admin_and_custom_checkout(self):
        asyncio.run(self.browser_flow())

    def test_browser_legacy_quick_add_uses_authenticated_catalog_cart(self):
        self.seed_catalog()
        async def exercise():
            sys.path.insert(0,str(ROOT/'.local-tmp/browser-python'))
            from playwright.async_api import async_playwright
            async with async_playwright() as pw:
                b=await pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
                try:
                    context=await b.new_context()
                    await context.add_cookies([{'name':'lumiere_session','value':self.customer.cookies.get('lumiere_session'),'url':self.base}])
                    await context.add_init_script("window.LUMIERE_API_BASE=location.origin+'/api';window.LUMIERE_AI_BASE=location.origin+'/blocked-ai';")
                    async def guard(route):
                        if route.request.url.startswith(self.base+'/'):await route.continue_()
                        else:await route.abort()
                    await context.route('**/*',guard)
                    page=await context.new_page()
                    await page.goto(self.base+'/pages/products.html')
                    button=page.locator('[data-quick-add="1"]');await button.wait_for()
                    await page.locator('.catalog-picture').first.hover()
                    async with page.expect_response(lambda r:r.url.endswith('/api/cart/items') and r.request.method=='POST') as response:
                        await button.click()
                    self.assertEqual((await response.value).status,200)
                    cart=self.call(self.customer,'GET','/cart').json()
                    self.assertEqual(cart['total_quantity'],1)
                    self.assertEqual(cart['items'][0]['product']['id'],1)
                    self.assertEqual(self.call(self.customer,'GET','/products/1').json()['stock'],5)
                finally:await b.close()
        asyncio.run(exercise())

    def test_browser_custom_sepay_revoked_policy_hides_transfer_and_retry(self):
        self.submit_http();self.approve_http()
        order=self.call(self.customer,'POST',self.path+'/orders',self.purchase_body('sepay'),status=201).json()
        async def exercise():
            sys.path.insert(0,str(ROOT/'.local-tmp/browser-python'))
            from playwright.async_api import async_playwright
            async with async_playwright() as pw:
                browser=await pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
                try:
                    context=await browser.new_context()
                    await context.add_cookies([{'name':'lumiere_session','value':self.customer.cookies.get('lumiere_session'),'url':self.base}])
                    await context.add_init_script("window.LUMIERE_API_BASE=location.origin+'/api';window.LUMIERE_AI_BASE=location.origin+'/blocked-ai';")
                    async def guard(route):
                        if route.request.url.startswith(self.base+'/') and route.request.method in ('GET','HEAD'):
                            await route.continue_()
                        else:await route.abort()
                    await context.route('**/*',guard)
                    page=await context.new_page();errors=[]
                    page.on('pageerror',lambda error:errors.append(str(error)))
                    await page.goto(self.base+'/pages/payment.html?id='+str(order['id']))
                    await page.locator('#payment-panel[data-state="review"]').wait_for()
                    self.assertFalse(await page.locator('#payment-transfer').is_visible())
                    self.assertFalse(await page.locator('#payment-qr').is_visible())
                    self.assertFalse(await page.locator('#payment-retry').is_visible())
                    self.assertIn('không chuyển thêm tiền',await page.locator('#payment-message').inner_text())
                    self.assertEqual(errors,[])
                finally:await browser.close()
        with patch.dict(os.environ,{'LUMIERE_ATELIER_CUSTOM_ORDER_POLICY_REVOKED':'true'}):
            asyncio.run(exercise())
        self.assertEqual(self.order(order['id']).payment_status,'unpaid')

    def test_browser_history_can_select_an_older_design_image_before_quote(self):
        async def exercise():
            sys.path.insert(0,str(ROOT/'.local-tmp/browser-python'))
            from playwright.async_api import async_playwright
            async with async_playwright() as pw:
                b=await pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
                try:
                    context=await b.new_context()
                    await context.add_cookies([{'name':'lumiere_session','value':self.customer.cookies.get('lumiere_session'),'url':self.base}])
                    page=await context.new_page()
                    await page.goto(self.base+'/isolated/designs#designs/'+str(self.design))
                    await page.locator('.design-photo').first.wait_for()
                    self.assertEqual(await page.get_by_role('button',name='Chọn ảnh này',exact=True).count(),1,
                        'Account history must permit selecting the other successful image before freezing the quote')
                    await page.get_by_role('button',name='Chọn ảnh này',exact=True).click()
                    await page.locator('.design-photo').filter(has_text='Phiên bản 3').get_by_role('button',name='Ảnh đang chọn',exact=True).wait_for()
                    with self.factory() as db:
                        self.assertEqual(db.get(models.AtelierDesign,self.design).selected_generation_id,self.second)
                    await page.get_by_role('button',name='Tính giá dự kiến',exact=True).click()
                    await page.wait_for_function("document.querySelectorAll('.design-photo button').length===2 && [...document.querySelectorAll('.design-photo button')].every(x=>x.disabled)")
                finally:await b.close()
        asyncio.run(exercise())

    async def browser_flow(self):
        sys.path.insert(0,str(ROOT/'.local-tmp/browser-python'))
        from playwright.async_api import async_playwright
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
            try:
                contexts=[];errors=[]
                async def page_for(ident):
                    context=await browser.new_context();contexts.append(context)
                    await context.add_cookies([{'name':'lumiere_session','value':self.clients[ident].cookies.get('lumiere_session'),'url':self.base,'httpOnly':True}])
                    async def guard(route):
                        if route.request.url.startswith(self.base+'/'):await route.continue_()
                        else:await route.abort()
                    await context.route('**/*',guard)
                    page=await context.new_page();page.on('pageerror',lambda e:errors.append(str(e)));return page
                customer=await page_for(1);admin=await page_for(3)
                await customer.goto(self.base+'/isolated/designs#designs/'+str(self.design))
                await customer.get_by_role('button',name='Lưu thiết kế',exact=True).click()
                await customer.get_by_text('Thiết kế đã được lưu trên tài khoản.',exact=True).wait_for()
                await customer.get_by_role('button',name='Tính giá dự kiến',exact=True).click()
                await customer.get_by_role('button',name='Gửi Admin duyệt',exact=True).wait_for(state='visible')
                await customer.get_by_role('button',name='Gửi Admin duyệt',exact=True).click()
                await customer.get_by_text('Chờ duyệt',exact=True).wait_for()
                await admin.goto(self.base+'/isolated/review#requests/'+str(self.design))
                await admin.get_by_label('Giá chính thức (VND)',exact=True).fill('1200000')
                await admin.get_by_label('Khả năng chế tác / lý do quyết định',exact=True).fill('ISOLATED browser manual quote only')
                await admin.get_by_role('button',name='Phê duyệt và xác nhận giá',exact=True).click()
                await admin.locator('.design-state').filter(has_text='Đã phê duyệt').wait_for()
                await customer.get_by_role('button',name='Tải lại trạng thái',exact=True).click()
                await customer.get_by_role('button',name='Đặt mua thiết kế',exact=True).click()
                dialog=customer.locator('dialog');await dialog.wait_for(state='visible')
                self.assertEqual(await dialog.locator('select option').evaluate_all('(xs)=>xs.map(x=>x.value)'),['cod','sepay'])
                await dialog.get_by_label('Người nhận',exact=True).fill('ISOLATED browser customer')
                await dialog.get_by_label('Số điện thoại',exact=True).fill('0912345678')
                await dialog.get_by_label('Địa chỉ giao hàng',exact=True).fill('ISOLATED browser address')
                await dialog.locator('input[type=checkbox]').check()
                await dialog.get_by_role('button',name='Xác nhận đặt mua',exact=True).click()
                await dialog.get_by_text('Chưa xác nhận',exact=False).wait_for()
                with self.factory() as db:
                    order=db.scalar(sa.select(models.Order));self.assertIsNotNone(order)
                    self.assertEqual(order.source,'custom');self.assertEqual(order.payment_status,'unpaid')
                    self.assertEqual(order.total_vnd,Decimal('1230000'))
                self.assertEqual(errors,[])
            finally:
                await browser.close()
