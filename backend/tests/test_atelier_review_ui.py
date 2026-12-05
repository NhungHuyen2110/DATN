"""Actual customer/Admin modules with every browser URL intercepted."""
import asyncio
import io
import json
from pathlib import Path
import sys
import unittest
from urllib.parse import urlsplit,parse_qs

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'.local-tmp/browser-python'))
from playwright.async_api import async_playwright
from PIL import Image


class ReviewUI(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.pw=await async_playwright().start();self.browser=await self.pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
        self.page=await self.browser.new_page();self.calls=[];self.errors=[];self.page.on('pageerror',lambda e:self.errors.append(str(e)))
        await self.page.add_init_script("window.fetchOptions=[];const originalFetch=window.fetch;window.fetch=(url,options)=>{window.fetchOptions.push({url:String(url),credentials:options?.credentials,cache:options?.cache});return originalFetch(url,options)};")
        self.role='customer';self.empty=False;self.fail=False;self.conflict=False;self.hold=False;self.release=asyncio.Event()
        self.design=dict(id='design1',status='ready',proposal={'design_name':'<img src=x onerror=alert(1)>','description':'Private idea'},requirements={'size':'verified'},
            selected_generation_id='image1',estimated_price_vnd='31',confirmed_price_vnd=None,pricing_snapshot={'status':'estimated','sha256':'a'*64,'policy_version':'SYNTHETIC_ONLY','limitations':'Fixture only',
                'components':[{'label':'Material','quantity':'1','unit':'gram','unit_price_vnd':'31','amount_vnd':'31'}]},
            submission_revision=0,submission_history=[],can_estimate=False,can_submit=True)
        self.runs=[dict(id='image1',kind='image',status='succeeded',version=2,image={'delivery':'/atelier/v1/runs/image1/image'},feedback={'rating':5,'comment':'<script>bad</script>'})]
        buf=io.BytesIO();Image.new('RGB',(8,8),'silver').save(buf,format='WEBP');self.raw=buf.getvalue()
        await self.page.route('**/*',self.route)

    async def asyncTearDown(self):
        self.release.set();await self.browser.close();await self.pw.stop();self.assertEqual(self.errors,[])

    async def route(self,route):
        req=route.request;path=urlsplit(req.url).path;self.calls.append((req.method,path,req.post_data_json if req.post_data else None,req.headers))
        if path=='/atelier':
            html='''<form id="brief"></form><section id="root"><div data-exclusive-body></div><p data-exclusive-status></p><button data-exclusive-create>Create</button><button data-exclusive-save>Image</button></section><script type="module">
            import {mountImageWorkflow} from '/design-atelier-images.js';window.LUMIERE_API={base:location.origin};
            window.flow=mountImageWorkflow(document.querySelector('#root'),{form:document.querySelector('form'),customerId:1,account:async()=>{},render:()=>'<div class="design-visual"></div>'});
            </script>'''
            await route.fulfill(content_type='text/html',body=html);return
        if path.endswith('/capabilities'):
            await route.fulfill(content_type='application/json',body=json.dumps({'persistence_enabled':True,'content_enabled':False,'image_enabled':False}));return
        if path in ('/account','/admin'):
            module='admin-designs' if path=='/admin' else 'customer-designs';fn='mountAdminDesigns' if path=='/admin' else 'mountDesigns'
            html=f'''<div id="root"></div><script type="module">import {{{fn}}} from '/{module}.js';window.LUMIERE_API={{base:location.origin,me:async()=>({{id:1,role:'{self.role}'}})}};
                const app={fn}(document.querySelector('#root'),1);window.app=app;{'app.render();' if path=='/account' else ''}window.addEventListener('hashchange',()=>app?.render?.());</script>'''
            await route.fulfill(content_type='text/html',body=html);return
        if path.endswith('.js'):
            file=ROOT/'frontend/assets/js'/path.lstrip('/')
            if file.exists():await route.fulfill(content_type='text/javascript',body=file.read_text(encoding='utf-8'));return
        if path.endswith('/image') or '/images/' in path:
            await route.fulfill(content_type='image/webp',body=self.raw);return
        if '/admin/atelier/research' in path:
            data={'empty':True,'total':0,'statuses':{},'average_rating':None,'rated':0,'resources':[],'feedback':[],'feedback_limit':100}
            await route.fulfill(content_type='application/json',body=json.dumps(data));return
        if self.fail:
            await route.fulfill(status=503,content_type='application/json',body='{}');return
        if req.method=='POST':
            if self.hold:await self.release.wait()
            if self.conflict:await route.fulfill(status=409,content_type='application/json',body='{}');return
            if path.endswith('/estimate'):
                data={'status':'pricing_unavailable','missing':['approved_pricing_policy'],'sha256':'a'*64,'total_vnd':None,'components':[],'policy_version':None}
                self.design.update(pricing_snapshot=data,can_estimate=False,can_submit=True)
            elif path.endswith('/submit'):
                self.design.update(status='submitted',submission_revision=1,can_submit=False);data={'status':'submitted','submission_revision':1}
            elif path.endswith('/review'):
                body=req.post_data_json;self.design.update(status=body['decision'],review_note=body['note'],confirmed_price_vnd=body.get('official_price_vnd'));data={'status':body['decision']}
            else:data={'saved':True}
        elif path in ('/atelier/v1/designs','/admin/atelier/designs'):
            data={'designs':[] if self.empty else [{**self.design,'created_at':'2026-12-03T00:00:00Z'}],'has_more':False}
        else:data={'design':self.design,'runs':self.runs,'review_images':[{'run_id':'image1','version':2,'delivery':'/admin/atelier/designs/design1/images/image1'}]}
        await route.fulfill(content_type='application/json',body=json.dumps(data))

    async def open_detail(self,admin=False):
        if admin:self.role='admin';self.design.update(status='submitted',submission_revision=1)
        await self.page.goto('https://review.test/'+('admin#requests/design1' if admin else 'account#designs/design1'))
        await self.page.wait_for_selector('.design-information')

    async def test_customer_list_empty_error_and_no_demo(self):
        self.empty=True;await self.page.goto('https://review.test/account#designs');await self.page.get_by_text('Chưa có thiết kế đã lưu.').wait_for()
        self.fail=True;await self.page.reload();await self.page.get_by_text('Chức năng hiện chưa được bật',exact=False).wait_for()
        self.fail=False;await self.page.get_by_role('button',name='Tải lại',exact=True).click();await self.page.get_by_text('Chưa có thiết kế đã lưu.').wait_for()
        self.assertNotIn('demo',(await self.page.locator('#root').inner_text()).lower())

    async def test_customer_actual_contract_images_feedback_safe_text_and_prices(self):
        await self.open_detail();await self.page.wait_for_selector('img[src^="blob:"]')
        self.assertEqual(await self.page.locator('img').count(),1)
        self.assertIn('<img src=x',await self.page.locator('h3').inner_text());self.assertIn('<script>bad</script>',await self.page.locator('figure').inner_text())
        self.assertIn('Giá dự kiến: 31 VNĐ · Giá chính thức: Chưa xác định',await self.page.locator('.design-price').inner_text())
        options=await self.page.evaluate("window.fetchOptions.find(x=>x.url.endsWith('/image'))")
        self.assertEqual((options['credentials'],options['cache']),('include','no-store'))
        await self.page.get_by_role('button',name='Lưu thiết kế',exact=True).click();await self.page.get_by_text('Thiết kế đã được lưu trên tài khoản.').wait_for()
        self.assertEqual([r[2] for r in self.calls if r[1].endswith('/save')],[{}])

    async def test_duplicate_submit_disabled_loading_and_exact_payload(self):
        await self.open_detail();self.hold=True
        await self.page.get_by_role('button',name='Gửi Admin duyệt',exact=True).click()
        self.assertTrue(await self.page.get_by_role('button',name='Gửi Admin duyệt',exact=True).is_disabled())
        self.assertEqual(await self.page.locator('[aria-busy="true"]').count(),1)
        self.release.set();await self.page.get_by_text('Chờ duyệt',exact=True).wait_for()
        submits=[r for r in self.calls if r[1].endswith('/submit')];self.assertEqual(len(submits),1)
        self.assertEqual(submits[0][2],{'expected_submission_revision':0,'selected_generation_id':'image1','pricing_sha256':'a'*64})
        self.assertTrue(await self.page.get_by_role('button',name='Gửi Admin duyệt',exact=True).is_disabled())

    async def test_manual_quote_snapshot_enables_submit_and_conflict_is_visible(self):
        self.design.update(estimated_price_vnd=None,pricing_snapshot=None,can_estimate=True,can_submit=False)
        await self.open_detail();self.assertTrue(await self.page.get_by_role('button',name='Gửi Admin duyệt',exact=True).is_disabled())
        await self.page.get_by_role('button',name='Tính giá dự kiến',exact=True).click();await self.page.get_by_text('Cần Admin báo giá thủ công',exact=False).wait_for()
        self.assertFalse(await self.page.get_by_role('button',name='Gửi Admin duyệt',exact=True).is_disabled())
        self.conflict=True;await self.page.get_by_role('button',name='Lưu thiết kế',exact=True).click();await self.page.get_by_text('Dữ liệu đã thay đổi',exact=False).wait_for()

    async def test_admin_approve_exact_contract_private_image_and_research_preserved(self):
        await self.open_detail(admin=True);await self.page.wait_for_selector('img[src^="blob:"]');self.assertEqual(await self.page.get_by_text('Atelier Research',exact=True).count(),1)
        await self.page.get_by_label('Giá chính thức (VND)',exact=True).fill('100')
        await self.page.get_by_label('Khả năng chế tác / lý do quyết định',exact=True).fill('Manufacturable <script>bad</script>')
        self.hold=True;await self.page.get_by_role('button',name='Phê duyệt và xác nhận giá',exact=True).click()
        self.assertTrue(await self.page.get_by_role('button',name='Từ chối',exact=True).is_disabled())
        self.release.set();await self.page.locator('.design-state').filter(has_text='Đã phê duyệt').wait_for()
        body=[r[2] for r in self.calls if r[1].endswith('/review')];self.assertEqual(body,[{'submission_revision':1,'decision':'approved','note':'Manufacturable <script>bad</script>','official_price_vnd':'100'}])
        self.assertIn('Giá chính thức: 100 VNĐ',await self.page.locator('.design-price').inner_text());self.assertEqual(await self.page.locator('.design-review-note script').count(),0)
        self.assertTrue(any('/admin/atelier/designs/design1/images/image1'==r[1] for r in self.calls))

    async def test_admin_queue_filters_and_customer_role_guard(self):
        self.role='admin';await self.page.goto('https://review.test/admin#requests');await self.page.get_by_text('Dự kiến:',exact=False).wait_for()
        await self.page.locator('form').first.locator('[name=status]').select_option('submitted');await self.page.locator('form').first.locator('[name=category]').select_option('1')
        await self.page.get_by_role('button',name='Lọc yêu cầu',exact=True).click();await self.page.wait_for_timeout(100)
        self.role='customer';await self.page.reload();await self.page.get_by_text('Chỉ Admin được xét duyệt thiết kế.',exact=True).wait_for()
        self.assertEqual(sum(r[0]=='POST' for r in self.calls),0)

    async def test_atelier_actual_module_management_keeps_priced_selection_disabled(self):
        self.runs[0].update(design_id='design1',stage='completed');self.runs[0]['image'].update(width=8,height=8)
        await self.page.goto('https://review.test/atelier');await self.page.get_by_role('button',name='Lưu thiết kế',exact=True).wait_for()
        self.assertTrue(await self.page.get_by_role('button',name='Ảnh đang chọn',exact=True).is_disabled())
        await self.page.get_by_role('button',name='Lưu thiết kế',exact=True).click();await self.page.get_by_text('Thiết kế đã được lưu trên tài khoản.').wait_for()
        self.assertTrue(await self.page.get_by_role('button',name='Ảnh đang chọn',exact=True).is_disabled())
        await self.page.get_by_role('button',name='Gửi Admin duyệt',exact=True).click();await self.page.get_by_text('Chờ duyệt',exact=True).wait_for()
        self.assertTrue(await self.page.locator('[data-exclusive-save]').is_disabled())


if __name__=='__main__':unittest.main(verbosity=2)
