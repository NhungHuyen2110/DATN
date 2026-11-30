"""Manual authentication; ephemeral browser contexts, no credential export."""
import sys, json, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'.local-tmp/browser-python'))
from playwright.sync_api import sync_playwright, expect
BASE='http://localhost:18080'
OUT=ROOT/'output/chatbot-policy-20261130/manual-readonly.json'
result={'pages':[], 'blocked_mutations':[], 'manual_authentication':True}

with sync_playwright() as pw:
    browser=pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=False)
    try:
        for role,paths in [('customer',['/pages/account.html#membership']),('admin',['/pages/admin/customers.html','/pages/admin/marketing.html'])]:
            ctx=browser.new_context(viewport={'width':1440,'height':1000})
            def guard(route):
                req=route.request
                path=req.url.split(BASE)[-1]
                if not req.url.startswith(BASE+'/') or (req.method not in ('GET','HEAD','OPTIONS') and not (req.method=='POST' and path=='/api/auth/login')):
                    result['blocked_mutations'].append({'method':req.method,'path':path});return route.abort()
                return route.continue_()
            ctx.route('**/*',guard)
            page=ctx.new_page()
            page.goto(BASE+'/pages/login.html')
            page.bring_to_front()
            print('MANUAL_LOGIN_REQUIRED '+role,flush=True)
            deadline=time.monotonic()+600
            while time.monotonic()<deadline:
                page.wait_for_timeout(1500)
                response=ctx.request.get(BASE+'/api/auth/me')
                if response.status==200 and response.json().get('role')==role:break
            else:
                print('MANUAL_LOGIN_TIMEOUT '+role,flush=True);break
            print('MANUAL_LOGIN_READY '+role,flush=True)
            for path in paths:
                item={'role':role,'path':path,'errors':[],'http_errors':[]}
                def error(e):item['errors'].append(e.stack)
                def response(r):
                    if r.status>=400:item['http_errors'].append({'status':r.status,'path':r.url.split(BASE)[-1]})
                page.on('pageerror',error);page.on('response',response)
                r=page.goto(BASE+path,wait_until='networkidle');page.wait_for_timeout(1000)
                item.update(status=r.status,final_url=page.url)
                assert '/login.html' not in page.url
                if role=='customer':
                    expect(page.locator('.membership-card')).to_contain_text('PRO',timeout=20000)
                    expect(page.locator('[data-benefits]')).to_contain_text('PRO10')
                    item['pro_membership_and_benefit']=True
                elif 'customers' in path:
                    expect(page.locator('#customer-search')).to_be_visible(timeout=20000)
                    item['customer_table_visible']=page.locator('table').count()>0
                else:
                    expect(page.locator('main')).to_contain_text('Marketing',timeout=20000)
                    item['marketing_loaded']=True
                item['passed']=not item['errors'] and not item['http_errors']
                result['pages'].append(item)
                OUT.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
                print('READONLY_CHECK '+role+' '+path+' '+str(item['passed']),flush=True)
                page.remove_listener('pageerror',error);page.remove_listener('response',response)
            # Keep contexts in memory until the checks finish; never serialize storage.
        print('MANUAL_CHECKS_FINISHED',flush=True)
    finally:
        browser.close()
