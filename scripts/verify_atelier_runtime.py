"""Replay real graph payloads and validate provenance without creating fixtures."""
import json
import urllib.request
import urllib.error
from deploy_atelier_phase31 import API, AI, STATE, py, run, save, verify

READ = '''
import json
from sqlalchemy import select
from app.core.database import SessionLocal
from app.models.personalization import PreferenceProfile
with SessionLocal() as db:
 rows=list(db.scalars(select(PreferenceProfile).order_by(PreferenceProfile.graph_key)))
 assert all(r.fingerprint==r.synced_fingerprint for r in rows)
 print(json.dumps([{'graph_key':r.graph_key,'generation':r.generation,'fingerprint':r.fingerprint,'payload':r.payload} for r in rows]))
'''

CHECK = '''
import json,os,hashlib,sys
from neo4j import GraphDatabase
rows=json.load(sys.stdin)
with GraphDatabase.driver(os.environ['NEO4J_URI'],auth=(os.getenv('NEO4J_USER','neo4j'),os.environ['NEO4J_PASSWORD'])) as d:
 with d.session() as s:
  nodes=s.run('MATCH (c:AtelierCustomer) RETURN c.graph_key AS key,properties(c) AS props ORDER BY key').data()
  edges=s.run('MATCH (c:AtelierCustomer)-[r]->(n) RETURN c.graph_key AS key,type(r) AS type, properties(r) AS props,properties(n) AS target ORDER BY key,type,r.evidence_key,n.dimension,n.value_id').data()
  assert len(nodes)==len(rows)
  lookup={r['graph_key']:r for r in rows}
  for n in nodes:
   assert set(n['props'])=={'graph_key','generation','projection_owner','active','cold_start','fingerprint'}
   row=lookup[n['key']]
   assert n['props']['fingerprint']==row['fingerprint'] and n['props']['generation']==row['generation']
   assert n['props']['active']==row['payload']['active'] and n['props']['cold_start']==row['payload']['cold_start']
  expected=[]
  for row in rows:
   for e in row['payload']['evidence']:
    if 'product_id' in e:
     expected.append((row['graph_key'],'PURCHASED' if e['source']=='delivered_paid' else 'FAVORITED',e['key'],e['source'],'product',e['product_id'],e['quantity']))
    for dim,value in e['preferences'].items(): expected.append((row['graph_key'],'PREFERS',e['key'],e['source'],dim,value,0))
  actual=[]
  for e in edges:
   p=e['props']; target=e['target']
   assert p['projection_owner']=='atelier-phase31' and p['source'] in ['wishlist','delivered_paid','brief']
   assert set(p)<= {'evidence_key','projection_owner','source','quantity'}
   actual.append((e['key'],e['type'],p['evidence_key'],p['source'],target.get('dimension','product'),target.get('value_id',target.get('product_id')),p.get('quantity',0)))
  assert sorted(actual)==sorted(expected)
  print(json.dumps({'profiles':len(rows),'evidence_edges':len(edges),'projection_hash':hashlib.sha256(json.dumps([nodes,edges],sort_keys=True,default=str).encode()).hexdigest()}))
'''


def graph_check(rows):
    # Code via -c leaves stdin for private payload; stdout contains aggregate evidence only.
    return json.loads(run('exec', '-i', AI, 'python', '-B', '-c', CHECK, data=json.dumps(rows).encode()))


def main():
    rows = py(API, READ)
    before = graph_check(rows)
    run('exec', '-i', AI, 'python', '-B', '/srv/AI/knowledge_graph/customer_projection.py', data=json.dumps(rows).encode())
    after = graph_check(rows)
    assert before == after, 'Replay changed semantic graph state'
    for path in ['/atelier/profile', '/atelier/brief']:
        try:
            urllib.request.urlopen('http://127.0.0.1:18080/api' + path, timeout=10)
        except urllib.error.HTTPError as error:
            assert error.code == 401
        else:
            raise AssertionError('Anonymous access was allowed')
    verify()
    result = dict(after, replay_idempotent=True, provenance_matches_postgres=True,
                  customer_property_allowlist_passed=True, live_anonymous_denied=True)
    save('runtime-acceptance.json', result)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
