"""Read-only live snapshots for the approved-price audit. No database writes."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / '.local-tmp/price-update-20261130'

SQL = r'''
import os, json, hashlib
from sqlalchemy import text
from app.core.database import engine
result = {'sync_enabled': os.getenv('PRODUCT_INDEX_SYNC_ENABLED'), 'tables': {}}
with engine.connect() as c:
 with c.begin():
  c.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
  result['target'] = dict(c.execute(text('SELECT current_database() AS database, inet_server_addr()::text AS host, inet_server_port() AS port')).mappings().one())
  tables = set(c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public'")).scalars())
  for table in ['products','categories','brands','materials','gemstones','collections','product_index_jobs','alembic_version']:
   if table in tables:
    result['tables'][table] = [dict(x) for x in c.execute(text('SELECT * FROM '+table)).mappings()]
  if 'coupons' in tables:
   result['coupons'] = [dict(x) for x in c.execute(text("SELECT * FROM coupons WHERE code IN ('VIP05','PRO10')")).mappings()]
  result['triggers'] = [dict(x) for x in c.execute(text("SELECT trigger_name, event_manipulation, action_statement FROM information_schema.triggers WHERE event_object_table='products'")).mappings()]
  result['protected'] = {}
  for table in sorted(tables):
   if any(s in table for s in ('order','payment','loyalty')):
    rows = [x[0] for x in c.execute(text('SELECT row_to_json(t)::text FROM "'+table+'" t'))]
    result['protected'][table] = {'rows':len(rows),'sha256':hashlib.sha256('\n'.join(sorted(rows)).encode()).hexdigest()}
print(json.dumps(result, default=str, ensure_ascii=False))
'''

AI = r'''
import os,json,urllib.request
from neo4j import GraphDatabase, READ_ACCESS
result={}
driver=GraphDatabase.driver(os.environ.get('NEO4J_URI','bolt://neo4j:7687'),auth=('neo4j',os.environ['NEO4J_PASSWORD']))
with driver.session(default_access_mode=READ_ACCESS) as s:
 result['graph']=[dict(r['p']) for r in s.run('MATCH (p:Product) RETURN properties(p) AS p')]
driver.close()
url=os.environ.get('QDRANT_URL','http://qdrant:6333')
def req(path, data=None):
 request=urllib.request.Request(url+path,data=None if data is None else json.dumps(data).encode(),headers={'Content-Type':'application/json'})
 with urllib.request.urlopen(request,timeout=20) as r:return json.load(r)['result']
result['qdrant']={}
result['aliases']=req('/aliases')
for col in req('/collections')['collections']:
 name=col['name']; points=[]; offset=None
 for _ in range(100):
  body={'limit':200,'with_payload':True,'with_vector':True}
  if offset is not None:body['offset']=offset
  page=req('/collections/'+name+'/points/scroll',body);points.extend(page['points']);offset=page.get('next_page_offset')
  if offset is None:break
 else:raise ValueError('Unbounded collection')
 result['qdrant'][name]={'config':req('/collections/'+name),'points':points}
print(json.dumps(result,default=str,ensure_ascii=False))
'''

def main():
    DEST.mkdir(parents=True, exist_ok=True)
    verify = sys.argv[1:] == ['--verify']
    if sys.argv[1:] and not verify:
        raise SystemExit('Only --verify is supported')
    for name, container, code in [('postgres', 'lumiere-rebuild-test-business-api-1', SQL),
                                   ('indexes', 'lumiere-rebuild-test-ai-api-1', AI)]:
        target = DEST / (name + ('-after-dry-run.json' if verify else '-before.json'))
        if target.exists():
            raise SystemExit('Snapshot exists; preserve it and choose a fresh audit directory')
        result = subprocess.run(['docker', 'exec', '-i', container, 'python', '-B', '-c', code],
                                capture_output=True, timeout=90)
        if result.returncode:
            print(name + ' snapshot failed; ' + result.stderr.decode(errors='replace')[-1200:])
            return 2
        value = json.loads(result.stdout)
        target.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
        if verify:
            before = json.loads((DEST / (name + '-before.json')).read_text(encoding='utf-8'))
            # SELECT row order is not a database contract.
            def normalized(obj):
                if isinstance(obj, dict): return {k: normalized(v) for k,v in obj.items()}
                if isinstance(obj, list): return sorted((normalized(v) for v in obj), key=lambda v: json.dumps(v, sort_keys=True))
                return obj
            if normalized(before) != normalized(value):
                print(name + ': drift detected; review before any approval')
                return 3
            print(name + ': unchanged after dry-run (including protected tables/vectors)')
        else:
            print(name + ': read-only snapshot saved')
    return 0

if __name__ == '__main__':
    sys.exit(main())
