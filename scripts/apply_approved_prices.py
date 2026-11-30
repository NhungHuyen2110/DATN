"""Guarded one-off maintenance using the existing product-index outbox.

Default dry-run performs only live SELECTs. Apply/rollback require a separately
reviewed approval JSON bound to the plan hash. No migrations, worker, model,
container lifecycle, Qdrant writes, or Git operations are invoked.
Cross-store commits are resumable, not a distributed transaction.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / '.local-tmp/price-update-20261130'
BUSINESS = 'lumiere-rebuild-test-business-api-1'
AI = 'lumiere-rebuild-test-ai-api-1'

PG = r'''
import json,sys
from decimal import Decimal as D
from sqlalchemy import text
from app.core.database import engine
if not __debug__:raise RuntimeError('Optimized Python prohibited')
payload=json.load(sys.stdin);plan=payload['plan'];mode=payload['mode'];rollback=mode=='rollback'
fields=('sale_price','wholesale_price','cost_price')
with engine.connect() as c:
 with c.begin():
  if mode=='dry-run':c.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
  else:
   c.execute(text("SET LOCAL lock_timeout='5s'"));c.execute(text("SET LOCAL statement_timeout='30s'"))
  assert c.scalar(text('SELECT current_database()'))==plan['target']['database'], 'Wrong database'
  assert c.scalar(text('SELECT version_num FROM alembic_version'))=='20261130_0015', 'Schema changed; review required'
  assert c.scalar(text("SELECT count(*) FROM product_index_jobs WHERE status='processing'"))==0, 'Index worker is processing; review required'
  ids=[r['id'] for r in plan['rows']]
  sql='SELECT * FROM products WHERE id = ANY(:ids) ORDER BY id'+(' FOR UPDATE' if mode!='dry-run' else '')
  actual={r['id']:dict(r) for r in c.execute(text(sql),{'ids':ids}).mappings()}
  assert len(actual)==500 and len(set(ids))==500
  pending=[];already=0
  for r in plan['rows']:
   p=actual[r['id']];before=plan['live_before'][str(r['id'])]
   assert p['sku']==r['sku'] and not p['sku'].upper().startswith('QA'), 'Identity/QA conflict'
   old={k:D(before[k]) for k in fields};new={k:D(r['new'][k]) for k in fields}
   expected,desired=(new,old) if rollback else (old,new)
   prices={k:D(p[k]) for k in fields}
   assert prices in (expected,desired), 'Concurrent price drift: '+str(r['id'])
   # Preserve the current row. A changed identity or business attribute requires a fresh audit.
   for k,v in before.items():
    if k not in fields: assert str(p[k])==str(v), 'Non-price drift: '+str(r['id'])+'/'+k
   if prices==desired:already+=1
   else:pending.append((r,desired))
  if mode!='dry-run':
   from sqlalchemy.orm import Session
   from app.services.product_index_jobs import enqueue
   session=Session(bind=c)
   for r,desired in pending:
    params={**desired,'id':r['id'],'sku':r['sku']}
    result=c.execute(text('UPDATE products SET sale_price=:sale_price, wholesale_price=:wholesale_price, cost_price=:cost_price WHERE id=:id AND sku=:sku'),params)
    assert result.rowcount==1
    enqueue(session,r['id'])
   session.flush()
   # Do not consume or acknowledge jobs: older pending generations include non-price changes.
   for r in plan['rows']:
    p=dict(c.execute(text('SELECT * FROM products WHERE id=:id'),{'id':r['id']}).mappings().one())
    assert {k:str(v) for k,v in p.items() if k not in fields}=={k:str(v) for k,v in actual[r['id']].items() if k not in fields}
print(json.dumps({'mode':mode,'validated':500,'would_change' if mode=='dry-run' else 'changed':len(pending),'already_desired':already,'outbox':'untouched' if mode=='dry-run' else 'existing enqueue; pending jobs retained'}))
'''

GRAPH = r'''
import os,json,sys
from decimal import Decimal as D
from neo4j import GraphDatabase,READ_ACCESS
if not __debug__:raise RuntimeError('Optimized Python prohibited')
data=json.load(sys.stdin);plan=data['plan'];mode=data['mode'];rollback=mode=='rollback'
driver=GraphDatabase.driver(os.environ['NEO4J_URI'],auth=('neo4j',os.environ['NEO4J_PASSWORD']))
def execute(tx):
 changed=0
 for row in plan['rows']:
  pid=row['id'];before=plan['graph_before'][str(pid)]
  nodes=list(tx.run('MATCH (p:Product {product_id:$id}) RETURN properties(p) AS p',id=pid))
  assert len(nodes)==1,'Missing/duplicate graph node'
  actual=json.loads(json.dumps(dict(nodes[0]['p']),default=str));assert actual['sku']==row['sku'] and actual['projection_owner']==before['projection_owner']
  old={k:before[k] for k in ('sale_price','sale_price_decimal','sale_price_minor')}
  price=D(row['new']['sale_price']);new={'sale_price':float(price),'sale_price_decimal':str(price.quantize(D('.01'))),'sale_price_minor':int(price*100)}
  desired=old if rollback else new
  current={k:actual.get(k) for k in old}
  assert current in (old,new),'Concurrent graph price drift'
  assert {k:v for k,v in actual.items() if k not in old}=={k:v for k,v in before.items() if k not in old},'Graph non-price drift'
  if current!=desired:
   changed+=1
   if mode!='dry-run':
    tx.run('MATCH (p:Product {product_id:$id, sku:$sku}) SET p.sale_price=$sale_price, p.sale_price_decimal=$sale_price_decimal, p.sale_price_minor=$sale_price_minor',id=pid,sku=row['sku'],**desired).consume()
    after=json.loads(json.dumps(dict(tx.run('MATCH (p:Product {product_id:$id}) RETURN properties(p) AS p',id=pid).single()['p']),default=str))
    assert after=={**actual,**desired}
 return {'mode':mode,'graph_validated':500,'would_change' if mode=='dry-run' else 'changed':changed,'qdrant':'no writes; no price in payload/document'}
with driver.session(default_access_mode=READ_ACCESS if mode=='dry-run' else 'WRITE') as session:
 result=session.execute_read(execute) if mode=='dry-run' else session.execute_write(execute)
driver.close();print(json.dumps(result))
'''

VECTOR = r'''
import json,sys,os,urllib.request
data=json.load(sys.stdin);expected=data['indexes']['qdrant'];url=os.environ['QDRANT_URL']
if not __debug__:raise RuntimeError('Optimized Python prohibited')
for name,col in expected.items():
 points=[];offset=None
 for _ in range(100):
  body={'limit':200,'with_payload':True,'with_vector':True}
  if offset is not None:body['offset']=offset
  request=urllib.request.Request(url+'/collections/'+name+'/points/scroll',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
  with urllib.request.urlopen(request,timeout=20) as response:page=json.load(response)['result']
  points.extend(page['points']);offset=page.get('next_page_offset')
  if offset is None:break
 else:raise ValueError('Unbounded collection')
 assert sorted(points,key=lambda p:p['id'])==sorted(col['points'],key=lambda p:p['id']), 'Vector/payload drift; re-audit'
 assert not any('price' in key.lower() for p in points for key in p['payload']), 'Price metadata appeared'
print(json.dumps({'collections_checked':len(expected),'vectors_and_payloads_unchanged':True,'writes':0}))
'''

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def remote(container,code,payload):
    result=subprocess.run(['docker','exec','-i',container,'python','-B','-c',code],
        input=json.dumps(payload).encode(),capture_output=True,timeout=120)
    if result.returncode:
        # Never echo raw connection errors/credentials.
        raise RuntimeError('Live validation/phase failed in '+container+'; no further phase executed')
    return json.loads(result.stdout)

def main():
    if not __debug__:raise RuntimeError('Optimized Python prohibited')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode',choices=['dry-run','apply','rollback'],default='dry-run')
    parser.add_argument('--approval',type=Path)
    args=parser.parse_args()
    plan=json.loads((WORK/'plan.json').read_text(encoding='utf-8'))
    manifest=json.loads((WORK/'manifest.json').read_text(encoding='utf-8'))
    assert sha(WORK/'plan.json')==manifest['plan_sha256'],'Plan changed'
    assert sha(ROOT/'LUMIERE_de_xuat_gia_500_san_pham.xlsx')==plan['workbook_sha256'],'Workbook changed'
    assert len(plan['rows'])==500 and len({r['sku'] for r in plan['rows']})==500
    for folder in ('backup','staged'):
        for name,digest in manifest[folder].items():assert sha(WORK/folder/name)==digest,'Artifact changed'
    for name,digest in manifest['snapshots'].items():assert sha(WORK/name)==digest,'Snapshot changed'
    if args.mode!='dry-run':
        if not args.approval:parser.error('User approval required; no write performed')
        consent=json.loads(args.approval.read_text(encoding='utf-8'))
        assert consent['approved'] is True and consent['mode']==args.mode
        assert consent['plan_sha256']==manifest['plan_sha256']
        assert sorted(consent['acknowledged_conflict_ids'])==plan['conflict_ids']
        assert consent['retain_pending_nonprice_jobs'] is True
        assert consent['qdrant_noop'] is True
    # Preflight EVERY store/file before any write phase.
    for filename in manifest['backup']:
        path=ROOT/'output'/filename
        assert sha(path) in (manifest['backup'][filename],manifest['staged'][filename]),'File drift'
    worker=subprocess.run(['docker','ps','--filter','label=com.docker.compose.project=lumiere-rebuild-test',
        '--filter','label=com.docker.compose.service=index-worker','--format','{{.Names}}'],capture_output=True,timeout=20)
    if worker.returncode or worker.stdout.strip():
        raise RuntimeError('Require no running index-worker for this scoped maintenance; no lifecycle action taken')
    payload={'plan':plan,'mode':'dry-run'}
    vector_payload={'indexes':json.loads((WORK/'indexes-before.json').read_text(encoding='utf-8'))}
    preflight={'postgres':remote(BUSINESS,PG,payload),'graph':remote(AI,GRAPH,payload),
               'qdrant':remote(AI,VECTOR,vector_payload)}
    if args.mode=='dry-run':
        preflight.update(mode='dry-run',live_writes=0,files_replaced=0)
        (WORK/'live-dry-run.json').write_text(json.dumps(preflight,indent=2),encoding='utf-8')
        print(json.dumps(preflight,indent=2));return
    # Receipt persists each successful boundary; re-running uses expected-or-desired guards.
    receipt=WORK/(args.mode+'-receipt.json')
    result={'mode':args.mode,'plan_sha256':manifest['plan_sha256'],'phases':[]}
    def record(phase,value):
        result['phases'].append({'phase':phase,'result':value})
        receipt.write_text(json.dumps(result,indent=2),encoding='utf-8')
    try:
        payload['mode']=args.mode
        record('postgres',remote(BUSINESS,PG,payload))
        record('graph',remote(AI,GRAPH,payload))
        for filename in manifest['backup']:
            source=WORK/('backup' if args.mode=='rollback' else 'staged')/filename
            target=ROOT/'output'/filename
            if sha(target)!=sha(source):
                assert sha(target) in (manifest['backup'][filename],manifest['staged'][filename]),'File changed during maintenance'
                with tempfile.NamedTemporaryFile(dir=target.parent,prefix='.price-',delete=False) as f:
                    f.write(source.read_bytes());temporary=Path(f.name)
                os.replace(temporary,target)
            record(filename,{'sha256':sha(target)})
        record('qdrant',{'writes':0,'embeddings_generated':0})
        print(json.dumps(result,indent=2))
    except Exception:
        record('STOPPED',{'partial':True,'action':'Preserve receipt; re-audit before resuming or approved rollback'})
        raise

if __name__=='__main__':main()
