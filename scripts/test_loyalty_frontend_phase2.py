"""Chrome UI checks against local source; every business/AI request is intercepted.

Run with PYTHONPATH=.local-tmp/browser-python python scripts/test_loyalty_frontend_phase2.py
No login, order, email or point mutation reaches the live runtime.
"""
import asyncio
import json
import mimetypes
import os
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from playwright.async_api import async_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / os.getenv('LUMIERE_UI_OUTPUT','output/loyalty-ui-refinement')
ORIGIN = 'http://localhost:18080'
PRODUCT = dict(id=1, sku='SP000001', name='Nhẫn LUMIÈRE', price_vnd='5000000', stock=20,
               is_visible=True, category={'name':'Nhẫn'}, material={'name':'Vàng 18K'}, image_url='/test-image')
USER = dict(id=1,full_name='Khách kiểm thử',email='isolated@example.test',phone='0900000001',role='customer')

class Mock:
    def __init__(self):
        self.requests = []
        self.phase2 = True
        self.tier = 'pro'
        self.available = 3558
        self.consent = False
        self.consent_error = False
        self.quote_error = False
        self.used = False
        self.provisioned = True
        self.orders = []
        self.quotes = []
        self.errors = []
        self.delay_coupon = False
        self.cart_changed = False
        self.history_error = False
        self.guest = False
        self.role = 'customer'
        self.day = '2026-11-30'
        self.order_status = 'pending'
        self.order_points = dict(status='pending',expected_points=440,earned_points=0,redeemed_points=1000,released_points=0,reversed_points=0)

    async def route(self, route):
        parsed = urlparse(route.request.url)
        path = parsed.path
        async def reply(value, status=200):
            await route.fulfill(status=status,content_type='application/json',body=json.dumps(value))
        if path.startswith('/api/'):
            path = path[4:]
            self.requests.append((route.request.method,path))
            if path == '/test-image':
                return await route.fulfill(path=str(ROOT/'frontend/assets/images/products/SP000001.webp'))
            body = route.request.post_data_json if route.request.post_data else {}
            if path == '/openapi.json':
                return await reply({'paths':{'/checkout/quote':{'post':{}}} if self.phase2 else {'/orders':{'post':{}}}})
            if path == '/auth/me': return await reply(dict(USER,role=self.role),200 if not self.guest else 401)
            if path == '/auth/logout': self.guest=True;return await reply(None)
            if path == '/auth/login': self.guest=False;return await reply(USER)
            if path == '/products': return await reply(dict(items=[PRODUCT],total=1,page=1,page_size=100))
            if path == '/products/1': return await reply(PRODUCT)
            if path == '/cart': return await reply(dict(id=1,items=[dict(id=1,product=PRODUCT,quantity=2 if self.cart_changed else 1,unit_price_vnd='5000000',line_total_vnd='5000000',in_stock=True)],total_quantity=1,subtotal_vnd='5000000'))
            if path == '/checkout/payment-methods': return await reply(dict(cod={'enabled':True},sepay={'enabled':True,'message':'VietQR khả dụng'},shipping={'flat_fee_vnd':'30000','free_from_vnd':'1000000'}))
            if path == '/checkout/coupon/validate':
                code=body['coupon_code']
                return await reply(dict(valid=code in ['PRO10','VIP05'],coupon_code=code,reason='expired' if code == 'EXPIRED' else 'tier_mismatch',discount_vnd='500000',subtotal_vnd='5000000',total_vnd='4500000'))
            if path == '/checkout/quote':
                self.quotes.append(body)
                if self.quote_error: return await reply({'detail':'Quote unavailable'},503)
                points=body.get('redeemed_points',0); coupon=body.get('coupon_code'); discount=500000 if coupon else 0
                available=self.available
                if self.delay_coupon and coupon: await asyncio.sleep(.5)
                maximum=min(available,(5000000-discount)//500)
                if points > maximum: return await reply({'detail':'Insufficient points'},409)
                return await reply(dict(subtotal_vnd='5000000',coupon_discount_vnd=str(discount),net_merchandise_vnd=str(5000000-discount),points_discount_vnd=str(points*100),shipping_vnd='0',total_vnd=str(5000000-discount-points*100),redeemed_points=points,earned_points=(5000000-discount-points*100)//10000,available_points=available,max_redeemable_points=(5000000-discount)//500,max_usable_points=maximum))
            if path == '/orders' and route.request.method == 'POST':
                self.orders.append(body)
                await asyncio.sleep(.2)
                return await reply(dict(id=1,code='MOCK-ONLY',status='pending',payment_status='unpaid',total_vnd='4144200'),201)
            if path == '/loyalty/me':
                r=dict(tier=self.tier,total_points={'member':200,'vip':900,'pro':3558}[self.tier],marketing_opt_in=self.consent)
                if self.phase2: r.update(qualifying_points=r['total_points'],available_points=self.available)
                return await reply(r)
            if path == '/loyalty/preferences':
                if self.consent_error: return await reply({'detail':'Không lưu được lựa chọn'},503)
                self.consent=body['marketing_opt_in'];return await reply(dict(marketing_opt_in=self.consent))
            if path == '/loyalty/member-benefits':
                return await reply(dict(timezone='Asia/Ho_Chi_Minh',day=self.day,used_today=self.used,items=[dict(code=code,required_tier=tier,discount_percent=percent,eligible=self.tier==tier,provisioned=self.provisioned,available=self.provisioned and not self.used and self.tier==tier,used_today=self.used) for code,tier,percent in [('VIP05','vip',5),('PRO10','pro',10)]]))
            if path == '/loyalty/transactions':
                if self.history_error:return await reply({'detail':'History unavailable'},503)
                page=int(parse_qs(parsed.query).get('page',['1'])[0])
                return await reply(dict(total=11,page=page,page_size=10,items=[dict(id=i,order_id=1,event_type=kind,points_delta=delta,available_delta=delta,qualifying_delta=delta if kind in ['earn','reversal'] else 0,created_at='2026-11-30T16:59:00Z') for i,(kind,delta) in enumerate([('earn',500),('redeem',-1000),('release',1000),('reversal',-500)] if page==1 else [],1)]))
            if path == '/orders/1': return await reply(dict(id=1,code='MOCK-ONLY',status=self.order_status,payment_status='paid' if self.order_status=='delivered' else 'unpaid',payment_method='cod',created_at='2026-11-30T01:00:00Z',recipient_name=USER['full_name'],phone=USER['phone'],address='Địa chỉ kiểm thử',subtotal_vnd='5000000',coupon_code='PRO10',coupon_discount_vnd='500000',points_discount_vnd='100000',discount_vnd='600000',redeemed_points=1000,shipping_vnd='0',total_vnd='4400000',items=[dict(product_name=PRODUCT['name'],sku='SP000001',quantity=1,unit_price_vnd='5000000',line_total_vnd='5000000')]))
            if path == '/orders/1/loyalty': return await reply(self.order_points)
            if path in ['/wishlist','/reviews/my','/orders/my']: return await reply(dict(items=[],total=0,page=1,page_size=20))
            if path.startswith('/admin/'):
                return await reply(dict(items=[],total=0,page=1,page_size=10))
            if path.startswith('/products/1/reviews'): return await reply(dict(items=[],total=0,page=1,page_size=20))
            if path.startswith('/products/1/attributes'): return await reply({'items':[]})
            return await reply({'detail':'Unmocked: '+path},404)
        if path.startswith('/ai/'):
            return await reply({'detail':'AI isolated'},503)
        if parsed.netloc != 'localhost:18080': return await route.abort()
        if path == '/test-image':
            return await route.fulfill(path=str(ROOT/'frontend/assets/images/products/SP000001.webp'))
        if os.getenv('LUMIERE_UI_DEPLOYED_ASSETS') == '1': return await route.continue_()
        local=ROOT/'frontend'/('index.html' if path=='/' else path.lstrip('/'))
        if local.is_file():
            return await route.fulfill(path=str(local),content_type=mimetypes.guess_type(str(local))[0] or 'application/octet-stream')
        if path == '/runtime-config.js': return await route.fulfill(body="window.LUMIERE_API_BASE=location.origin+'/api';window.LUMIERE_AI_BASE=location.origin+'/ai';",content_type='text/javascript')
        return await route.fulfill(status=404,body='Not found')

async def run():
    OUT.mkdir(parents=True,exist_ok=True)
    checks=[]
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
        context=await browser.new_context(viewport={'width':1440,'height':1100},permissions=['clipboard-read','clipboard-write'])
        await context.add_init_script("window.LUMIERE_API_BASE=location.origin+'/api';window.LUMIERE_AI_BASE=location.origin+'/ai';")
        mock=Mock();await context.route('**/*',mock.route)
        page=await context.new_page();page.on('pageerror',lambda e:mock.errors.append({'path':urlparse(page.url).path,'message':str(e)}))
        async def visit(name):
            url=ORIGIN+'/pages/'+name+'.html'+('#membership' if name=='account' else '')
            if page.url==url:
                await page.reload(wait_until='domcontentloaded')
            else:
                await page.goto(url,wait_until='domcontentloaded')
        async def ready():
            await expect(page.locator('#checkout-submit')).to_be_enabled()
        async def shipping():
            await page.locator('#address').fill('123 Địa chỉ kiểm thử')
            await page.locator('#province').fill('Hồ Chí Minh')
            await ready()
        async def apply_points():
            await page.locator('[data-apply]').click();await expect(page.locator('[data-apply]')).to_have_text('Hủy')
            await ready()
        async def unobscured(selector):
            control=page.locator(selector)
            await control.evaluate("e=>{e.scrollIntoView({block:'center',behavior:'instant'});e.focus({preventScroll:true})}")
            await page.wait_for_timeout(120)
            assert await control.evaluate('''e=>{
              const a=e.getBoundingClientRect(),launcher=document.querySelector('.lai-launch');
              if (!launcher) return true;
              const b=launcher.getBoundingClientRect();
              const hit=document.elementFromPoint(a.left+a.width/2,a.top+a.height/2);
              return (hit===e||e.contains(hit)) && !(a.left<b.right&&a.right>b.left&&a.top<b.bottom&&a.bottom>b.top);
            }'''),(page.viewport_size,selector)
        async def capture(filename):
            # Preserve responsive width while framing the whole page in Chrome.
            # This places fixed support UI at the bottom of the full-page image.
            viewport=page.viewport_size
            await page.evaluate('document.activeElement?.blur()')
            await page.mouse.move(0,0)
            height=await page.evaluate('Math.ceil(document.documentElement.scrollHeight)')
            await page.set_viewport_size({'width':viewport['width'],'height':height})
            await page.evaluate("window.scrollTo({top:0,behavior:'instant'})")
            await page.screenshot(path=str(OUT/filename),full_page=True)
            await page.set_viewport_size(viewport)
        await visit('checkout');await ready();await shipping()
        styles=await page.evaluate('''() => {
          const groups={main:['.panel h2','.checkout-section-title','.summary-card h2'],small:['.checkout-coupon h3','.checkout-reward-heading h3'],apply:['#coupon-validate','[data-apply]'],controls:['#coupon-code','#coupon-validate','[data-apply]','.checkout-reward-action > div'],title:['.page-heading h1'],total:['#checkout-total']};
          return Object.fromEntries(Object.entries(groups).map(([group,sels])=>[group,sels.map(sel=>{const e=document.querySelector(sel),c=getComputedStyle(e);return {selector:sel,fontFamily:c.fontFamily,fontSize:c.fontSize,fontWeight:c.fontWeight,height:c.height,borderRadius:c.borderRadius}})]));
        }''')
        for group in ['main','small','apply']:
            assert len({tuple(row[k] for k in ['fontFamily','fontSize','fontWeight']) for row in styles[group]})==1,styles[group]
        assert all(float(row['height'][:-2])==48 for row in styles['controls']),styles['controls']
        assert 'Cormorant Garamond' in styles['title'][0]['fontFamily']
        assert styles['total'][0]['fontSize']=='28px'
        (OUT/'typography-after.json').write_text(json.dumps(styles,ensure_ascii=False,indent=2),encoding='utf-8')
        assert await page.get_by_text('Mã giảm giá',exact=True).count()==1
        await expect(page.locator('#coupon-code')).to_have_attribute('placeholder','Nhập mã giảm giá')
        checkout_orders=len(mock.orders);cart_writes=len([r for r in mock.requests if r[0]!='GET' and r[1].startswith('/cart')])
        await page.locator('.checkout-back').click();await expect(page).to_have_url(ORIGIN+'/pages/cart.html')
        assert len(mock.orders)==checkout_orders
        assert len([r for r in mock.requests if r[0]!='GET' and r[1].startswith('/cart')])==cart_writes
        await page.evaluate("sessionStorage.setItem('lumiere_cart_selection:1:1','[1]')")
        await page.goto(ORIGIN+'/pages/checkout.html?selection=cart');await ready()
        await page.locator('.checkout-back').click();await expect(page).to_have_url(ORIGIN+'/pages/cart.html')
        assert await page.evaluate("sessionStorage.getItem('lumiere_cart_selection:1:1')")=='[1]'
        assert len(mock.orders)==checkout_orders
        await visit('checkout');await ready();await shipping()
        checks.append('computed typography parity, 48px controls, single coupon title, read-only return to cart')
        await expect(page.locator('#recipient')).to_have_value(USER['full_name'])
        await expect(page.locator('input[name="payment-method"]')).to_have_count(2)
        await expect(page.locator('[data-maximum]')).to_have_text('3.558 điểm')
        await apply_points();await expect(page.locator('#checkout-total')).to_have_text('4.644.200 đ')
        await page.locator('[data-apply]').click();await ready();await expect(page.locator('#checkout-points-row')).to_be_hidden()
        checks.append('quote/apply/cancel and backend totals')
        await apply_points();await page.locator('#coupon-code').fill('PRO10');await page.locator('#coupon-validate').click();await ready()
        await expect(page.locator('[data-apply]')).to_have_text('Áp dụng');await apply_points()
        await expect(page.locator('#checkout-total')).to_have_text('4.144.200 đ')
        await expect(page.locator('#checkout-loyalty-points')).to_have_text('414')
        await capture('checkout-desktop.png')
        await page.locator('#checkout-submit').dblclick();await expect(page.get_by_text('Đặt hàng thành công!')).to_be_visible()
        assert len(mock.orders)==1 and mock.orders[0]['redeemed_points']==3558 and mock.orders[0]['coupon_code']=='PRO10'
        checks.append('coupon + points, COD payload, duplicate submit')
        await visit('checkout');await ready();await shipping();await page.locator('input[value="sepay"]').check();await ready()
        await page.locator('#checkout-submit').click();await page.wait_for_url('**/payment.html?id=1')
        assert mock.orders[-1]['payment_method']=='sepay'
        checks.append('VietQR preserves sepay redirect')
        await visit('checkout');await ready();mock.quote_error=True
        await page.locator('[data-apply]').click();await expect(page.locator('[data-retry]')).to_be_visible()
        await expect(page.locator('#checkout-submit')).to_be_disabled();await expect(page.locator('#checkout-total')).to_have_text('—')
        mock.quote_error=False;await page.locator('[data-retry]').click();await ready()
        mock.cart_changed=True;await shipping();count=len(mock.orders);await page.locator('#checkout-submit').click()
        await expect(page.locator('#checkout-error')).to_contain_text('Giỏ hàng');assert len(mock.orders)==count
        mock.cart_changed=False;checks.append('quote failure blocks order; changed cart blocks order')
        await visit('checkout');await ready();await shipping();await apply_points();mock.available=100
        count=len(mock.orders);await page.locator('#checkout-submit').click();await expect(page.locator('[data-retry]')).to_be_visible();assert len(mock.orders)==count
        mock.available=3558;checks.append('balance decrease rejects stale redemption')
        await visit('checkout');await ready();mock.delay_coupon=True
        await page.locator('#coupon-code').fill('PRO10');await page.locator('#coupon-validate').click()
        await page.wait_for_timeout(80);await page.locator('#coupon-remove').click();await ready();await page.wait_for_timeout(650)
        await expect(page.locator('#checkout-total')).to_have_text('5.000.000 đ')
        mock.delay_coupon=False;checks.append('older quote cannot overwrite new quote')
        mock.available=100000;await visit('checkout');await ready();await expect(page.locator('[data-maximum]')).to_have_text('10.000 điểm')
        mock.available=0;await visit('checkout');await ready();await expect(page.locator('[data-apply]')).to_be_disabled()
        mock.available=3558;checks.append('20% cap and zero available balance')
        mock.phase2=False;await visit('checkout');await ready();await shipping();await expect(page.locator('[data-apply]')).to_be_disabled()
        await page.locator('#checkout-submit').click();await expect(page.get_by_text('Đặt hàng thành công!')).to_be_visible();assert 'redeemed_points' not in mock.orders[-1]
        checks.append('Phase 1 order payload excludes Phase 2 fields')
        await page.goto(ORIGIN+'/pages/account.html');await expect(page.locator('#profile-form')).to_be_visible()
        await expect(page.locator('.account-membership')).to_be_hidden();assert await page.locator('.customer-loyalty').count()==0
        await expect(page.locator('.page-heading h1')).to_have_text('Tài khoản của tôi')
        await page.locator('[data-account-tab="membership"]').click();await expect(page.locator('.membership-card')).to_be_visible()
        await expect(page.locator('#profile-form')).to_be_hidden()
        initial_history=len([r for r in mock.requests if r[1]=='/loyalty/transactions'])
        for _ in range(4):
            await page.locator('[data-account-tab="profile"]').click();await expect(page.locator('#profile-form')).to_be_visible()
            await expect(page.locator('.customer-loyalty')).to_be_hidden()
            await page.locator('[data-account-tab="membership"]').click();await expect(page.locator('.membership-card')).to_be_visible()
        assert await page.locator('.customer-loyalty').count()==1
        assert len([r for r in mock.requests if r[1]=='/loyalty/transactions'])==initial_history
        await page.go_back();await expect(page.locator('#profile-form')).to_be_visible()
        await page.go_forward();await expect(page.locator('.membership-card')).to_be_visible()
        await page.reload();await expect(page.locator('.membership-card')).to_be_visible()
        await expect(page.locator('[data-account-tab="membership"]')).to_have_attribute('aria-current','page')
        assert await page.locator('.my-account-content .customer-loyalty').count()==1
        await page.set_viewport_size({'width':1440,'height':1100})
        await page.locator('[data-account-tab="profile"]').click();await capture('account-profile-mock.png')
        await page.locator('[data-account-tab="membership"]').click()
        checks.append('Account profile/membership routing, native history/reload, single mount and no repeated history requests')
        await visit('account');await expect(page.locator('.membership-balances')).to_contain_text('—')
        await expect(page.locator('.membership-balances')).to_contain_text('3.558')
        checks.append('Phase 1 separates missing available balance from qualifying balance')
        mock.phase2=True
        for tier in ['member','vip','pro']:
            mock.tier=tier;await visit('account');await expect(page.locator('.membership-card')).to_have_class('membership-card membership-'+tier)
            if tier=='member': assert await page.locator('.customer-loyalty').get_by_text('VIP05',exact=True).count()==0
            else:
                await expect(page.locator('[data-copy]')).to_be_enabled();await page.locator('[data-copy]').click();await expect(page.locator('[data-copy-status]')).to_have_text('Đã sao chép mã.')
                assert not mock.used
            await expect(page.locator('.my-account-member')).to_have_text(tier.upper())
            if tier=='vip':assert await page.locator('progress').get_attribute('value')=='70'
        await expect(page.locator('.membership-balances')).to_contain_text('3.558')
        await expect(page.locator('.loyalty-history')).to_contain_text('Sử dụng điểm')
        await expect(page.locator('.loyalty-history')).to_contain_text('Hoàn điểm')
        await page.locator('[data-next]').click();await expect(page.locator('.loyalty-history')).to_contain_text('Chưa có giao dịch')
        await page.locator('[data-prev]').click();await expect(page.locator('.loyalty-history')).to_contain_text('Thu hồi điểm')
        checks.append('MEMBER/VIP/PRO, copy, enum labels and pagination')
        consent=page.locator('[data-consent]');await expect(consent).not_to_be_checked();await consent.check();await expect(page.locator('[data-preference-status]')).to_contain_text('Đã bật')
        await visit('account');await expect(consent).to_be_checked();mock.consent_error=True;await consent.uncheck();await expect(consent).to_be_checked();mock.consent_error=False
        await consent.uncheck();await expect(page.locator('[data-preference-status]')).to_contain_text('Đã tắt')
        checks.append('consent explicit on/off, reload persistence, error rollback')
        mock.used=True;await visit('account');await expect(page.locator('[data-copy]')).to_be_disabled();await expect(page.locator('[data-benefits]')).to_contain_text('Bạn đã sử dụng ưu đãi hôm nay')
        mock.used=False;mock.day='2026-12-01'
        await page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")
        await expect(page.locator('[data-copy]')).to_be_enabled();await expect(page.locator('[data-benefits]')).to_contain_text('2026-12-01')
        mock.provisioned=False;await visit('account');await expect(page.locator('[data-benefits]')).to_contain_text('chưa được kích hoạt');assert await page.locator('.loyalty-code').count()==0
        mock.provisioned=True;checks.append('daily usage server check, Vietnam day refresh, inactive coupon neutral state')
        mock.history_error=True;await visit('account');await expect(page.locator('[data-history] [role="alert"]')).to_be_visible();mock.history_error=False;await page.locator('[data-history] button').click();await expect(page.locator('.loyalty-history')).to_be_visible()
        checks.append('history error and retry')
        mock.available=123;await visit('account');await expect(page.locator('.membership-balances')).to_contain_text('3.558')
        await expect(page.locator('.membership-balances')).to_contain_text('123');assert await page.locator('progress').get_attribute('value')=='100'
        mock.available=3558;checks.append('qualifying and available balances differ; rank progress stays based on qualifying')
        for width in [1920,1440,1024,768,390,320]:
            await page.set_viewport_size({'width':width,'height':1000})
            for name in ['account','checkout','order-detail']:
                await page.goto(ORIGIN+'/pages/'+name+'.html'+('?id=1' if name=='order-detail' else '#membership' if name=='account' else ''))
                await expect(page.locator('.membership-card' if name=='account' else '#checkout-submit' if name=='checkout' else '.order-loyalty')).to_be_visible()
                await page.wait_for_timeout(80)
                assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth'),(width,name)
                text=await page.locator('#page-content').inner_text()
                assert not any(x in text for x in ['undefined','NaN','null'])
                if name=='account':
                    assert await page.evaluate('''() => {
                      const column=document.querySelector('.my-account-content').getBoundingClientRect();
                      return [...document.querySelectorAll('.customer-loyalty > article')].every(e=>{
                        const r=e.getBoundingClientRect();return r.left>=column.left-1&&r.right<=column.right+1&&Math.abs(r.width-column.width)<2;
                      });
                    }''')
                    await unobscured('[data-consent]')
                elif name=='checkout':
                    if width>=1100:
                        assert await page.evaluate('''() => {
                          const a=document.querySelector('.summary-card').getBoundingClientRect(),b=document.querySelector('.lai-launch').getBoundingClientRect();
                          return a.right <= b.left-12;
                        }'''),('desktop support gutter',width)
                    for selector in ['#checkout-submit','.checkout-back']:
                        await unobscured(selector)
                    assert await page.evaluate('''() => {
                      const a=document.querySelector('#checkout-submit').getBoundingClientRect(),b=document.querySelector('.checkout-back').getBoundingClientRect();
                      return Math.abs(b.top-a.bottom-12)<1;
                    }''')
                await page.evaluate("window.scrollTo({top:0,behavior:'instant'})")
                if width in [1440,390]:await capture(f'{name}-{width}.png')
        checks.append('six widths: no overflow/invalid text; Loyalty stays in right column; buttons/switch usable without chatbot overlap')
        await page.set_viewport_size({'width':1440,'height':1000})
        for status in ['pending','earned','ineligible','reversed']:
            mock.order_points.update(status=status,earned_points=440 if status in ['earned','reversed'] else 0,released_points=1000 if status=='ineligible' else 0,reversed_points=440 if status=='reversed' else 0)
            await page.goto(ORIGIN+'/pages/order-detail.html?id=1');await expect(page.locator('.order-loyalty')).to_contain_text('Điểm thưởng của đơn hàng')
            if status=='pending':assert 'Điểm đã được cộng' not in await page.locator('.order-loyalty').inner_text()
            if status=='ineligible':await expect(page.locator('.order-loyalty')).to_contain_text('Điểm đã hoàn lại')
            if status=='reversed':await expect(page.locator('.order-loyalty')).to_contain_text('Điểm đã thu hồi')
        checks.append('order earned/pending/released/reversed states from backend, snapshot discount')
        mock.guest=True;await visit('checkout');await expect(page.locator('#page-content')).to_contain_text('Đăng nhập')
        mock.guest=False
        # Existing customer flows and completed Admin pages must not pick up the new CSS.
        for name in ['products','product-detail?id=1','cart','contact','policies','orders']:
            stem, _, query = name.partition('?')
            await page.goto(ORIGIN+'/pages/'+stem+'.html'+('?' + query if query else ''))
            await expect(page.locator('main')).not_to_be_empty()
            assert await page.locator('[data-customer-loyalty-style]').count()==0
        await visit('account');await expect(page.locator('#logout-main')).to_be_visible();await page.locator('#logout-main').click()
        await expect(page).to_have_url(ORIGIN+'/pages/login.html')
        await page.locator('#email').fill(USER['email']);await page.locator('#password').fill('mock-only-password')
        await page.locator('#auth-submit').click();await expect(page).to_have_url(ORIGIN+'/index.html')
        mock.guest=False;mock.role='admin'
        for name in ['customers','marketing']:
            await page.goto(ORIGIN+'/pages/admin/'+name+'.html')
            await expect(page.locator('.backend-console')).to_be_visible()
            assert await page.locator('[data-customer-loyalty-style]').count()==0
        await expect(page.locator('.marketing-heading')).to_contain_text('Chiến dịch khuyến mãi')
        await page.locator('[data-create]').click();await expect(page.locator('.marketing-dialog')).to_be_visible()
        checks.append('customer page smoke, logout, Admin Customers/Marketing and campaign dialog CSS isolation')
        known=[{'path':'/pages/policies.html','message':"Cannot set properties of null (setting 'innerHTML')"}]
        assert mock.errors==known,mock.errors
        checks.append('guest guard and no new JavaScript page errors (existing policies error matches live baseline)')
        await browser.close()
    (OUT/'mock-results.json').write_text(json.dumps(dict(checks=checks,passed=len(checks),assets_source='deployed container' if os.getenv('LUMIERE_UI_DEPLOYED_ASSETS')=='1' else 'local source',api_data='intercepted Phase 1/Phase 2 mocks; no live mutations',new_errors=[],known_baseline_errors=mock.errors),ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(dict(passed=len(checks),checks=checks),ensure_ascii=False,indent=2))

if __name__=='__main__':asyncio.run(run())
