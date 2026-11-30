"""Read-only preflight and acceptance against the sealed approved price plan."""
import argparse
import csv
from decimal import Decimal as D
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]
WORK=ROOT/'.local-tmp/price-update-20261130'
spec=importlib.util.spec_from_file_location('capture',ROOT/'scripts/capture_price_audit.py')
capture=importlib.util.module_from_spec(spec);spec.loader.exec_module(capture)

def read(path):return json.loads(path.read_text(encoding='utf-8'))
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def canonical(rows):return sorted(json.dumps(r,sort_keys=True,ensure_ascii=False) for r in rows)
def dump(path,obj):path.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
def remote(container,code,payload=None):
    r=subprocess.run(['docker','exec','-i',container,'python','-B','-c',code],input=json.dumps(payload).encode(),capture_output=True,timeout=100)
    if r.returncode:raise RuntimeError('Read-only verification failed: '+container+' ('+r.stderr.decode(errors='replace')[-300:]+')')
    return json.loads(r.stdout)

AI_CATALOG=r'''
import sys,json
from jewelry_agents.business_catalog import fetch_catalog
plan=json.load(sys.stdin);actual=fetch_catalog()
print(json.dumps({'products':list(actual.values())},default=str,ensure_ascii=False))
'''

HTTP=r'''
import json,sys,urllib.request
data=json.load(sys.stdin);base='http://reverse-proxy:8080'
def get(path):
 with urllib.request.urlopen(base+path,timeout=20) as r:return r.status,r.read().decode()
result={}
status,html=get('/pages/products.html');result['website']={'status':status,'catalog_script':'products.js' in html}
items=[];page=1
while True:
 status,body=get('/api/products?page='+str(page)+'&page_size=100');value=json.loads(body);items.extend(value['items'])
 if len(items)>=value['total']:break
 if not value['items']:raise ValueError('Incomplete pagination')
 page+=1
result['catalog']={'items':items,'total':value['total']}
status,body=get('/api/products/1');result['product_1']={'status':status,'body':json.loads(body)}
print(json.dumps(result,ensure_ascii=False))
'''

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--phase',choices=['preflight','after'],required=True);args=parser.parse_args()
    if (WORK/(args.phase+'-verification.json')).exists():raise SystemExit('Verification already exists; preserve prior evidence')
    result={'phase':args.phase,'passed':False,'checks':{},'errors':[]}
    def check(key,condition,detail=None):
        result['checks'][key]={'passed':bool(condition),'detail':detail}
        if not condition:result['errors'].append(key)
    try:
        plan=read(WORK/'plan.json');manifest=read(WORK/'manifest.json')
        check('plan_sha256',sha(WORK/'plan.json')==manifest['plan_sha256'],manifest['plan_sha256'])
        check('excel_sha256',sha(ROOT/'LUMIERE_de_xuat_gia_500_san_pham.xlsx')==plan['workbook_sha256'])
        for folder in ('backup','staged'):
            check(folder+'_sha256',all(sha(WORK/folder/name)==value for name,value in manifest[folder].items()))
        check('sealed_snapshots',all(sha(WORK/name)==value for name,value in manifest['snapshots'].items()))
        if result['errors']:raise ValueError('Artifact drift')
        before=read(WORK/'postgres-before.json');index_before=read(WORK/'indexes-before.json')
        pg=remote('lumiere-rebuild-test-business-api-1',capture.SQL)
        dump(WORK/('postgres-'+args.phase+'.json'),pg)
        indexes=remote('lumiere-rebuild-test-ai-api-1',capture.AI)
        dump(WORK/('indexes-'+args.phase+'.json'),indexes)
        ids={r['id'] for r in plan['rows']};price_fields={'sale_price','wholesale_price','cost_price'}
        check('database_identity',pg['target']==before['target'])
        check('protected_order_payment_loyalty',pg['protected']==before['protected'],{k:v['rows'] for k,v in pg['protected'].items()})
        check('migration_unchanged',pg['tables']['alembic_version']==before['tables']['alembic_version'])
        check('other_snapshot_metadata',all(pg[k]==before[k] for k in ('sync_enabled','coupons','triggers')))
        for table in before['tables']:
            if table not in ('products','product_index_jobs'):
                check('table_'+table,canonical(pg['tables'][table])==canonical(before['tables'][table]))
        old={p['id']:p for p in before['tables']['products']};actual={p['id']:p for p in pg['tables']['products']}
        check('product_identity_set',set(actual)==set(old) and len(actual)==len(pg['tables']['products']))
        check('outside_products_unchanged',all(actual.get(pid)==p for pid,p in old.items() if pid not in ids),len(set(old)-ids))
        check('nonprice_product_fields',all({k:v for k,v in actual[pid].items() if k not in price_fields}=={k:v for k,v in old[pid].items() if k not in price_fields} for pid in ids))
        matches=sum(all(D(actual[r['id']][f])==D(r['new'][f]) for f in price_fields) for r in plan['rows'])
        check('postgres_prices',canonical(pg['tables']['products'])==canonical(before['tables']['products']) if args.phase=='preflight' else matches==500,{'approved_price_matches':matches,'expected':0 if args.phase=='preflight' else 500})
        jobs={j['product_id']:j for j in pg['tables']['product_index_jobs']};oldjobs={j['product_id']:j for j in before['tables']['product_index_jobs']}
        if args.phase=='preflight':check('outbox_unchanged',canonical(list(jobs.values()))==canonical(list(oldjobs.values())))
        else:
            check('outbox_preserved_no_ack',set(jobs)==set(oldjobs) and all(jobs[pid]==j if pid not in ids else jobs[pid]['generation']==j['generation']+1 and jobs[pid]['delivered_generation']==j['delivered_generation'] and jobs[pid]['status']=='pending' for pid,j in oldjobs.items()),'500 existing generations incremented; previous pending retained, no job acknowledged')
        graph_fields={'sale_price','sale_price_decimal','sale_price_minor'}
        expected_graph=[]
        proposed={r['id']:r for r in plan['rows']}
        for node in index_before['graph']:
            node=dict(node)
            if args.phase=='after' and node['product_id'] in ids:
                price=D(proposed[node['product_id']]['new']['sale_price'])
                node.update(sale_price=float(price),sale_price_decimal=str(price.quantize(D('.01'))),sale_price_minor=int(price*100))
            expected_graph.append(node)
        check('graph_only_approved_prices',canonical(indexes['graph'])==canonical(expected_graph),{'nodes':len(indexes['graph'])})
        check('qdrant_collections_aliases',set(indexes['qdrant'])==set(index_before['qdrant']) and indexes['aliases']==index_before['aliases'])
        for name,col in index_before['qdrant'].items():
            now=indexes['qdrant'][name]
            check('qdrant_vector_payload_'+name,canonical(now['points'])==canonical(col['points']),{'points':len(now['points'])})
            check('qdrant_vector_config_'+name,now['config']['config']==col['config']['config'])
        for name in manifest['backup']:
            target=ROOT/'output'/name
            check('file_sha256_'+name,sha(target)==manifest['backup' if args.phase=='preflight' else 'staged'][name])
            if args.phase=='after':
                records=read(target) if target.suffix=='.json' else list(csv.DictReader(target.open(encoding='utf-8-sig',newline='')))
                byid={int(r['ProductID']):r for r in records}
                check('file_prices_'+name,sum(all(D(str(byid[r['id']][f]))==D(r['new'][sql]) for f,sql in [('SalePrice','sale_price'),('WholesalePrice','wholesale_price'),('CostPrice','cost_price')]) for r in plan['rows'])==500)
        if args.phase=='after':
            http=remote('lumiere-rebuild-test-ai-api-1',HTTP)
            dump(WORK/'website-api-after.json',http)
            public={p['id']:p for p in http['catalog']['items']};visible={pid:p for pid,p in actual.items() if p['is_visible']}
            check('website_http',http['website']['status']==200 and http['website']['catalog_script'])
            check('api_visibility_set',set(public)==set(visible),{'visible_approved':len(ids & set(public)),'hidden_approved':len(ids-set(public))})
            check('api_new_prices',all(D(public[pid]['price_vnd'])==D(p['sale_price']) for pid,p in visible.items()))
            check('api_live_name_preserved',http['product_1']['body']['name']=='Bông tai Angel 1')
            ai=remote('lumiere-rebuild-test-ai-api-1',AI_CATALOG,plan)
            dump(WORK/'ai-catalog-after.json',ai)
            aiproducts={p['ProductID']:p for p in ai['products']}
            check('ai_reads_new_prices',set(aiproducts)==set(public) and all(D(p['Price'])==D(actual[pid]['sale_price']) for pid,p in aiproducts.items()),{'visible_products_checked':len(aiproducts),'source':'AI fetch_catalog -> live Business API; no encoder/model invoked'})
        result['passed']=not result['errors']
    except Exception as exc:
        result['errors'].append(type(exc).__name__+': '+str(exc))
    dump(WORK/(args.phase+'-verification.json'),result)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0 if result['passed'] else 3

if __name__=='__main__':sys.exit(main())
