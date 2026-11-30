"""Read-only Local smoke; order creation is covered on the isolated test DB."""
import json
from pathlib import Path
import sys
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'.local-tmp/browser-python'))
from playwright.sync_api import sync_playwright

BASE='http://127.0.0.1:18080'
OUT=ROOT/'output/buy-now-20261130'


def get(path):
    with urllib.request.urlopen(BASE+path,timeout=15) as response:
        return json.load(response)


def main():
    schema=get('/api/openapi.json')
    for name in ('CheckoutRequest','CheckoutQuoteRequest'):
        assert {'cart_item_ids','buy_now'} <= schema['components']['schemas'][name]['properties'].keys()
    products=get('/api/products?page=1&page_size=1')['items']
    ident=products[0]['id']
    result={'url':BASE,'errors':[],'checks':['Deployed Quote/order schemas contain the same cart and buy_now scopes'],
            'writes_attempted':[], 'shipping':get('/api/checkout/payment-methods')['shipping']}
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe',headless=True)
        page=browser.new_page()
        page.on('pageerror',lambda error:result['errors'].append(str(error)))
        def route(r):
            if r.request.method not in ('GET','HEAD','OPTIONS'):
                result['writes_attempted'].append(r.request.url)
                return r.abort()
            if not r.request.url.startswith(BASE+'/'):
                return r.abort()
            return r.continue_()
        page.route('**/*',route)
        for width in (1440,390):
            page.set_viewport_size({'width':width,'height':1000})
            page.goto(BASE+f'/pages/product-detail.html?id={ident}')
            page.locator('#detail-buy').wait_for()
            assert page.locator('#detail-add').count()==1
            page.goto(BASE+'/pages/checkout.html')
            page.locator('.empty-panel').wait_for()
            assert page.locator('#checkout-form').count()==0
            page.goto(BASE+'/pages/cart.html')
            page.locator('#page-content .empty-panel').wait_for()
            result['checks'].append(f'{width}: deployed detail/cart/checkout load; missing intent blocked')
        browser.close()
    assert not result['errors'] and not result['writes_attempted']
    assert result['shipping']=={'flat_fee_vnd':'30000','free_from_vnd':'2000000'}
    (OUT/'local-smoke.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    main()
