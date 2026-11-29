"""Focused real Chrome checks, local source and mocked APIs, no runtime writes."""
from copy import deepcopy
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.local-tmp/browser-python'))
from playwright.sync_api import sync_playwright, expect


def main():
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass
    server = ThreadingHTTPServer(('127.0.0.1', 0), partial(Quiet, directory=str(ROOT / 'frontend')))
    Thread(target=server.serve_forever, daemon=True).start()
    base = f'http://127.0.0.1:{server.server_port}'
    lookup = lambda name: dict(id=1, name=name)
    product = dict(id=1, sku='SP000001', name='Bông tai Angel 1', stock=8, price_vnd='100000',
                   category=lookup('Bông tai'), brand=lookup('PNJ'), material=lookup('Vàng trắng 18K'),
                   gemstone=lookup('Moissanite'), collection=lookup('Minimal'), weight='1.00', is_visible=True,
                   image_url='/products/1/image?v=1', description='Mô tả đã lưu.\nDòng thứ hai.')
    state = dict(fail=False, patches=[], baseline=False)
    out = ROOT / '.local-tmp/product-descriptions'
    out.mkdir(exist_ok=True)
    baseline = ROOT / '.local-tmp/product-description-baseline'
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
        page = browser.new_page(viewport=dict(width=1440, height=1000))
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))

        def route(request):
            parts = urlsplit(request.request.url)
            path = parts.path
            if state['baseline'] and path.startswith('/assets/'):
                previous = baseline / 'frontend' / path.lstrip('/')
                if previous.exists():
                    return request.fulfill(body=previous.read_bytes(), content_type='text/css' if path.endswith('.css') else 'text/javascript')
            if parts.port == 8001:
                if path == '/auth/me':
                    return request.fulfill(json=dict(id=3, role='admin', full_name='Description Admin', email='qa@example.invalid'))
                if path in ('/categories', '/brands'):
                    return request.fulfill(json=[lookup('Bông tai' if path == '/categories' else 'PNJ')])
                if path == '/admin/product-statistics':
                    return request.fulfill(json=dict(total=1, categories=1, low=1, out=0, hidden=0))
                if path in ('/products', '/admin/products'):
                    return request.fulfill(json=dict(items=[deepcopy(product)], total=1, page=1, page_size=100))
                if path in ('/products/1', '/admin/products/1'):
                    if request.request.method == 'PATCH':
                        payload = request.request.post_data_json
                        state['patches'].append(payload)
                        assert set(payload) == {'description'}, payload
                        if state['fail']:
                            return request.fulfill(status=503, json=dict(detail='Lỗi lưu mô tả giả lập'))
                        product.update(payload)
                    return request.fulfill(json=deepcopy(product))
                if path.endswith('/image'):
                    return request.fulfill(content_type='image/webp', body=(ROOT / 'frontend/assets/images/products/SP000001.webp').read_bytes())
                if path == '/cart':
                    return request.fulfill(json=dict(id=None, items=[], total_quantity=0, subtotal_vnd='0'))
                return request.fulfill(json={})
            if request.request.url.startswith(base):
                return request.continue_()
            return request.abort()

        page.route('**/*', route)
        admin_url = base + '/pages/admin/products.html'
        state['baseline'] = True
        page.goto(admin_url)
        page.locator('[data-edit="1"]').wait_for()
        page.locator('#lumiere-mgmt-ai').wait_for()
        selectors = ['#site-shell', '#site-footer', '.admin-side', '#lumiere-mgmt-ai']
        protected = {s: page.locator(s).inner_html().replace(' style=""', '') for s in selectors}
        state['baseline'] = False
        page.goto(admin_url)
        page.locator('[data-edit="1"]').wait_for()
        page.locator('#lumiere-mgmt-ai').wait_for()
        for selector, html in protected.items():
            assert page.locator(selector).inner_html().replace(' style=""', '') == html, selector
        page.locator('[data-edit="1"]').click()
        textarea = page.locator('textarea[name=description]')
        expect(textarea).to_have_value(product['description'])
        assert textarea.get_attribute('maxlength') == '5000'
        draft = 'Nội dung chỉnh sửa.\n<img src=x onerror="window.descriptionXSS=1">'
        textarea.fill(draft)
        page.locator('#pe-images-tab').click()
        page.locator('#pe-info-tab').click()
        expect(textarea).to_have_value(draft)
        state['fail'] = True
        page.locator('dialog [type=submit]').click()
        expect(page.locator('#create-product-error')).to_be_visible()
        expect(textarea).to_have_value(draft)
        state['fail'] = False
        page.locator('dialog [type=submit]').click()
        expect(page.locator('dialog')).to_have_count(0)
        assert product['description'] == draft
        page.locator('[data-edit="1"]').click()
        expect(textarea).to_have_value(draft)
        textarea.fill('Bản nháp sẽ hủy')
        page.locator('#cancel-create-product').click()
        assert product['description'] == draft
        assert len(state['patches']) == 2
        print('PASS: Admin text prefill, tabs, API failure/retry, description-only PATCH, cancel, protected UI', flush=True)

        detail_url = base + '/pages/product-detail.html?id=1'
        state['baseline'] = True
        page.goto(detail_url)
        page.locator('.detail-photo').wait_for()
        photo_before = page.locator('.detail-photo').bounding_box()
        state['baseline'] = False
        product['description'] = draft + '\n' + 'Mô tả dài ' * 450 + 'x' * 1000
        for width in (1440, 390, 320):
            page.set_viewport_size(dict(width=width, height=1000))
            page.goto(detail_url)
            description = page.locator('.product-description')
            expect(description).to_have_text(product['description'])
            assert description.locator('img,script').count() == 0
            assert page.evaluate('window.descriptionXSS || 0') == 0
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
            assert description.evaluate('e=>e.scrollHeight > e.clientHeight')
            if width == 1440:
                photo_after = page.locator('.detail-photo').bounding_box()
                assert (photo_before['width'], photo_before['height']) == (photo_after['width'], photo_after['height'])
            page.screenshot(path=str(out / f'detail-{width}.png'), full_page=True)
        product['description'] = None
        page.goto(detail_url)
        expect(page.locator('.product-description')).to_have_text('Mô tả sản phẩm đang được cập nhật.')
        assert not errors, errors
        print('PASS: API mapping, escaped XSS, newlines, long text scroll/wrap at 1440/390/320, fallback, unchanged photo dimensions', flush=True)
        browser.close()
    server.shutdown()


if __name__ == '__main__':
    main()
