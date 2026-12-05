"""Actual browser modules; every URL intercepted, synthetic orders only."""
import asyncio
import json
from pathlib import Path
import sys
import unittest
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'.local-tmp/browser-python'))
from playwright.async_api import async_playwright


class CustomOrderUI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.pw=await async_playwright().start()
        self.browser=await self.pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
        self.page=await self.browser.new_page();self.calls=[];self.errors=[]
        self.page.set_default_timeout(8000)
        self.page.on('pageerror',lambda e:self.errors.append(str(e)))
        self.eligible=True;self.error=0;self.existing=False;self.hold=False;self.release=asyncio.Event()
        self.quote=dict(eligible=True,existing_order_id=None,official_price_vnd='100',shipping_vnd='10',total_vnd='110',
            currency='VND',payment_methods=['cod','vnpay','sepay'],submission_revision=1,official_quote_sha256='a'*64,policy_sha256='b'*64)
        self.order=dict(id=42,code='SYNTHETIC-42',source='custom',custom_design_id='design1',
            custom_quote={'amount_vnd':'100','submission_revision':1},recipient_name='Synthetic',phone='0912345678',address='Synthetic address',
            status='pending',payment_status='unpaid',payment_method='cod',created_at='2026-12-03T00:00:00Z',subtotal_vnd='100',shipping_vnd='10',
            discount_vnd='0',points_discount_vnd='0',redeemed_points=0,earned_points=0,total_vnd='110',
            items=[dict(source='custom',product_id=None,sku=None,custom_reference='ATELIER:design1',product_name='Synthetic design',quantity=1,unit_price_vnd='100',line_total_vnd='100')])
        await self.page.route('**/*',self.route)

    async def asyncTearDown(self):
        self.release.set();await self.browser.close();await self.pw.stop();self.assertEqual(self.errors,[])

    async def route(self,route):
        req=route.request;path=urlsplit(req.url).path
        self.calls.append((req.method,path,req.post_data_json if req.post_data else None))
        async def data(value,status=200):await route.fulfill(status=status,content_type='application/json',body=json.dumps(value))
        if path=='/checkout-test':
            html=f'''<div id="root"></div><script type="module">import {{mountCheckout}} from '/atelier-checkout.js';
            import {{request,money}} from '/atelier-management.js';window.LUMIERE_API={{base:location.origin}};
            mountCheckout(document.querySelector('#root'),{{id:'design1',custom_order:{{eligible:{str(self.eligible).lower()}}}}},{{request,money,signal:new AbortController().signal}});</script>'''
            await route.fulfill(content_type='text/html; charset=utf-8',body=html);return
        if path=='/catalog-checkout-test':
            html='''<body data-page="checkout" data-area="shop" data-root="/"><div id="site-shell"></div><main id="page-root"><div id="page-content"></div></main><div id="site-footer"></div><div id="site-toast"></div>
            <script>window.LUMIERE_API_BASE=location.origin;window.LUMIERE_PRODUCTS=[{id:1,name:'Synthetic catalog',price:100,stock:5,image:''}];window.LUMIERE_LOAD_PRODUCTS=async()=>window.LUMIERE_PRODUCTS;
            sessionStorage.setItem('lumiere_checkout:synthetic',JSON.stringify({userId:1,epoch:localStorage.getItem('lumiere_checkout_epoch'),created:Date.now(),scope:{buy_now:{product_id:1,quantity:1}}}));</script><script src="/api.js?v=20261203payments1"></script><script src="/site.js?v=20261203payments1"></script></body>'''
            await route.fulfill(content_type='text/html; charset=utf-8',body=html);return
        if path=='/cache-test':
            await route.fulfill(content_type='text/html',body='''<script type="module">import '/atelier-management.js?v=20261203payments1';window.moduleReady=true;</script>''');return
        if path=='/widget-test':
            html='''<button id="open-chat-section">Chat</button><script>
            window.owner=1;window.LUMIERE_AI_BASE=location.origin+'/ai';window.LUMIERE_API={me:async()=>({id:window.owner,role:'customer'}),request:async(path,options)=>{const r=await fetch(path,{...options,credentials:'include',headers:{'Content-Type':'application/json'}});return r.json()}};</script><script src="/customer-ai.js"></script>'''
            await route.fulfill(content_type='text/html; charset=utf-8',body=html);return
        if path in ('/admin-test','/staff-test'):
            role='admin' if path=='/admin-test' else 'staff'
            html=f'''<div id="root"></div><script>window.LUMIERE_API={{request:async()=>({json.dumps(self.order)}),adminOrders:async()=>({{items:[{json.dumps(self.order)}],total:1}}),staffOrders:async()=>({{items:[{json.dumps(self.order)}],total:1}})}};</script>
            <script src="/backend-console.js"></script><script>LUMIERE_BACKEND_CONSOLE({{mount:document.querySelector('#root'),section:'orders',role:'{role}'}});</script>'''
            await route.fulfill(content_type='text/html; charset=utf-8',body=html);return
        if path=='/site-test':
            html='''<body data-page="order-detail" data-area="shop" data-root="/"><div id="site-shell"></div><main id="page-root"><div id="page-content"></div></main><div id="site-footer"></div><div id="site-toast"></div>
            <script>window.LUMIERE_API_BASE=location.origin;</script><script src="/api.js"></script><script src="/site.js"></script></body>'''
            await route.fulfill(content_type='text/html; charset=utf-8',body=html);return
        if path.endswith('.js'):
            file=ROOT/'frontend/assets/js'/Path(path).name
            if file.exists():await route.fulfill(content_type='text/javascript; charset=utf-8',body=file.read_text(encoding='utf-8'));return
        if path.endswith('/checkout'):
            if self.error:await data({},self.error)
            else:await data({**self.quote,'existing_order_id':42 if self.existing else None})
            return
        if path.endswith('/orders') and req.method=='POST':
            if self.hold:await self.release.wait()
            await data(self.order,self.error or 201);return
        if path=='/customer/ai/atelier/query':
            q=req.post_data_json['query'];await data(dict(handled='thiết kế' in q,answer='Giá chính thức: 100 VND. Chưa xác nhận thanh toán.',conversation_id='synthetic-scoped'));return
        if path=='/ai/chat':await data(dict(success=True,answer='Catalog advice preserved',products=[],conversation_id='catalog-conversation'));return
        if path=='/auth/me':await data(dict(id=1,role='customer',full_name='Synthetic'));return
        if path=='/cart':await data(dict(items=[],total_quantity=0,subtotal_vnd='0'));return
        if path=='/checkout/payment-methods':
            await data(dict(cod={'enabled':True},sepay={'enabled':True},vnpay={'enabled':True},shipping={'flat_fee_vnd':'30000','free_from_vnd':'2000000'}));return
        if path=='/wishlist':await data(dict(items=[]));return
        if path=='/orders/42':await data(self.order);return
        if path.endswith('/payments/vnpay'):
            await data({'payment_url':'https://payment.invalid/synthetic'});return
        await data({})

    async def open_checkout(self):
        await self.page.goto('https://custom.test/checkout-test')
        await self.page.get_by_role('button',name='Đặt mua thiết kế',exact=True).click()
        await self.page.get_by_role('heading',name='Xác nhận mua thiết kế').wait_for()

    async def fill(self):
        for name,value in [('recipient_name','Synthetic Customer'),('phone','0912345678'),('address','Synthetic address')]:
            await self.page.locator(f'[name={name}]').fill(value)
        await self.page.get_by_role('checkbox').check()

    async def test_unapproved_disabled_no_purchase_action(self):
        self.eligible=False;await self.page.goto('https://custom.test/checkout-test')
        self.assertEqual(await self.page.get_by_role('button',name='Đặt mua thiết kế').count(),0)
        self.assertEqual(sum('/checkout' in p for _,p,_ in self.calls if p!='/checkout-test'),0)

    async def test_official_totals_methods_confirmation_and_duplicate_click(self):
        await self.open_checkout();self.assertIn('110',await self.page.locator('dialog').inner_text())
        # Deliberately stale quote still advertises VNPay: the new UI filters it.
        self.assertEqual(await self.page.locator('select option').count(),2)
        self.assertEqual(await self.page.locator('option[value=vnpay]').count(),0)
        await self.fill();self.hold=True
        submit=self.page.get_by_role('button',name='Xác nhận đặt mua',exact=True)
        await submit.click();self.assertTrue(await submit.is_disabled())
        await self.page.locator('form').evaluate('(f)=>f.dispatchEvent(new Event("submit",{cancelable:true,bubbles:true}))')
        self.release.set();await self.page.get_by_text('Đã tạo đơn SYNTHETIC-42.',exact=False).wait_for()
        purchases=[b for m,p,b in self.calls if m=='POST' and p.endswith('/orders')]
        self.assertEqual(len(purchases),1);self.assertNotIn('price',purchases[0]);self.assertEqual(purchases[0]['expected_total_vnd'],'110')
        self.assertEqual(await self.page.locator('dialog a').get_attribute('href'),'/pages/order-detail.html?id=42')

    async def test_preview_disabled_error_and_existing_order(self):
        self.error=503;await self.page.goto('https://custom.test/checkout-test');await self.page.get_by_role('button',name='Đặt mua thiết kế').click()
        await self.page.get_by_text('Chức năng hiện chưa được bật',exact=False).wait_for()
        self.error=0;self.existing=True;await self.page.get_by_role('button',name='Đặt mua thiết kế').click()
        await self.page.get_by_role('link',name='Xem đơn hàng',exact=True).wait_for()
        self.assertEqual(sum(m=='POST' for m,_,_ in self.calls),0)

    async def test_conflict_stops_purchase_until_reload(self):
        await self.open_checkout();await self.fill();self.error=409
        await self.page.get_by_role('button',name='Xác nhận đặt mua').click()
        await self.page.get_by_text('Dữ liệu đã thay đổi',exact=False).wait_for()
        self.assertTrue(await self.page.get_by_role('button',name='Xác nhận đặt mua').is_disabled())

    async def test_sepay_link_uses_existing_payment_page_contract(self):
        self.order['payment_method']='sepay';await self.open_checkout();await self.fill()
        await self.page.locator('select').select_option('sepay');await self.page.get_by_role('button',name='Xác nhận đặt mua').click()
        await self.page.locator('dialog a').wait_for();self.assertEqual(await self.page.locator('dialog a').get_attribute('href'),'/pages/payment.html?id=42')

    async def test_customer_detail_custom_reference_quote_payment_no_catalog_link(self):
        await self.page.goto('https://custom.test/site-test?id=42')
        await self.page.get_by_text('Thiết kế riêng · ATELIER:design1',exact=True).wait_for()
        self.assertIn('Đơn thiết kế riêng',await self.page.locator('#page-content').inner_text())
        self.assertIn('Chưa thanh toán',await self.page.locator('#page-content').inner_text())
        self.assertEqual(sum('/loyalty' in path for _,path,_ in self.calls),0)

    async def test_historical_vnpay_pending_no_initiation_customer_staff_admin(self):
        self.order['payment_method']='vnpay'
        for source in ('catalog','custom'):
            self.order['source']=source
            await self.page.goto('https://custom.test/site-test?id=42')
            await self.page.get_by_text('Đơn VNPay trước đây chưa được xác nhận',exact=False).wait_for()
            self.assertEqual(await self.page.locator('#custom-vnpay').count(),0)
        for role in ('admin','staff'):
            await self.page.goto(f'https://custom.test/{role}-test')
            await self.page.locator('[data-detail]').click()
            self.assertIn('vnpay',(await self.page.locator('dialog').inner_text()).lower())
        self.assertEqual(sum('/payments/vnpay' in path for _,path,_ in self.calls),0)

    async def test_catalog_checkout_only_cod_sepay_even_stale_discovery(self):
        await self.page.goto('https://custom.test/catalog-checkout-test?intent=synthetic')
        await self.page.locator('#checkout-form').wait_for()
        await self.page.wait_for_function("!document.querySelector('input[value=sepay]').disabled")
        self.assertEqual(await self.page.locator('input[name=payment-method]').evaluate_all('(els)=>els.map(e=>e.value)'),['cod','sepay'])
        self.assertEqual(await self.page.locator('input[value=vnpay]').count(),0)

    async def test_cache_chain_versions_changed_child_module(self):
        urls=[];self.page.on('request',lambda request:urls.append(request.url))
        await self.page.goto('https://custom.test/cache-test');await self.page.wait_for_function('window.moduleReady===true')
        self.assertTrue(any('/atelier-checkout.js?v=20261203payments1' in url for url in urls))
        self.assertFalse(any(url.endswith('/atelier-checkout.js') for url in urls))

    async def test_staff_admin_actual_management_custom_order_and_quote(self):
        for page in ('admin','staff'):
            await self.page.goto(f'https://custom.test/{page}-test')
            await self.page.locator('[data-detail]').click()
            await self.page.get_by_text('ATELIER:design1',exact=True).wait_for()
            self.assertIn('Báo giá duyệt',await self.page.locator('dialog').inner_text())
            self.assertEqual(sum('/atelier/' in path and 'image' in path for _,path,_ in self.calls),0)

    async def test_chat_business_read_and_existing_catalog_fallback_account_switch(self):
        await self.page.goto('https://custom.test/widget-test');await self.page.locator('.lai-launch').click()
        await self.page.locator('#lai-query').fill('Thiết kế của tôi đã thanh toán chưa?'.lower());await self.page.locator('.lai-form').evaluate('(f)=>f.requestSubmit()')
        await self.page.get_by_text('Giá chính thức: 100 VND.',exact=False).wait_for()
        self.assertEqual(sum(p=='/ai/chat' for _,p,_ in self.calls),0)
        await self.page.locator('#lai-query').fill('Gợi ý nhẫn bạc');await self.page.locator('.lai-form').evaluate('(f)=>f.requestSubmit()')
        await self.page.get_by_text('Catalog advice preserved',exact=True).wait_for()
        await self.page.evaluate('window.owner=2')
        await self.page.locator('#lai-query').fill('Giá chính thức?');await self.page.locator('.lai-form').evaluate('(f)=>f.requestSubmit()')
        await self.page.get_by_text('Phiên tài khoản đã thay đổi.',exact=False).wait_for()
        self.assertNotIn('100 VND',await self.page.locator('.lai-messages').inner_text())


if __name__=='__main__':
    names=sys.argv[1:]
    suite=unittest.TestSuite(CustomOrderUI(name) for name in names) if names else unittest.defaultTestLoader.loadTestsFromTestCase(CustomOrderUI)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    output='ui-final-targeted-result.json' if names else 'ui-result.json'
    (ROOT/'.local-tmp/atelier-custom-order'/output).write_text(json.dumps(dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors))))
    sys.exit(not result.wasSuccessful())
