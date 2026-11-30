"""Browser on Local with memory API fixtures; no live cart/order/payment writes."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / '.local-tmp/shipping-fee-20261130'
sys.path[:0] = [str(ROOT / '.local-tmp/browser-python'), str(ROOT / 'backend'), str(ROOT / 'backend/tests')]
from playwright.sync_api import sync_playwright
from sqlalchemy.orm import Session
from test_shipping_fee import ShippingFeeTests


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--candidate', action='store_true')
    candidate = parser.parse_args().candidate
    screenshots = OUT / ('candidate' if candidate else 'screenshots')
    screenshots.mkdir(exist_ok=True)
    historical = json.loads((OUT / 'history-order.json').read_text())
    ShippingFeeTests.setUpClass()
    results = []
    try:
        with sync_playwright() as p, ThreadPoolExecutor(max_workers=1) as pool:
            browser = p.chromium.launch(channel='msedge', headless=True)
            for device, width, height in (('desktop',1440,1050),('mobile',390,844)):
                fixture = ShippingFeeTests('test_shipping_boundaries_coupon_and_points')
                fixture.setUp()
                fixture.earn(5000)
                pool.submit(fixture.create_coupon,discount_type='percent',discount_value='10',max_discount_vnd=None,min_order_vnd='0').result()
                pool.submit(fixture.coupon_cart,price='1590000').result()
                with Session(fixture.engine) as db, db.begin():
                    db.get(fixture.Product,2).sale_price=Decimal(600000)
                pool.submit(fixture.add,product_id=2).result()
                cart = pool.submit(fixture.cart_call).result()[1]
                first, second = [item['id'] for item in cart['items']]
                mode = {'role':'customer','outage':False,'malformed':False}
                quote_results = []
                blocked = []
                context = browser.new_context(viewport={'width':width,'height':height}, device_scale_factor=1)
                page = context.new_page()
                errors = []
                page.on('pageerror',lambda e:errors.append(str(e)))

                def fulfill(route, data, status=200):
                    route.fulfill(status=status, content_type='application/json', body=json.dumps(data))

                def route_api(route):
                    req=route.request; path=urlsplit(req.url).path.removeprefix('/api')
                    if path=='/auth/me':
                        cookie='lumiere_session=' + ('admin-token' if mode['role']=='admin' else 'test-token')
                        response=pool.submit(fixture.call,'GET','/auth/me',None,cookie).result()
                        fulfill(route,response[1],response[0]);return
                    if path=='/checkout/payment-methods':
                        if mode['outage']:fulfill(route,{},503);return
                        if mode['malformed']:fulfill(route,{'shipping':{},'sepay':{'enabled':True}});return
                        if candidate:
                            fulfill(route,{'shipping':{'flat_fee_vnd':'30000','free_from_vnd':'2000000'},'cod':{'enabled':True},'sepay':{'enabled':True}});return
                        route.continue_();return
                    if path=='/admin/orders':
                        fulfill(route,{'items':[historical],'total':1,'page':1,'page_size':100});return
                    if path==f"/orders/{historical['id']}":fulfill(route,historical);return
                    memory = path=='/cart' or path.startswith('/cart/items/') or path in ('/checkout/quote','/checkout/coupon/validate')
                    if memory:
                        payload=req.post_data_json if req.method!='GET' else None
                        response=pool.submit(fixture.cart_call,req.method,path,payload).result()
                        if path=='/checkout/quote' and response[0]==200:quote_results.append(response[1])
                        fulfill(route,response[1],response[0]);return
                    if req.method!='GET':
                        blocked.append(path);fulfill(route,{'detail':'Live mutations blocked by browser acceptance'},403);return
                    route.continue_()

                page.route('**/api/**',route_api)
                if candidate:
                    def source(route):
                        name=Path(urlsplit(route.request.url).path).name
                        if name in ('site.js','checkout-rewards.js','backend-console.js','app.js'):
                            route.fulfill(content_type='application/javascript',body=(ROOT/'frontend/assets/js'/name).read_text(encoding='utf-8'))
                        else:route.continue_()
                    page.route('**/assets/js/**',source)
                    page.route('**/assets/css/site.css',lambda route: route.fulfill(content_type='text/css',body=(ROOT/'frontend/assets/css/site.css').read_text(encoding='utf-8')))

                def screenshot(name):
                    assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), name+' horizontal overflow'
                    page.screenshot(path=str(screenshots/f'{device}-{name}.png'),full_page=True)

                page.goto('http://localhost:18080/pages/cart.html')
                page.locator('#cart-shipping-note').wait_for()
                assert page.locator('#cart-shipping').inner_text()=='Miễn phí'
                assert 'được miễn phí' in page.locator('#cart-shipping-note').inner_text()
                screenshot('cart-free')
                page.locator(f'[data-select-item="{second}"]').uncheck()
                assert '410.000' in page.locator('#cart-shipping-note').inner_text()
                assert '30.000' in page.locator('#cart-shipping').inner_text()
                assert '1.620.000' in page.locator('#cart-total').inner_text()
                screenshot('cart-below')
                page.locator(f'[data-inc="{first}"]').click()
                page.wait_for_function("document.querySelector('#cart-shipping').textContent==='Miễn phí'")
                page.locator(f'[data-dec="{first}"]').click()
                page.wait_for_function("document.querySelector('#cart-shipping-note').textContent.includes('410.000')")
                page.locator('#cart-select-all').check()
                page.locator('#cart-select-all').uncheck()
                assert page.locator('#cart-shipping-note').is_hidden()
                assert page.locator('#cart-checkout').is_disabled()
                page.locator(f'[data-select-item="{first}"]').check()
                page.locator('#cart-checkout').click()
                page.locator('#checkout-rewards [data-apply]:not([disabled])').wait_for()
                assert '30.000' in page.locator('#checkout-shipping').inner_text()
                assert '1.620.000' in page.locator('#checkout-total').inner_text()
                page.locator('#coupon-code').fill('SAVE10')
                page.locator('#coupon-validate').click()
                page.wait_for_function("document.querySelector('#checkout-total').textContent.includes('1.461.000')")
                page.locator('#checkout-rewards [data-apply]:not([disabled])').click()
                page.wait_for_function("document.querySelector('#checkout-total').textContent.includes('1.174.800')")
                assert '30.000' in page.locator('#checkout-shipping').inner_text()
                screenshot('checkout')
                page.locator('#province').fill('Ha Noi')
                page.locator('#checkout-rewards [data-apply]:not([disabled])').wait_for()
                assert '30.000' in page.locator('#checkout-shipping').inner_text()
                page.locator('input[name="payment-method"][value="sepay"]').check()
                page.locator('#checkout-rewards [data-apply]:not([disabled])').wait_for()
                assert '30.000' in page.locator('#checkout-shipping').inner_text()
                # Return to both selected products: quote must display free shipping.
                page.goto('http://localhost:18080/pages/cart.html')
                page.locator('#cart-select-all').check()
                page.locator('#cart-checkout').click()
                page.wait_for_function("document.querySelector('#checkout-shipping')?.textContent==='Miễn phí'")
                screenshot('checkout-free')
                mode['role']='admin'
                page.goto('http://localhost:18080/pages/admin/orders.html')
                page.locator(f"[data-detail=\"{historical['id']}\"]").click()
                page.locator('dialog[open] .order-amount-breakdown').wait_for()
                breakdown=page.locator('dialog[open] .order-amount-breakdown').inner_text()
                assert page.locator('dialog[open]').evaluate('(el) => el.scrollWidth <= el.clientWidth'), 'Admin dialog horizontal overflow'
                assert 'Phí vận chuyển\n0 ₫' in breakdown
                for label in ('Tiền hàng','Giảm giá coupon','Giảm bằng điểm thưởng'):
                    assert label in breakdown
                if device=='mobile':
                    page.locator('dialog[open] .staff-order-total').scroll_into_view_if_needed()
                    assert page.locator('dialog[open]').evaluate('(el) => el.scrollLeft')==0
                    page.screenshot(path=str(screenshots/f'{device}-admin-history.png'))
                else:
                    screenshot('admin-history')
                # Policy outages and malformed responses must never imply a zero fee.
                mode.update(role='customer',outage=True)
                page.goto('http://localhost:18080/pages/cart.html')
                page.locator('#cart-total').wait_for()
                assert page.locator('#cart-total').inner_text()=='Chưa xác nhận'
                assert page.locator('#cart-shipping').inner_text()=='Chưa xác nhận'
                assert page.locator('#cart-shipping-note').is_hidden()
                screenshot('cart-policy-unavailable')
                mode.update(outage=False,malformed=True)
                page.reload();page.locator('#cart-total').wait_for()
                assert page.locator('#cart-total').inner_text()=='Chưa xác nhận'
                assert not blocked,blocked
                assert not errors,errors
                results.append({'device':device,'selected_items_and_quantity':True,'no_selection_no_free_message':True,
                    'coupon_points_quote_totals':True,'address_and_cod_sepay_same_fee':True,
                    'free_checkout_label':True,'historical_order_id':historical['id'],'historical_shipping':'0.00',
                    'policy_error_and_malformed_response':True,'quote_calls':len(quote_results),'page_errors':errors,
                    'live_cart_order_payment_writes':0})
                context.close();fixture.doCleanups()
            browser.close()
    finally:
        ShippingFeeTests.tearDownClass();ShippingFeeTests.doClassCleanups()
    result={'candidate':candidate,'authenticated_api_data':'isolated SQLite; historical amounts read-only/redacted',
            'public_policy_api':'fixture' if candidate else 'live localhost:18080','results':results}
    (OUT/('candidate-browser.json' if candidate else 'browser-verification.json')).write_text(json.dumps(result,indent=2))
    print(json.dumps(result))


if __name__=='__main__':
    main()
