"""Chrome QA against synthetic API responses; no real accounts or database writes."""
from copy import deepcopy
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit, parse_qs
import sys
import zipfile
from product_visibility_browser_helpers import search_products

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'.local-tmp/browser-python'))
from playwright.sync_api import sync_playwright


def main():
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self,*args): pass
    server=ThreadingHTTPServer(('127.0.0.1',0),partial(Quiet,directory=str(ROOT/'frontend')))
    Thread(target=server.serve_forever,daemon=True).start()
    base=f'http://127.0.0.1:{server.server_port}'
    lookup=lambda name:dict(id=1,name=name)
    products=[dict(id=i,sku=f'TEST-{i:03}',barcode=str(i),name=f'Nhẫn thử nghiệm {i:02}',
        category=lookup('Nhẫn'),brand=lookup('LUMIÈRE'),material=lookup('Bạc 925'),gemstone=lookup('CZ'),
        collection=lookup('Classic'),weight='1.00',price_vnd=str(i*100000),stock=0 if i==23 else 5 if i<5 else 20,
        image_url=f'/products/{i}/image?v=1',is_visible=i!=22) for i in range(1,24)]
    state=dict(baseline=False,fail_list=False,fail_visibility=False,fail_image=False,uploads=0,patches=0,queries=[])
    out=ROOT/'.local-tmp/product-visibility';out.mkdir(exist_ok=True)
    baseline=zipfile.ZipFile(out/'baseline.zip').read('frontend/assets/js/backend-console.js')
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe',headless=True)
        page=browser.new_page(viewport=dict(width=1440,height=1000));errors=[]
        page.on('pageerror',lambda error:errors.append(str(error)))
        def route(r):
            url=r.request.url;parts=urlsplit(url);path=parts.path;method=r.request.method
            if state['baseline'] and path.endswith('/backend-console.js'):
                return r.fulfill(content_type='text/javascript',body=baseline)
            if parts.port==8001:
                if path.endswith('/image') and method=='GET':
                    return r.fulfill(content_type='image/webp',body=(ROOT/'frontend/assets/images/products/SP000001.webp').read_bytes())
                if path=='/auth/me':return r.fulfill(json=dict(id=3,role='admin',full_name='QA Admin',email='qa@example.invalid'))
                if path in ['/categories','/brands']:return r.fulfill(json=[lookup('Nhẫn' if path=='/categories' else 'LUMIÈRE')])
                if path=='/admin/product-statistics':return r.fulfill(json=dict(total=len(products),categories=1,low=sum(0<p['stock']<=10 for p in products),out=sum(p['stock']==0 for p in products),hidden=sum(not p['is_visible'] for p in products)))
                if path in ['/products','/admin/products'] and method=='GET':
                    if state['fail_list'] and path=='/admin/products':return r.fulfill(status=503,json=dict(detail='Lỗi API giả lập'))
                    q={k:v[0] for k,v in parse_qs(parts.query).items()};state['queries'].append(q)
                    rows=deepcopy(products)
                    if path=='/products':rows=[p for p in rows if p['is_visible']]
                    if q.get('visibility') in ['visible','hidden']:rows=[p for p in rows if p['is_visible']==(q['visibility']=='visible')]
                    if q.get('q'):rows=[p for p in rows if q['q'].lower() in p['name'].lower() or q['q'].lower() in p['sku'].lower() or q['q']==str(p['id'])]
                    if q.get('stock')=='low':rows=[p for p in rows if 0<p['stock']<=10]
                    if q.get('stock')=='out':rows=[p for p in rows if p['stock']==0]
                    if q.get('stock')=='available':rows=[p for p in rows if p['stock']>0]
                    if q.get('sort')=='price-desc':rows.sort(key=lambda p:-int(p['price_vnd']))
                    total=len(rows);number=int(q.get('page',1));size=int(q.get('page_size',100))
                    return r.fulfill(json=dict(items=rows[(number-1)*size:number*size],total=total,page=number,page_size=size))
                if path.endswith('/visibility'):
                    if state['fail_visibility']:return r.fulfill(status=500,json=dict(detail='Không thể lưu trạng thái giả lập'))
                    p=next(p for p in products if p['id']==int(path.split('/')[-2]));p['is_visible']=r.request.post_data_json['is_visible'];return r.fulfill(json=p)
                if path.endswith('/image') and method=='POST':
                    state['uploads']+=1
                    if state['fail_image']:return r.fulfill(status=503,json=dict(detail='Ảnh chưa lưu được'))
                    return r.fulfill(json=dict(product_id=1,image_url='/products/1/image?v=1'))
                if path.startswith('/admin/products/') and method=='PATCH':
                    state['patches']+=1;p=next(p for p in products if p['id']==int(path.rsplit('/',1)[1]));data=r.request.post_data_json
                    assert set(data)=={'name','sale_price','expected_sale_price'}
                    p.update(name=data['name'],price_vnd=data['sale_price']);return r.fulfill(json=p)
                if path=='/cart':return r.fulfill(json=dict(id=None,items=[],total_quantity=0,subtotal_vnd='0'))
                return r.fulfill(json={})
            if url.startswith(base):return r.continue_()
            return r.abort()
        page.route('**/*',route)
        url=base+'/pages/admin/products.html'
        state['baseline']=True;page.goto(url);page.locator('[data-edit="1"]').wait_for()
        page.screenshot(path=str(out/'before-1440.png'),full_page=True)
        page.locator('#lumiere-mgmt-ai').wait_for()
        selectors=['#site-shell','#site-footer','.admin-side','#lumiere-mgmt-ai']
        protected={s:page.locator(s).inner_html() for s in selectors}
        state['baseline']=False;page.goto(url)
        try:page.locator('.pv-management [data-edit="1"]').wait_for(timeout=10000)
        except Exception:
            print(page.locator('#page-content').inner_text());print(errors);raise
        page.locator('#lumiere-mgmt-ai').wait_for()
        for selector,html in protected.items():
            actual=page.locator(selector).inner_html()
            # Browser autofill may add an empty style attribute to text inputs.
            actual=actual.replace(' style=""','');html=html.replace(' style=""','')
            if actual!=html:
                import difflib
                print(''.join(difflib.unified_diff(html.splitlines(True),actual.splitlines(True))))
            assert actual==html,selector
        assert page.locator('[data-stat]').count()==5
        assert page.locator('[data-stat="total"]').inner_text()=='23'
        assert page.locator('#pv-filters').is_hidden()
        assert page.locator('.pv-management th').count()==6
        assert page.locator('tbody tr').count()==10
        assert page.locator('tbody tr:first-child button').count()==2
        assert page.locator('tbody td:first-child').first.evaluate("e=>getComputedStyle(e).display")=='table-cell'
        bounds=page.locator('tbody tr:first-child td').evaluate_all('els=>els.map(e=>e.getBoundingClientRect().bottom)')
        assert max(bounds)-min(bounds)<1,bounds
        actions=page.locator('tbody tr:first-child button').evaluate_all('els=>els.map(e=>({y:e.getBoundingClientRect().y,h:e.getBoundingClientRect().height}))')
        assert actions[0]==actions[1],actions
        page.screenshot(path=str(out/'after-1440.png'),full_page=True)
        # Reproduce the failed live assertion deterministically: the target row
        # already exists and waiting for it does not advance the debounce timer.
        from datetime import datetime, timedelta, timezone
        page.clock.install()
        page.clock.pause_at(datetime.now(timezone.utc) + timedelta(seconds=1))
        before = len(state['queries'])
        page.locator('#product-search').fill('10')
        page.locator('[data-edit="10"]').wait_for()
        assert page.locator('tbody tr').count() == 10
        assert len(state['queries']) == before
        print('REPRODUCED: old locator wait sees 10 stale rows before ID request', flush=True)
        search_products(page, '10', [10], advance=lambda: page.clock.run_for(250))
        search_products(page, 'TEST-003', [3], advance=lambda: page.clock.run_for(250))
        search_products(page, 'no-such-product', [], advance=lambda: page.clock.run_for(250))
        search_products(page, '', list(range(1,11)), total=23, advance=lambda: page.clock.run_for(250))
        page.clock.resume()
        print('PASS: ID/SKU/empty/no-match wait for matching response and settled DOM', flush=True)
        page.locator('#pv-next').click();page.wait_for_function("document.querySelector('#pv-page').textContent.includes('2 /')")
        search_products(page, 'TEST-003', [3])
        assert page.locator('tbody tr').count()==1
        assert page.locator('#pv-page').inner_text()=='Trang 1 / 1'
        page.locator('#pv-toggle').click();page.locator('#product-stock-filter').select_option('low');page.locator('#product-sort').select_option('price-desc');page.get_by_role('button',name='Áp dụng',exact=True).click()
        assert page.locator('#pv-filters').is_hidden()
        page.locator('#pv-toggle').click();assert page.locator('#product-stock-filter').input_value()=='low'
        page.locator('#pv-reset').click();assert page.locator('#product-search').input_value()=='TEST-003'
        page.locator('#pv-toggle').click();page.locator('#pv-clear').click();page.locator('[data-edit="1"]').wait_for()
        page.get_by_role('tab',name='Đã ẩn',exact=True).click();page.locator('[data-edit="22"]').wait_for()
        assert page.locator('tbody tr').count()==1
        page.locator('[data-visible="22"]').click();page.get_by_role('button',name='Xác nhận hiện',exact=True).click()
        page.wait_for_function("document.querySelector('[data-stat=hidden]').textContent==='0'")
        assert 'Không tìm thấy' in page.locator('tbody').inner_text()
        page.get_by_role('tab',name='Tất cả sản phẩm',exact=True).click();page.locator('[data-visible="1"]').wait_for()
        page.locator('[data-visible="1"]').click();state['fail_visibility']=True;page.get_by_role('button',name='Xác nhận ẩn',exact=True).click()
        page.locator('dialog [role=alert]').wait_for();assert products[0]['is_visible']
        state['fail_visibility']=False;page.get_by_role('button',name='Xác nhận ẩn',exact=True).click()
        page.wait_for_function("document.querySelector('[data-stat=hidden]').textContent==='1'")
        page.locator('[data-edit="1"]').click();page.locator('dialog').wait_for()
        page.locator('dialog input[name=name]').fill('Tên đã sửa trong bản nháp')
        page.get_by_role('tab',name='Hình ảnh sản phẩm',exact=True).click()
        page.get_by_role('tab',name='Thông tin sản phẩm',exact=True).click()
        assert page.locator('dialog input[name=name]').input_value()=='Tên đã sửa trong bản nháp'
        page.locator('dialog input[name=sale_price]').fill('120000')
        page.get_by_role('button',name='Lưu thay đổi',exact=True).click();page.wait_for_function("!document.querySelector('dialog')")
        assert products[0]['name']=='Tên đã sửa trong bản nháp';assert state['patches']==1
        # Upload and partial failure preserve server-confirmed info and allow retry.
        page.locator('[data-edit="1"]').click()
        page.locator('dialog input[name=name]').fill('Thông tin lưu trước ảnh')
        page.get_by_role('tab',name='Hình ảnh sản phẩm',exact=True).click()
        import base64
        png=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aC1sAAAAASUVORK5CYII=')
        page.locator('#pe-file').set_input_files(dict(name='qa.png',mimeType='image/png',buffer=png))
        state['fail_image']=True;page.get_by_role('button',name='Lưu thay đổi',exact=True).click()
        page.locator('#create-product-error').wait_for();assert 'Thông tin sản phẩm đã lưu' in page.locator('#create-product-error').inner_text()
        state['fail_image']=False;page.get_by_role('button',name='Lưu thay đổi',exact=True).click();page.wait_for_function("!document.querySelector('dialog')")
        assert state['uploads']==2
        for width in [1440,1280,1024,820,390,320]:
            page.set_viewport_size(dict(width=width,height=1000))
            assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'),width
            page.locator('[data-edit="1"]').click();page.locator('dialog').wait_for()
            assert page.locator('dialog').evaluate('e=>e.getBoundingClientRect().right<=innerWidth'),width
            page.get_by_role('tab',name='Thông tin sản phẩm',exact=True).focus()
            page.keyboard.press('ArrowRight')
            assert page.locator('#pe-images-tab').get_attribute('aria-selected')=='true'
            page.screenshot(path=str(out/f'editor-{width}.png'))
            page.get_by_role('button',name='Hủy bỏ',exact=True).click()
            page.locator('[data-visible="1"]').click()
            assert page.locator('dialog').evaluate('e=>e.getBoundingClientRect().right<=innerWidth'),width
            page.get_by_role('button',name='Hủy bỏ',exact=True).click()
            page.evaluate("() => {window.scrollTo(0,0);document.querySelector('.table-wrap').scrollLeft=0;document.querySelectorAll('.management-toast').forEach(e=>e.remove());}")
            page.evaluate('() => new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))')
            page.screenshot(path=str(out/f'responsive-{width}.png'),full_page=True)
        state['fail_list']=True;page.locator('#product-search').fill('API-error');page.locator('#pv-error').wait_for();assert page.locator('#pv-retry').is_visible()
        state['fail_list']=False;page.locator('#pv-retry').click();page.wait_for_function("document.querySelector('[aria-busy]').getAttribute('aria-busy')==='false'")
        assert 'Không tìm thấy' in page.locator('tbody').inner_text()
        assert not errors,errors
        browser.close()
    server.shutdown();print('PASS: protected shell, five KPIs, server filters/tabs/pages, six aligned columns, visibility/error/retry, editor tabs/info/images/partial failure, 1440/1280/1024/820/390/320 layouts')


if __name__=='__main__':main()
