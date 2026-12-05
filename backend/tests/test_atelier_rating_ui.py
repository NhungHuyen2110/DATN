"""Targeted browser tests: intercepted URLs only; reuse existing selection fixtures."""
import asyncio
import json
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'backend/tests'))
from test_atelier_image_ui import ImageUITests


class RatingUITests(unittest.IsolatedAsyncioTestCase):
    asyncTearDown=ImageUITests.asyncTearDown
    async def asyncSetUp(self):
        self.feedback_calls=[];self.fail_feedback=False;self.hold_images=False
        self.image_release=asyncio.Event()
        await ImageUITests.asyncSetUp(self)
        await self.page.clock.install()

    async def route(self,route):
        path=route.request.url.split('?')[0]
        if path.endswith('/feedback'):
            payload=route.request.post_data_json;self.feedback_calls.append((path,payload))
            if self.fail_feedback:
                self.fail_feedback=False;await route.abort('failed');return
            for run in self.runs:
                if run['id']=='newrun':run['feedback']=payload
            await route.fulfill(content_type='application/json',body=json.dumps(dict(payload,run_id='newrun')));return
        if path.endswith('/atelier-research.js'):
            await route.fulfill(content_type='text/javascript',body=(ROOT/'frontend/assets/js/atelier-research.js').read_text(encoding='utf-8'));return
        if '/admin/atelier/research' in path:
            from urllib.parse import urlsplit
            self.calls.append((route.request.method,urlsplit(route.request.url).path))
            if path.endswith('.csv'):
                await route.fulfill(content_type='text/csv',body='run_id\r\nanonymous\r\n');return
            data={'empty':False,'total':1,'statuses':{'succeeded':1},'average_rating':4,'rated':1,
                'average_latency_ms':None,'latency_samples':0,'rating_distribution':{'4':1},'categories':{'Nhẫn':1},
                'exact_duplicates':0,'near_duplicates':0,'similarity_samples':0,'resources':[],
                'feedback':[{'run_id':'anon','image_version':2,'category':'Nhẫn','rating':4,
                    'comment':'<img src=x onerror=alert(1)>','feedback_at':None}], 'feedback_limit':100,'feedback_has_more':False}
            await route.fulfill(content_type='application/json',body=json.dumps(data));return
        if path.endswith('/image') and self.hold_images:await self.image_release.wait()
        await ImageUITests.route(self,route)

    async def generated(self):
        await self.page.click('[data-exclusive-save]')
        await self.page.wait_for_function('document.querySelectorAll(".design-photo img").length===2 && !document.querySelector("[data-exclusive-save]").disabled && [...document.querySelectorAll(".design-photo img")].every(i=>i.complete && i.naturalWidth>0)')

    async def test_actual_load_delay_then_skip_and_history_no_popup(self):
        self.hold_images=True
        await self.page.click('[data-exclusive-save]')
        await self.page.wait_for_timeout(100)
        await self.page.clock.fast_forward(7000)
        self.assertEqual(await self.page.locator('dialog').count(),0)
        self.image_release.set()
        await self.page.wait_for_function('document.querySelectorAll(".design-photo img").length===2 && !document.querySelector("[data-exclusive-save]").disabled && [...document.querySelectorAll(".design-photo img")].every(i=>i.complete)')
        await self.page.clock.fast_forward(5000)
        self.assertEqual(await self.page.locator('dialog').count(),0)
        await self.page.clock.fast_forward(600)
        self.assertTrue(await self.page.locator('dialog').is_visible())
        await self.page.click('[data-feedback-skip]')
        await self.page.get_by_role('button',name='Chọn ảnh này',exact=True).click()
        await self.page.clock.fast_forward(7000)
        self.assertEqual(await self.page.locator('dialog').count(),0)
        await self.page.reload();await self.page.wait_for_function('window.workflowReady===true')
        await self.page.clock.fast_forward(7000)
        self.assertEqual(await self.page.locator('dialog').count(),0);self.assertEqual(self.feedback_calls,[])

    async def test_retry_frozen_payload_correct_version_and_rated_state(self):
        await self.generated();await self.page.clock.fast_forward(5600)
        await self.page.check('input[name=rating][value="5"]')
        await self.page.fill('textarea[name=comment]','Rất đẹp')
        self.fail_feedback=True
        await self.page.get_by_role('button',name='Gửi đánh giá',exact=True).click()
        await self.page.wait_for_function('document.querySelector("[data-feedback-message]").textContent.length>0')
        self.assertTrue(await self.page.locator('textarea[name=comment]').is_disabled())
        await self.page.get_by_role('button',name='Gửi đánh giá',exact=True).click()
        await self.page.wait_for_function('!document.querySelector("dialog")')
        self.assertEqual(len(self.feedback_calls),2);self.assertEqual(self.feedback_calls[0],self.feedback_calls[1])
        self.assertTrue(self.feedback_calls[0][0].endswith('/runs/newrun/feedback'))
        self.assertIn('Đã đánh giá 5/5',await self.page.locator('figcaption').last.inner_text())
        self.assertEqual(sum(method=='POST' and path.endswith('/regenerate') for method,path in self.calls),1)
        await self.page.reload();await self.page.wait_for_function('window.workflowReady===true')
        await self.page.clock.fast_forward(7000)
        self.assertEqual(await self.page.locator('dialog').count(),0)
        self.assertIn('Đã đánh giá 5/5',await self.page.locator('figcaption').last.inner_text())

    async def test_reset_and_unload_cancel_stale_timer(self):
        await self.generated()
        await self.page.evaluate('flow.reset()')
        await self.page.clock.fast_forward(7000)
        self.assertEqual(await self.page.locator('dialog').count(),0)
        await self.page.reload();await self.page.wait_for_function('window.workflowReady===true')
        # Loaded historical runs never prompt, even after pagehide.
        await self.page.evaluate('window.dispatchEvent(new Event("pagehide"))')
        await self.page.clock.fast_forward(7000)
        self.assertEqual(await self.page.locator('dialog').count(),0)

    async def test_selection_cancels_pending_prompt(self):
        await self.generated()
        await self.page.get_by_role('button',name='Chọn ảnh này',exact=True).click()
        await self.page.clock.fast_forward(7000)
        self.assertEqual(await self.page.locator('dialog').count(),0)

    async def test_unload_cancels_new_image_prompt(self):
        await self.generated()
        await self.page.evaluate('window.dispatchEvent(new Event("pagehide"))')
        await self.page.clock.fast_forward(7000)
        self.assertEqual(await self.page.locator('dialog').count(),0)
        self.assertEqual(self.feedback_calls,[])

    async def test_late_post_refresh_preserves_open_feedback_draft(self):
        self.pending=True
        await self.page.click('[data-exclusive-save]')
        for _ in range(50):
            if self.saved:break
            await asyncio.sleep(.02)
        self.saved.update(status='succeeded',stage='completed')
        self.runs.append(self.saved)
        await self.page.clock.fast_forward(2100)
        await self.page.wait_for_function('document.querySelectorAll(".design-photo img").length===2 && [...document.querySelectorAll(".design-photo img")].every(i=>i.complete)')
        await self.page.clock.fast_forward(5600)
        await self.page.fill('textarea[name=comment]','Giữ nguyên bản nháp')
        self.runs.remove(self.saved);self.release.set()
        await self.page.wait_for_function('!document.querySelector("[data-exclusive-save]").disabled')
        self.assertEqual(await self.page.locator('textarea[name=comment]').input_value(),'Giữ nguyên bản nháp')
        self.assertTrue(await self.page.locator('dialog').is_visible())

    async def test_admin_research_real_response_safe_comments_and_export(self):
        await self.page.evaluate('''async()=>{window.LUMIERE_API.me=async()=>({role:'admin'});
            const {mountResearch}=await import('/atelier-research.js');const root=document.createElement('section');
            document.body.append(root);mountResearch(root);}''')
        await self.page.wait_for_function('document.querySelector("[data-feedback] td")')
        self.assertIn('<img src=x',await self.page.locator('[data-feedback]').inner_text())
        self.assertEqual(await self.page.locator('[data-feedback] img').count(),0)
        self.assertIn('Chưa có dữ liệu',await self.page.locator('[data-kpis]').inner_text())
        await self.page.click('[data-export]')
        await self.page.wait_for_function('document.querySelector("[data-message]").textContent==="Đã xuất CSV."')
        self.assertTrue(any(path.endswith('/export.csv') for _,path in self.calls))


if __name__=='__main__':
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(RatingUITests)
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(not result.wasSuccessful())
