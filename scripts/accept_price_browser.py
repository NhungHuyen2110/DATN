"""Guest browser price checks; abort every non-GET/HEAD request."""
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'.local-tmp/browser-python'))
from playwright.sync_api import sync_playwright

WORK=ROOT/'.local-tmp/price-update-20261130'
DEST=WORK/'website-ai-continuation'

def main():
    global DEST
    if len(sys.argv)>1:
        if len(sys.argv)!=3 or sys.argv[1]!='--attempt' or not sys.argv[2].isdigit():raise SystemExit('Expected --attempt NUMBER')
        DEST=DEST/('browser-attempt-'+sys.argv[2]);DEST.mkdir(parents=True,exist_ok=True)
    plan=json.loads((WORK/'plan.json').read_text(encoding='utf-8'))
    expected={r['id']:int(r['new']['sale_price']) for r in plan['rows']}
    reps=[2,3,4,5,10]
    result={'passed':False,'catalog':{},'details':[],'mutating_requests':[],'errors':[]}
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe',headless=True)
        try:
            context=browser.new_context(viewport={'width':1360,'height':950})
            def route(request_route):
                request=request_route.request
                if request.method not in ('GET','HEAD'):
                    result['mutating_requests'].append({'method':request.method,'url':request.url})
                    request_route.abort()
                else:request_route.continue_()
            context.route('**/*',route)
            page=context.new_page()
            page.goto('http://localhost:18080/pages/products.html',wait_until='domcontentloaded',timeout=45000)
            page.wait_for_selector('#catalog-results .catalog-card',timeout=45000)
            rows=page.evaluate('window.LUMIERE_PRODUCTS.map(p=>({id:p.id,price:p.price}))')
            approved=[r for r in rows if r['id'] in expected]
            assert len(approved)==499 and all(r['price']==expected[r['id']] for r in approved)
            assert all(r['id']!=1 for r in rows)
            cards=page.locator('#catalog-results .catalog-card')
            checked=0
            for n in range(cards.count()):
                card=cards.nth(n);link=card.locator('h3 a').get_attribute('href');pid=int(re.search(r'id=(\d+)',link)[1])
                price=int(re.sub(r'\D','',card.locator('.meta > strong').inner_text()))
                if pid in expected:assert price==expected[pid];checked+=1
            result['catalog']={'mapped_approved_prices':len(approved),'rendered_cards_checked':checked,'hidden_id_1_absent':True}
            page.screenshot(path=str(DEST/'catalog.png'),full_page=False)
            for pid in reps:
                page.goto('http://localhost:18080/pages/product-detail.html?id='+str(pid),wait_until='domcontentloaded',timeout=45000)
                page.wait_for_selector('.product-title',timeout=45000)
                text=page.locator('#page-content .two-col section > .price').inner_text()
                actual=int(re.sub(r'\D','',text));assert actual==expected[pid]
                result['details'].append({'id':pid,'displayed_price':text,'passed':True})
            page.screenshot(path=str(DEST/'detail.png'),full_page=False)
            assert not result['mutating_requests']
            result['passed']=True
        except Exception as error:result['errors'].append(type(error).__name__+': '+str(error))
        finally:browser.close()
    (DEST/'browser-acceptance.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result['passed'] else 3

if __name__=='__main__':sys.exit(main())
