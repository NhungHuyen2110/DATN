"""Focused browser checks against local frontend and synthetic APIs; no runtime writes."""
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.local-tmp/browser-python'))
from playwright.sync_api import sync_playwright, expect

OUT = ROOT / '.local-tmp/quick-add-20261129'


def main():
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Quiet, directory=str(ROOT / 'frontend')))
    Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}'
    products = [dict(id=i, sku=f'SP{i:06d}', name=f'QA Jewelry {i}', stock=8, price_vnd='100000',
                     category=dict(name='Nhẫn'), material=dict(name='Vàng'),
                     brand=dict(name='QA'), gemstone=dict(name='Đá'), collection=dict(name='QA'))
                for i in range(1, 8)]
    products[2]['stock'] = 0
    products[3]['is_visible'] = False
    products[4]['is_available'] = False
    products[5]['requires_variant_selection'] = True
    products[6]['requires_attribute_selection'] = True
    state = dict(role='customer', total=2, fail=False, calls=[], wishlist=[], orders=[], baseline=False)
    results = []

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
        context = browser.new_context(viewport=dict(width=1440, height=1000))
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))

        def route(r):
            url = r.request.url
            path = url.split('?', 1)[0]
            if state['baseline'] and url.startswith(base + '/assets/'):
                original = OUT / 'frontend' / url.split(base + '/', 1)[1].split('?', 1)[0]
                if original.exists():
                    return r.fulfill(body=original.read_bytes(), content_type='text/css' if path.endswith('.css') else 'text/javascript')
            if path.endswith('/auth/me'):
                return r.fulfill(status=401, json=dict(detail='Unauthenticated')) if state['role'] == 'guest' else r.fulfill(
                    json=dict(id=1, role=state['role'], full_name='QA Customer', email='qa@example.com'))
            if path.endswith('/products'):
                return r.fulfill(json=dict(items=products, total=len(products)))
            if path.endswith('/cart/items') and r.request.method == 'POST':
                data = r.request.post_data_json
                state['calls'].append(data)
                assert data['quantity'] == 1 or page.url.endswith('id=1')
                if state['fail']:
                    return r.fulfill(status=409, json=dict(detail='Sản phẩm không còn khả dụng.'))
                assert data['product_id'] in (1, 2)
                state['total'] += data['quantity']
                return r.fulfill(json=dict(id=10, items=[], total_quantity=state['total'], subtotal_vnd='200000'))
            if path.endswith('/cart'):
                return r.fulfill(json=dict(id=10, items=[], total_quantity=state['total'], subtotal_vnd='200000'))
            if '/wishlist' in path:
                if r.request.method == 'POST':
                    state['wishlist'].append(r.request.post_data_json['product_id'])
                return r.fulfill(json=dict(items=[dict(product=dict(id=i)) for i in state['wishlist']], total=len(state['wishlist'])))
            if '/reviews' in path:
                return r.fulfill(json=dict(items=[], total=0))
            if '/recommendations/' in path:
                return r.fulfill(json=dict(data=[]))
            if '/checkout/payment-methods' in path:
                return r.fulfill(json=dict(cod=dict(enabled=True), shipping=dict(flat_fee_vnd='30000', free_from_vnd='500000')))
            if path.endswith('/orders') and r.request.method == 'POST':
                state['orders'].append(r.request.post_data_json)
                return r.fulfill(status=500, json=dict(detail='Orders prohibited in this harness'))
            if url.startswith(base):
                return r.continue_()
            return r.abort()

        context.route('**/*', route)

        def visit(home=False):
            page.goto(base + ('/index.html' if home else '/pages/products.html'))
            page.locator('.product-card' if home else '.catalog-card').first.wait_for()

        def settled(button):
            expect(button).to_have_attribute('aria-busy', 'false')

        def opacity(button, value):
            page.wait_for_function('(a)=>getComputedStyle(document.querySelector(a[0])).opacity===a[1]',
                                   arg=[f'[data-quick-add="{button.get_attribute("data-quick-add")}"]', value])

        def snapshot():
            return page.evaluate('''() => ({header:document.querySelector('.site-header').innerHTML,
                footer:document.querySelector('.footer').innerHTML})''')

        for home in (True, False):
            state.update(role='customer', calls=[], wishlist=[], fail=False)
            visit(home)
            original_url = page.url
            protected = snapshot()
            page.wait_for_function("[...document.querySelectorAll('.product-card img,.catalog-card img')].every(i=>i.complete && i.naturalWidth>0)")
            page.evaluate("sessionStorage.setItem('lumiere_cart_selection:1:10','[11]')")
            b = page.locator('[data-quick-add="1"]')
            frame = b.locator('..')
            card = frame.locator('..')
            page.mouse.move(0, 0)
            opacity(b, '0')
            frame.scroll_into_view_if_needed()
            box = card.bounding_box()
            frame.hover()
            opacity(b, '1')
            assert box == card.bounding_box(), 'Hover moved product card'
            wish = frame.locator('.wish-btn' if home else '.catalog-wish').bounding_box()
            button_box = b.bounding_box()
            assert button_box['y'] > wish['y'] + wish['height'], 'Quick Add overlaps wishlist'
            assert button_box['x'] >= frame.bounding_box()['x']
            page.mouse.move(0, 0)
            b.focus()
            opacity(b, '1')
            assert b.evaluate('e=>getComputedStyle(e).outlineStyle') != 'none'
            # Delay only the synthetic request, to inspect loading and duplicate prevention.
            page.evaluate('''() => {const add=LUMIERE_API.addCartItem.bind(LUMIERE_API);
                LUMIERE_API.addCartItem=async (...args)=>{await new Promise(r=>setTimeout(r,200));return add(...args)}}''')
            b.press('Enter')
            expect(b).to_have_attribute('aria-busy', 'true')
            expect(b).to_be_disabled()
            page.evaluate('''() => {const b=document.querySelector('[data-quick-add="1"]');
                b.dispatchEvent(new MouseEvent('click',{bubbles:true}));
                document.querySelector('[data-quick-add="2"]').click()}''')
            settled(b)
            settled(page.locator('[data-quick-add="2"]'))
            assert [c['product_id'] for c in state['calls']] == [1, 2]
            assert page.url == original_url
            if home:
                expect(page.locator('#cart-count')).to_have_text(str(state['total']))
            else:
                expect(page.locator('.site-header a[href="../pages/cart.html"]')).to_have_attribute(
                    'aria-label', f'Giỏ hàng ({state["total"]} sản phẩm)')
            assert page.evaluate("sessionStorage.getItem('lumiere_cart_selection:1:10')") == '[11]'
            for i in (3, 4, 5):
                expect(page.locator(f'[data-quick-add="{i}"]')).to_be_disabled()
            state['fail'] = True
            frame.hover()
            b.click()
            settled(b)
            expect(page.locator('#toast' if home else '#site-toast')).to_contain_text('không còn khả dụng')
            expect(b).to_be_enabled()
            state['fail'] = False
            # Existing favorite action and product link remain independent.
            frame.locator('.wish-btn' if home else '.catalog-wish').click()
            expect(page.locator('[data-quick-add="1"]').locator('..').locator('.wish-btn' if home else '.catalog-wish')).to_have_attribute('aria-pressed', 'true')
            assert state['wishlist'] == [1]
            frame = page.locator('[data-quick-add="1"]').locator('..')
            expect(frame.locator('a').first).to_have_attribute('href', './pages/product-detail.html?id=1' if home else '../pages/product-detail.html?id=1')
            # Header structure stays identical, except existing cart state attributes/content.
            current = snapshot()
            assert current['footer'] == protected['footer']
            for width in (1440, 820, 390):
                page.set_viewport_size(dict(width=width, height=1000))
                page.mouse.move(0, 0)
                page.locator('body').click(position=dict(x=1, y=1))
                if width == 390:
                    opacity(page.locator('[data-quick-add="1"]'), '1')
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'), f'Overflow {home=} {width=}'
                page.locator('#product-grid' if home else '#catalog-results').screenshot(path=str(OUT / f'{"home" if home else "catalog"}-{width}.png'))
            page.set_viewport_size(dict(width=1440, height=1000))
            # Required selection must never submit a cart mutation.
            for i in (6, 7):
                visit(home)
                before = len(state['calls'])
                page.locator(f'[data-quick-add="{i}"]').locator('..').hover()
                page.locator(f'[data-quick-add="{i}"]').click()
                page.wait_for_url(f'**/pages/product-detail.html?id={i}')
                assert len(state['calls']) == before
            state['role'] = 'guest'
            visit(home)
            page.locator('[data-quick-add="1"]').locator('..').hover()
            page.locator('[data-quick-add="1"]').click()
            page.wait_for_url('**/pages/login.html')
            for role in ('admin', 'staff'):
                state['role'] = role
                visit(home)
                assert page.locator('[data-quick-add]').count() == 0
            results.append(f'{"home" if home else "catalog"}: hover/focus/mobile/loading/duplicates/queue/success/error/stock/hidden/unavailable/selection/guest/roles/favorite/link PASS')

        # Physical no-hover/coarse-pointer device at tablet width.
        state.update(role='customer', fail=False)
        touch = context.browser.new_context(viewport=dict(width=820, height=1000), has_touch=True, is_mobile=True)
        touch.route('**/*', route)
        tp = touch.new_page()
        for path in ('/index.html', '/pages/products.html'):
            tp.goto(base + path)
            tb = tp.locator('[data-quick-add="1"]')
            expect(tb).to_be_visible()
            assert tb.evaluate('e=>getComputedStyle(e).opacity') == '1'
        touch.close()
        results.append('no-hover tablet: home/catalog PASS')

        # Compare actual previous layout and protected markup at the same viewport.
        state['baseline'] = True
        page.goto(base + '/pages/product-detail.html?id=1')
        page.locator('.detail-photo').wait_for()
        baseline_width = page.locator('.detail-photo').bounding_box()['width']
        baseline_protected = snapshot()
        state['baseline'] = False
        page.reload()
        page.locator('.detail-photo').wait_for()
        page.wait_for_function("document.querySelector('.detail-photo').naturalWidth>0")
        assert snapshot() == baseline_protected, 'Header/Footer changed'
        for width in (1440, 820, 390):
            page.set_viewport_size(dict(width=width, height=1000))
            photo = page.locator('.detail-photo')
            size = photo.bounding_box()
            assert size['width'] <= 560 and abs(size['width'] - size['height']) < 1
            assert photo.evaluate('e=>getComputedStyle(e).objectFit') == 'contain'
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            if width == 1440:
                shrink = 1 - size['width'] / baseline_width
                assert .15 <= shrink <= .20, shrink
                columns = page.locator('#page-content > .two-col').evaluate('''e=>({gap:parseFloat(getComputedStyle(e).columnGap),
                    tracks:getComputedStyle(e).gridTemplateColumns.split(' ').map(parseFloat)})''')
                assert columns['gap'] == 36 and abs(columns['tracks'][0] / sum(columns['tracks']) - .42) < .001, columns
            page.screenshot(path=str(OUT / f'detail-{width}.png'), full_page=False)
        page.locator('#qty').fill('2')
        before = len(state['calls'])
        page.locator('#detail-add').click()
        page.wait_for_function("document.querySelector('#site-toast').textContent.includes('Đã thêm')")
        assert len(state['calls']) == before + 1 and state['calls'][-1]['quantity'] == 2
        page.locator('#qty').fill('1')
        page.locator('#detail-buy').click()
        page.wait_for_url('**/checkout.html')
        assert state['calls'][-1] == dict(product_id=1, quantity=1)
        assert state['orders'] == []
        assert errors == [], errors
        results.append(f'detail: shrink {shrink:.1%}, 42/58, contain/square/max560, desktop/tablet/mobile, existing Add/Buy PASS')
        browser.close()
    server.shutdown()
    (OUT / 'browser-results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf8')
    print('\n'.join(results))


if __name__ == '__main__':
    main()
