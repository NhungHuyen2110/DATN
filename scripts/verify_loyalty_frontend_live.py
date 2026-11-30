"""Read-only live smoke. All browser POST/PATCH/DELETE requests are blocked."""
import asyncio
import json
import sys
import os
from pathlib import Path
from urllib.request import urlopen
from urllib.error import HTTPError
from playwright.async_api import async_playwright, expect

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/os.getenv('LUMIERE_UI_OUTPUT','output/loyalty-ui-refinement')
BASE='http://localhost:18080'

async def main():
    deployed='--deployed' in sys.argv
    results={'mode':'deployed' if deployed else 'baseline','pages':[],'javascript_errors':[],'asset_errors':[],'blocked_mutations':[],'api':{}}
    schema=json.load(urlopen(BASE+'/api/openapi.json',timeout=15))
    results['api']['phase2_quote']='/checkout/quote' in schema['paths']
    results['api']['member_benefits']='/loyalty/member-benefits' in schema['paths']
    for path in ['/loyalty/me','/loyalty/transactions','/orders/my','/admin/customers','/admin/marketing/campaigns']:
        try:status=urlopen(BASE+'/api'+path,timeout=15).status
        except HTTPError as e:status=e.code
        results['api'][path]=status
        assert status in [401,403],(path,status)
    for path in ['/products?page=1&page_size=1','/checkout/payment-methods']:
        response=urlopen(BASE+'/api'+path,timeout=15);results['api'][path]=response.status;assert response.status==200
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',headless=True)
        context=await browser.new_context(viewport={'width':1440,'height':1000})
        async def guard(route):
            if route.request.method not in ['GET','HEAD','OPTIONS']:
                results['blocked_mutations'].append({'method':route.request.method,'path':route.request.url.split('?')[0]})
                return await route.abort()
            await route.continue_()
        await context.route('**/*',guard)
        page=await context.new_page()
        page.on('pageerror',lambda e:results['javascript_errors'].append(str(e)))
        def response(r):
            if r.status>=400 and ('.js' in r.url or '.css' in r.url):results['asset_errors'].append({'url':r.url,'status':r.status})
        page.on('response',response)
        for path in ['/index.html','/pages/products.html','/pages/product-detail.html?id=1','/pages/cart.html','/pages/checkout.html','/pages/account.html','/pages/login.html','/pages/contact.html','/pages/policies.html','/pages/admin/customers.html','/pages/admin/marketing.html']:
            r=await page.goto(BASE+path,wait_until='domcontentloaded')
            await expect(page.locator('main')).not_to_be_empty()
            if path.startswith('/pages/admin/'):
                await expect(page).to_have_url(BASE+'/pages/login.html')
            else:await page.wait_for_timeout(700)
            results['pages'].append({'path':path,'status':r.status,'final_url':page.url})
            assert r.status==200
            if deployed and path in ['/index.html','/pages/contact.html','/pages/checkout.html']:
                await expect(page.locator('#site-footer')).to_contain_text('lumiere.clientcare@gmail.com')
            if deployed and path=='/pages/account.html':
                await expect(page.locator('.page-heading h1')).to_have_text('Tài khoản của tôi')
        if deployed:
            # Check the deployed modules directly in a guest browser; API calls are read-only.
            await page.wait_for_function('Boolean(window.LUMIERE_API && window.LUMIERE_API.request)')
            result=await page.evaluate("""async () => {
              const a=await import('/assets/js/customer-loyalty.js?v=20261130p2');
              const b=await import('/assets/js/checkout-rewards.js?v=20261130p2');
              return {account:typeof a.account,order:typeof a.order,checkout:typeof b.checkoutRewards,phase2:await a.phase2()};
            }""")
            assert result=={'account':'function','order':'function','checkout':'function','phase2':False},result
            results['module_imports']=result
            await page.goto(BASE+'/pages/checkout.html');await expect(page.locator('#page-content')).to_contain_text('Đăng nhập')
            await page.screenshot(path=str(OUT/'live-checkout-guest.png'),full_page=True)
        await browser.close()
    assert not results['asset_errors'],results['asset_errors']
    if deployed:
        baseline=json.loads((OUT/'live-baseline.json').read_text(encoding='utf-8'))
        assert results['javascript_errors']==baseline['javascript_errors'],results['javascript_errors']
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/('live-deployed.json' if deployed else 'live-baseline.json')).write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(results,ensure_ascii=False,indent=2))

if __name__=='__main__':asyncio.run(main())
