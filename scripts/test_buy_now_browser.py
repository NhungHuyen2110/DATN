"""Chrome + real ASGI APIs + isolated SQLite; no production database access."""
import json
import os
from functools import partial
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from pathlib import Path
import sys
from threading import Thread, Lock
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'backend/tests'), str(ROOT / '.local-tmp/browser-python')]
os.environ.update(LUMIERE_LOAD_DOTENV='false', POSTGRES_DB='unused', POSTGRES_PASSWORD='test-only',
                  SHIPPING_FLAT_VND='30000', SHIPPING_FREE_FROM_VND='2000000', MARKETING_EMAIL_ENABLED='false')
from test_buy_now import BuyNowTests
from playwright.sync_api import sync_playwright
from sqlalchemy import select
from sqlalchemy.orm import Session


def main():
    BuyNowTests.setUpClass()
    test = BuyNowTests()
    test.setUp()
    report = {'database': 'sqlite:///:memory:', 'checks': [], 'errors': [], 'orders': []}
    out = ROOT / 'output/buy-now-20261130'
    out.mkdir(parents=True, exist_ok=True)
    api_lock = Lock()

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def api(self):
            parsed = urlsplit(self.path)
            if not parsed.path.startswith('/api/'):
                return False
            length = int(self.headers.get('Content-Length', 0))
            payload = json.loads(self.rfile.read(length)) if length else None
            with api_lock:
                status, body, headers = test.call(self.command, parsed.path[4:], payload, cookie=self.headers.get('Cookie'))
            self.send_response(status)
            data = json.dumps(body, ensure_ascii=False).encode()
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            for key, value in headers:
                if key.lower() == b'set-cookie':
                    self.send_header('Set-Cookie', value.decode())
            self.end_headers()
            try:
                self.wfile.write(data)
            except (ConnectionAbortedError, BrokenPipeError):
                pass  # Navigation can cancel an in-flight response.
            return True

        def do_GET(self):
            if not self.api():
                try:
                    super().do_GET()
                except (ConnectionAbortedError, BrokenPipeError):
                    pass  # Chrome cancels unneeded assets while navigating.

        def do_POST(self):
            self.api()

        def do_PATCH(self):
            self.api()

        def do_DELETE(self):
            self.api()

    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Handler, directory=str(ROOT / 'frontend')))
    Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}'

    def check(condition, label):
        assert condition, label
        report['checks'].append(label)
        print('PASS', label, flush=True)

    def persisted_cart():
        with Session(test.engine) as db:
            return [list(row) for row in db.execute(select(test.CartItem.id, test.CartItem.product_id, test.CartItem.quantity)
                .join(test.Cart).where(test.Cart.user_id == 1).order_by(test.CartItem.id))]

    original = persisted_cart()
    report['cart_before'] = original
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
            context = browser.new_context(viewport={'width':1440,'height':1000})
            context.add_cookies([{'name':'lumiere_session','value':'test-token','url':base}])
            page = context.new_page()
            page.add_init_script("window.LUMIERE_API_BASE=location.origin+'/api'; window.LUMIERE_AI_BASE='';")
            page.on('pageerror', lambda error: report['errors'].append(str(error)))
            requests = []
            page.on('request', lambda request: requests.append((request.method, request.url, request.post_data)))
            page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base + '/') else route.abort())

            def amount(selector, value):
                page.wait_for_function("([s,n]) => document.querySelector(s)?.textContent.replace(/[^0-9]/g,'') === n", arg=[selector,str(value)])

            def buy(product=3, quantity=1):
                page.goto(base + f'/pages/product-detail.html?id={product}')
                page.locator('#qty').fill(str(quantity))
                page.locator('#detail-buy').click()
                page.locator('#checkout-form').wait_for()
                amount('#checkout-subtotal', (400000 if product == 3 else 500000) * quantity)
                check(page.locator('.checkout-item').count() == 1, f'Buy {product} qty {quantity}: one checkout line')
                check(f'Số lượng: {quantity}' in page.locator('.checkout-item').inner_text(), 'Exact detail quantity')

            def submit(method='cod'):
                page.locator('#recipient').fill('Buy Now QA')
                page.locator('#phone').fill('0912345678')
                page.locator('#address').fill('123 Test Street')
                page.locator('#province').fill('Test City')
                if method != 'cod':
                    page.locator(f'input[value="{method}"]').check()
                page.wait_for_timeout(600)
                page.locator('#checkout-submit').click()
                page.wait_for_function("document.querySelector('.order-success') || location.pathname.endsWith('payment.html')")

            for width in (1440,390):
                page.set_viewport_size({'width':width,'height':1000})
                buy()
                intent_url = page.url
                amount('#checkout-total',430000)
                page.reload()
                amount('#checkout-total',430000)
                check(page.locator('.checkout-item').count()==1, f'{width}: refresh retains only C')
                page.screenshot(path=str(out / f'checkout-{width}.png'), full_page=True)
                page.locator('.checkout-back').click()
                page.locator('#cart-checkout').wait_for()
                check(persisted_cart()==original, f'{width}: cancel/back preserves A3+B1')
                page.goto(intent_url)
                amount('#checkout-total',430000)
                buy(1,1)
                check(persisted_cart()==original, f'{width}: buy existing A does not merge quantity')
                buy(3,2)
                amount('#checkout-total',830000)

            page.goto(base+'/pages/product-detail.html?id=3')
            page.locator('#qty').fill('2')
            page.locator('#detail-add').click()
            page.wait_for_function("document.querySelector('#site-toast').textContent.includes('giỏ')")
            check('product-detail.html' in page.url, 'Add to cart stays on detail')
            rows = persisted_cart()
            check(rows[:2]==original and rows[2][1:]==[3,2], 'Add to cart adds only chosen C2')
            # Keep A+B baseline for later order assertions; only delete the new test row.
            assert context.request.delete(base+f'/api/cart/items/{rows[2][0]}').status == 200
            buy(3,1)
            stale = page.url
            context.add_cookies([{'name':'lumiere_session','value':'second-token','url':base}])
            page.reload()
            page.locator('.empty-panel').wait_for()
            check(page.locator('#checkout-form').count()==0, 'Switch account rejects old checkout intent')
            context.add_cookies([{'name':'lumiere_session','value':'test-token','url':base}])
            page.goto(stale)
            amount('#checkout-total',430000)
            page.evaluate("async password => { await LUMIERE_API.logout(); await LUMIERE_API.login('alice@example.com',password); }", test.password)
            page.reload()
            check(page.locator('#checkout-form').count()==0, 'Real logout/login clears previous shopping session intent')
            for url in ('checkout.html','checkout.html?selection=cart','checkout.html?intent=invalid'):
                page.goto(base+'/pages/'+url)
                page.locator('.empty-panel').wait_for()
                check(page.locator('#checkout-form').count()==0, 'No whole-cart fallback: '+url)
            buy(3,1)
            submit()
            check(persisted_cart()==original, 'COD direct C success preserves persisted A3+B1')
            buy(1,1)
            submit('sepay')
            check(persisted_cart()==original, 'VietQR direct A1 success preserves persisted A3+B1')
            page.goto(base+'/pages/cart.html')
            page.locator('#cart-select-all').wait_for()
            page.locator('#cart-select-all').uncheck()
            page.locator(f'[data-select-item="{original[0][0]}"]').check()
            page.locator('#cart-checkout').click()
            amount('#checkout-subtotal',1500000)
            check(page.locator('.checkout-item').count()==1, 'Select only A: checkout only A3')
            page.reload()
            amount('#checkout-total',1530000)
            page.goto(base+'/pages/cart.html')
            page.locator('#cart-select-all').check()
            page.locator('#cart-checkout').click()
            amount('#checkout-subtotal',2500000)
            amount('#checkout-total',2500000)
            check(page.locator('.checkout-item').count()==2, 'Select A+B: both lines and free shipping')
            page.locator('.checkout-back').click()
            page.locator('#cart-select-all').uncheck()
            page.locator(f'[data-select-item="{original[0][0]}"]').check()
            page.locator('#cart-checkout').click()
            submit()
            check(persisted_cart()==[original[1]], 'Cart order only removes selected A, B row unchanged in database')
            check(sum(method=='POST' and url.endswith('/api/cart/items') for method,url,_ in requests)==1,
                  'Only Add to cart writes cart; every Buy Now skips cart mutation')
            with Session(test.engine) as db:
                orders = db.scalars(select(test.Order).order_by(test.Order.id)).all()
                report['orders'] = [{'id':o.id,'method':o.payment_method,'subtotal':str(o.subtotal_vnd),
                    'shipping':str(o.shipping_vnd),'total':str(o.total_vnd),
                    'items':[[i.product_id,i.quantity] for i in o.items]} for o in orders]
            check(report['orders'][0]['items']==[[3,1]] and report['orders'][1]['items']==[[1,1]], 'Database order items match direct checkout scope')
            check(not report['errors'], 'Desktop/mobile: no uncaught JavaScript errors')
            report['cart_after'] = persisted_cart()
            browser.close()
    finally:
        (out/'browser.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        server.shutdown()
        test.doCleanups()
        BuyNowTests.tearDownClass()


if __name__ == '__main__':
    main()
