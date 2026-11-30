"""Read-only continuation: public visibility, website/API, AI catalog and chat prices.

Only GETs and product-advice POST /ai/chat requests. No account login, commerce
mutation, price write, worker, model download, migration or lifecycle operation.
Preserves the prior failed verification and apply receipt as historical evidence.
"""
from decimal import Decimal as D
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import urllib.request
import urllib.error

ROOT=Path(__file__).resolve().parents[1]
WORK=ROOT/'.local-tmp/price-update-20261130'
DEST=WORK/'website-ai-continuation'
BASE='http://localhost:18080'

def dump(name,value):
    (DEST/name).write_text(json.dumps(value,ensure_ascii=False,indent=2,default=str),encoding='utf-8')
def get(path,body=None):
    request=urllib.request.Request(BASE+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(request,timeout=55) as response:
            raw=response.read().decode();status=response.status
    except urllib.error.HTTPError as error:status=error.code;raw=error.read().decode()
    try:value=json.loads(raw)
    except ValueError:value=raw
    return {'method':request.get_method(),'url':request.full_url,'status':status,'body':value}
def remote(code,payload=None,container='lumiere-rebuild-test-ai-api-1'):
    p=subprocess.run(['docker','exec','-i',container,'python','-B','-c',code],input=json.dumps(payload).encode(),capture_output=True,timeout=90)
    if p.returncode:raise RuntimeError('Read-only container probe failed')
    return json.loads(p.stdout)

CATALOG=r'''
import json,urllib.request,sys
sys.path.insert(0,'/srv')
from jewelry_agents.business_catalog import fetch_catalog
def get(path):
 with urllib.request.urlopen('http://business-api:8001'+path,timeout=15) as response:return {'status':response.status,'body':json.load(response)}
schema=get('/openapi.json')['body']
items=[];page=1
while True:
 data=get('/products?page='+str(page)+'&page_size=100')['body'];items.extend(data['items'])
 if len(items)>=data['total']:break
 page+=1
print(json.dumps({'routes':{k:list(v) for k,v in schema['paths'].items() if k in ('/products','/products/{id}')},'business_catalog':items,'ai_catalog':list(fetch_catalog().values())},ensure_ascii=False,default=str))
'''

def main():
    global DEST
    if len(sys.argv)>1:
        if len(sys.argv)!=3 or sys.argv[1]!='--attempt' or not sys.argv[2].isdigit():raise SystemExit('Expected --attempt NUMBER')
        DEST=DEST/('attempt-'+sys.argv[2]);DEST.mkdir(parents=True,exist_ok=True)
    DEST.mkdir(exist_ok=True)
    if (DEST/'acceptance.json').exists():raise SystemExit('Report exists; preserve evidence')
    plan=json.loads((WORK/'plan.json').read_text(encoding='utf-8'))
    after=json.loads((WORK/'postgres-after.json').read_text(encoding='utf-8'))
    live={r['id']:r for r in after['tables']['products']};approved={r['id']:r for r in plan['rows']}
    result={'passed':False,'checks':{},'chat':[],'errors':[]}
    def check(name,condition,detail=None):
        result['checks'][name]={'passed':bool(condition),'detail':detail}
        if not condition:result['errors'].append(name)
    try:
        failed=get('/api/products/1');dump('reproduced-404.json',failed)
        check('404_expected_hidden_product',failed['status']==404 and live[1]['is_visible'] is False,{'method':failed['method'],'url':failed['url'],'backend':'GET http://business-api:8001/products/1','reason':'ID 1 is hidden; public router filters is_visible=true'})
        runtime=get('/runtime-config.js');dump('runtime-config.json',runtime)
        check('runtime_same_origin',"window.location.origin + '/api'" in runtime['body'] and "window.location.origin + '/ai'" in runtime['body'])
        for path,name in [('/','home'),('/pages/products.html','catalog'),('/pages/product-detail.html?id=2','detail')]:
            response=get(path);dump(name+'-page.json',response);check(name+'_page',response['status']==200)
        items=[];page=1
        while True:
            response=get('/api/products?page='+str(page)+'&page_size=100')
            dump('api-page-'+str(page)+'.json',response)
            if response['status']!=200:raise ValueError('Catalog HTTP '+str(response['status']))
            data=response['body'];items.extend(data['items'])
            if len(items)>=data['total']:break
            if not data['items']:raise ValueError('Pagination incomplete')
            page+=1
        public={r['id']:r for r in items};expected={pid for pid,p in live.items() if p['is_visible']}
        check('public_identity_visibility',set(public)==expected and len(public)==len(items),{'public_total':len(items),'approved_visible':len(set(approved)&set(public)),'approved_hidden':sorted(set(approved)-set(public))})
        check('list_approved_prices',all(D(public[pid]['price_vnd'])==D(r['new']['sale_price']) for pid,r in approved.items() if pid in public),{'checked':len(set(approved)&set(public))})
        check('outside_visible_price_unchanged',all(D(p['price_vnd'])==D(live[pid]['sale_price']) for pid,p in public.items() if pid not in approved))
        representatives=[];seen=set()
        for r in plan['rows']:
            if r['id'] in public and live[r['id']]['stock']>0 and r['material'] not in seen:
                representatives.append(r);seen.add(r['material'])
        result['representatives']=[{'id':r['id'],'sku':r['sku'],'material':r['material'],'expected_price':r['new']['sale_price']} for r in representatives]
        for r in representatives:
            response=get('/api/products/'+str(r['id']));dump('detail-'+r['sku']+'.json',response)
            check('detail_'+r['sku'],response['status']==200 and D(response['body']['price_vnd'])==D(r['new']['sale_price']))
        catalogs=remote(CATALOG);dump('business-ai-catalogs.json',catalogs)
        direct={p['id']:p for p in catalogs['business_catalog']};ai={p['ProductID']:p for p in catalogs['ai_catalog']}
        check('runtime_routes',catalogs['routes']=={'/products':['get'],'/products/{id}':['get']},catalogs['routes'])
        check('business_direct_matches_proxy',direct==public)
        check('ai_catalog_prices',set(ai)==set(public) and all(D(p['Price'])==D(public[pid]['price_vnd']) for pid,p in ai.items()),{'products_checked':len(ai),'source':'fetch_catalog -> Business API'})
        dump('acceptance-progress.json',result)
        for r in representatives:
            query='Tìm sản phẩm '+r['sku']+' và cho biết giá bán hiện tại'
            response=get('/ai/chat',{'query':query,'top_k':1})
            dump('chat-'+r['sku']+'.json',response)
            body=response['body'];products=body.get('products',[]) if isinstance(body,dict) else []
            returned=[p for p in products if p.get('ProductID')==r['id']]
            correct=response['status']==200 and len(returned)==1 and D(str(returned[0].get('Price')))==D(r['new']['sale_price'])
            answer=body.get('answer','') if isinstance(body,dict) else ''
            # The public response must show the expected price, as well as return it in product data.
            digits=''.join(c for c in str(int(D(r['new']['sale_price']))) if c.isdigit())
            answer_price=digits in __import__('re').sub(r'[.,\s\u00a0]','',answer)
            check('chat_'+r['sku'],correct and answer_price,{'http_status':response['status'],'status':body.get('status') if isinstance(body,dict) else None})
            result['chat'].append({'sku':r['sku'],'material':r['material'],'price':r['new']['sale_price'],'passed':correct and answer_price,'answer':answer})
            dump('acceptance-progress.json',result)
            print(json.dumps({'chat':r['sku'],'passed':correct and answer_price},ensure_ascii=False),flush=True)
        result['passed']=not result['errors']
    except Exception as error:result['errors'].append(type(error).__name__+': '+str(error))
    dump('acceptance.json',result)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result['passed'] else 3

if __name__=='__main__':sys.exit(main())
