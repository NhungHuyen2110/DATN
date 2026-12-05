"""Isolated browser fixtures: every URL intercepted; no service/provider calls."""
import asyncio
import io
import json
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'.local-tmp/browser-python'))
from playwright.async_api import async_playwright
from PIL import Image


class ImageUITests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.pw=await async_playwright().start()
        self.browser=await self.pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
        self.page=await self.browser.new_page()
        self.calls=[];self.errors=[];self.page.on('pageerror',lambda e:self.errors.append(str(e)))
        self.capabilities={'persistence_enabled':True,'content_enabled':True,'image_enabled':True}
        self.design={'id':'design1','proposal':{'design_name':'Synthetic concept'},'selected_generation_id':'image1'}
        self.runs=[{'id':'content1','design_id':'design1','kind':'content','status':'succeeded','stage':'completed','version':1},
                   {'id':'image1','design_id':'design1','kind':'image','status':'succeeded','stage':'completed','version':2,
                    'image':{'width':64,'height':64},'similarity':None}]
        self.failed=False;self.pending=False;self.exclusive=False;self.release=asyncio.Event();self.saved=None;self.polls=0
        buffer=io.BytesIO();Image.new('RGB',(64,64),'silver').save(buffer,format='WEBP');self.image=buffer.getvalue()
        await self.page.route('**/*',self.route)
        await self.page.goto('https://atelier.test/')
        await self.page.wait_for_function('window.workflowReady === true')

    async def asyncTearDown(self):
        self.release.set();await self.browser.close();await self.pw.stop()
        self.assertEqual(self.errors,[])

    async def route(self,route):
        from urllib.parse import urlsplit
        path=urlsplit(route.request.url).path
        self.calls.append((route.request.method,path))
        if path=='/':
            html='''<form id="form"><input name="category" value="1"></form><section id="panel"><div data-exclusive-body></div><p data-exclusive-status role="status"></p><button type="button" data-exclusive-create>Create</button><button type="button" data-exclusive-save>Image</button></section><script type="module">
            import {mountImageWorkflow,stageText} from '/module.js';
            window.stageText=stageText;window.LUMIERE_API={base:location.origin};
            const form=document.querySelector('form');form.atelierIntent={save:async()=>{},state:()=>({expected_revision:1,session_binding:'SYNTHETIC'})};
            window.flow=mountImageWorkflow(document.querySelector('#panel'),{form,customerId:1,account:async()=>{},render:p=>'<div class="design-concept"><div class="design-visual"></div><h3>'+p.design_name+'</h3></div>'});
            flow.ready.then(()=>window.workflowReady=true);
            </script>'''
            if self.exclusive:
                html='''<form id="form"><input name="category" value="1"></form><section id="atelier-panel-exclusive"><div data-exclusive-body></div><p data-exclusive-status role="status"></p><button type="button" data-exclusive-create>Create</button><button type="button" data-exclusive-save>Image</button><button data-exclusive-edit>Edit</button><a data-exclusive-saved></a></section><script type="module">
                import {mountExclusive} from '/design-atelier-exclusive.js';
                window.LUMIERE_API={base:location.origin,me:async()=>({id:1,role:'customer'})};
                const form=document.querySelector('form');form.atelierIntent={save:async()=>{},state:()=>({expected_revision:1,session_binding:'SYNTHETIC'})};
                new MutationObserver(()=>{if(document.querySelector('.design-photo img')?.src.startsWith('blob:'))window.workflowReady=true}).observe(document.body,{subtree:true,childList:true,attributes:true});
                mountExclusive(document,{form,customerId:1,edit:()=>{},getReference:()=>null});
                </script>'''
            await route.fulfill(content_type='text/html',body=html);return
        if path in ('/module.js','/design-atelier-images.js','/design-atelier-exclusive.js','/design-demo.js'):
            source='design-atelier-images.js' if path=='/module.js' else path.lstrip('/')
            await route.fulfill(content_type='text/javascript',body=(ROOT/'frontend/assets/js'/source).read_text(encoding='utf-8'));return
        data=None;status=200
        if path=='/atelier/v1/capabilities':data=self.capabilities
        elif path=='/atelier/v1/designs' and route.request.method=='GET':data={'designs':[{'id':'design1'}]}
        elif path in ('/atelier/v1/designs/design1','/atelier/v1/designs/design2'):data={'design':self.design,'runs':self.runs}
        elif path.endswith('/image') or '/images/' in path:
            await route.fulfill(content_type='image/webp',body=self.image);return
        elif path.endswith('/selected-image'):
            self.design['selected_generation_id']=route.request.post_data_json['run_id'];data={'selected_generation_id':self.design['selected_generation_id']}
        elif route.request.method=='POST':
            kind='content' if path=='/atelier/v1/designs' else 'image'
            self.saved={'id':'newrun','design_id':'design1','kind':kind,'status':'running' if self.pending else 'unknown' if self.failed else 'succeeded',
                        'stage':'provider' if self.pending else 'unknown' if self.failed else 'completed','version':3,
                        'image':{'width':64,'height':64},'similarity':{'near_duplicate':True,'exact_duplicate':False}}
            if self.pending:await self.release.wait();self.saved.update(status='succeeded',stage='completed')
            if kind=='content':
                self.design={'id':'design2','proposal':{'design_name':'New content'},'selected_generation_id':None}
                self.saved['design_id']='design2';self.runs=[]
            self.runs.append(self.saved);data={'run':self.saved}
            if self.failed:status=503
        elif '/requests/' in path:
            self.polls+=1;data={'run':self.saved} if self.saved else None;status=200 if data else 404
        elif path=='/atelier/v1/runs/newrun':data={'run':self.saved}
        else:raise AssertionError('Unexpected fixture URL: '+path)
        await route.fulfill(status=status,content_type='application/json',body=json.dumps(data))

    async def test_restore_authenticated_history_and_version_selection(self):
        self.assertEqual(await self.page.locator('.design-photo img').count(),1)
        self.assertTrue(await self.page.locator('.design-photo img').evaluate('(el)=>el.src.startsWith("blob:")'))
        await self.page.click('[data-exclusive-save]')
        await self.page.wait_for_function('document.querySelectorAll(".design-photo img").length===2')
        self.assertIn('gần giống',await self.page.locator('[data-exclusive-body]').inner_text())
        self.assertEqual(self.design['selected_generation_id'],'image1')
        await self.page.get_by_role('button',name='Chọn ảnh này',exact=True).click()
        await self.page.wait_for_function('document.querySelectorAll("button[aria-pressed=true]").length===1')
        self.assertEqual(self.design['selected_generation_id'],'newrun')
        self.assertEqual(sum(method=='POST' and path.endswith('/regenerate') for method,path in self.calls),1)
        await self.page.reload();await self.page.wait_for_function('window.workflowReady===true')
        self.assertEqual(await self.page.locator('.design-photo img').count(),2)

    async def test_failed_regeneration_keeps_selected_image_no_retry(self):
        self.failed=True;await self.page.click('[data-exclusive-save]')
        await self.page.wait_for_function('document.querySelector("[data-exclusive-status]").textContent.includes("chưa xác định")')
        self.assertEqual(await self.page.locator('.design-photo img').count(),1)
        self.assertEqual(self.design['selected_generation_id'],'image1')
        self.assertTrue(await self.page.locator('[data-exclusive-save]').is_disabled())
        self.assertEqual(sum(method=='POST' for method,_ in self.calls),1)

    async def test_actual_stage_duplicate_submit_and_unload_cleanup(self):
        self.pending=True
        await self.page.click('[data-exclusive-create]')
        await self.page.wait_for_function('document.querySelector("[data-exclusive-create]").disabled')
        await self.page.locator('[data-exclusive-create]').dispatch_event('click')
        await self.page.wait_for_timeout(2200)
        self.assertIn('truy xuất dữ liệu',await self.page.locator('[data-exclusive-status]').inner_text())
        self.assertNotIn('%',await self.page.locator('[data-exclusive-status]').inner_text())
        self.assertEqual(sum(method=='POST' for method,_ in self.calls),1)
        await self.page.evaluate('window.dispatchEvent(new Event("pagehide"))')
        before=self.polls;await self.page.wait_for_timeout(2300);self.assertEqual(self.polls,before)
        self.release.set()

    async def test_evidence_stage_labels_and_disabled_capability(self):
        labels=await self.page.evaluate('''() => ['reservation','provider','validation','storage','completed','unknown'].map(stage=>stageText({kind:'image',stage,status:stage==='completed'?'succeeded':stage==='unknown'?'unknown':'running'}))''')
        self.assertIn('chờ',labels[0]);self.assertIn('tạo hình',labels[1]);self.assertEqual(labels[2],labels[3])
        self.capabilities.update(content_enabled=False,image_enabled=False)
        await self.page.reload();await self.page.wait_for_function('window.workflowReady===true')
        self.assertTrue(await self.page.locator('[data-exclusive-create]').is_disabled())
        self.assertTrue(await self.page.locator('[data-exclusive-save]').is_disabled())
        self.assertEqual(sum(method=='POST' for method,_ in self.calls),0)

    async def test_new_content_does_not_display_previous_design_image(self):
        await self.page.click('[data-exclusive-create]')
        await self.page.wait_for_function('document.querySelector("h3")?.textContent==="New content"')
        self.assertEqual(await self.page.locator('.design-photo img').count(),0)
        self.assertEqual(self.design['selected_generation_id'],None)

    async def test_existing_exclusive_entry_uses_persisted_workflow(self):
        self.exclusive=True
        self.design['proposal']={'persistence':'postgresql','category_id':1,'design_name':'Frozen proposal',
            'description':'Synthetic persisted content','reference_products':[],
            'specifications':{'customer_form':{'category':'1'}},'material':{'name':'Silver'},
            'gemstone':{'name':None,'stone_free_requested':True},'visual_style':{'text':'Synthetic style'},
            'personalization':{'reason':'Synthetic reason'},'private_requirements':[],'evidence_citations':[]}
        await self.page.reload();await self.page.wait_for_function('window.workflowReady===true')
        self.assertEqual(await self.page.locator('h3').inner_text(),'Frozen proposal')
        self.assertEqual(await self.page.locator('.design-photo img').count(),1)
        self.assertFalse(any(path=='/atelier/generation-schema' for _,path in self.calls))
        self.assertFalse(await self.page.locator('[data-exclusive-save]').is_disabled())


if __name__=='__main__':unittest.main(verbosity=2)
