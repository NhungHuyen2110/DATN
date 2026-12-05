"""Backup, restore rehearsal, additive migration, file-copy deployment; no build/recreate."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
from shipping_fee_runtime_acceptance import SNAPSHOT

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / '.local-tmp/atelier-phase31'
API = 'lumiere-rebuild-test-business-api-1'
AI = 'lumiere-rebuild-test-ai-api-1'
PG = 'lumiere-rebuild-test-postgres-1'
FILES = [
    ('backend/app/models/personalization.py', API, '/srv/backend/app/models/personalization.py'),
    ('backend/app/services/personalization.py', API, '/srv/backend/app/services/personalization.py'),
    ('backend/app/routers/personalization.py', API, '/srv/backend/app/routers/personalization.py'),
    ('backend/atelier_tasks.py', API, '/srv/backend/atelier_tasks.py'),
    ('backend/alembic/versions/20261201_0017_atelier.py', API, '/srv/backend/alembic/versions/20261201_0017_atelier.py'),
    ('AI/knowledge_graph/customer_projection.py', AI, '/srv/AI/knowledge_graph/customer_projection.py'),
    ('backend/app/models/__init__.py', API, '/srv/backend/app/models/__init__.py'),
    ('backend/app/main.py', API, '/srv/backend/app/main.py'),
]


def run(*args, data=None):
    result = subprocess.run(['docker', *args], input=data, capture_output=True, timeout=240)
    if result.returncode:
        (STATE / 'failure-private.log').write_bytes(result.stdout + result.stderr)
        raise RuntimeError('Docker step failed; see private failure log')
    return result.stdout


def py(container, code, env=None):
    extra = ['-e', env] if env else []
    return json.loads(run('exec', '-i', *extra, container, 'python', '-B', '-', data=code.encode()))


def save(name, value):
    (STATE / name).write_text(json.dumps(value, indent=2), encoding='utf-8')


GRAPH = r'''
import os,json,hashlib,urllib.request
from neo4j import GraphDatabase
from pathlib import Path
with GraphDatabase.driver(os.environ['NEO4J_URI'],auth=(os.getenv('NEO4J_USER','neo4j'),os.environ['NEO4J_PASSWORD'])) as d:
 with d.session(database=os.getenv('NEO4J_DATABASE','neo4j')) as s:
  nodes=s.run('MATCH (n) WHERE NOT n:AtelierCustomer AND NOT n:AtelierPreference RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props ORDER BY id').data()
  edges=s.run('MATCH (a)-[r]->(b) WHERE coalesce(r.projection_owner, "") <> "atelier-phase31" RETURN elementId(a) AS a,elementId(b) AS b,type(r) AS type,properties(r) AS props ORDER BY a,b,type').data()
  count=s.run('MATCH (p:Product) RETURN count(p) AS n').single()['n']
url=os.getenv('QDRANT_URL','http://qdrant:6333')
collection=os.getenv('QDRANT_COLLECTION','jewelry_products')
with urllib.request.urlopen(url+'/collections/'+collection) as r: config=json.load(r)['result']['config']
points=[]
offset=None
while True:
 body={'limit':100,'with_payload':True,'with_vector':True}
 if offset is not None: body['offset']=offset
 req=urllib.request.Request(url+'/collections/'+collection+'/points/scroll',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
 with urllib.request.urlopen(req) as r: result=json.load(r)['result']
 points.extend(result['points']); offset=result.get('next_page_offset')
 if offset is None: break
protected={}
for folder in ['jewelry_agents','knowledge_graph']:
 for p in Path(folder).rglob('*.py'):
  if p.name!='customer_projection.py': protected[str(p)]=hashlib.sha256(p.read_bytes()).hexdigest()
print(json.dumps({'nodes':nodes,'edges':edges,'product_count':count,'qdrant_collection':collection,'qdrant_count':len(points),
 'qdrant_hash':hashlib.sha256(json.dumps([config,points],sort_keys=True,default=str).encode()).hexdigest(),'protected':protected},default=str))
'''


def prepare():
    STATE.mkdir(exist_ok=True)
    if (STATE / 'before.dump').exists():
        raise RuntimeError('Backup exists; preserve it and inspect before retry')
    details = json.loads(run('inspect', PG))[0]
    assert details['Config']['Labels']['com.docker.compose.project'] == 'lumiere-rebuild-test'
    user = next(e.split('=', 1)[1] for e in details['Config']['Env'] if e.startswith('POSTGRES_USER='))
    database = py(API, "import os,json;print(json.dumps(os.environ['POSTGRES_DB']))")
    assert database == 'lumiere_test_original_data'
    before = py(API, SNAPSHOT)
    assert before['revision'] == '20261130_0016' and before['tables']['products']['count'] == 500
    save('before-postgres.json', before)
    graph = py(AI, GRAPH)
    assert graph['product_count'] == graph['qdrant_count'] == 500
    save('before-graph-private.json', graph)
    save('container-ids.json', {n: run('inspect', '--format', '{{.Id}}', n).decode().strip() for n in run('ps', '--format', '{{.Names}}').decode().splitlines()})
    backup = STATE / 'runtime-before'
    for local, container, remote in FILES:
        target = backup / local
        target.parent.mkdir(parents=True, exist_ok=True)
        if local.endswith(('main.py', '__init__.py')):
            run('cp', container + ':' + remote, str(target))
            # Refuse to overwrite runtime edits absent from workspace.
            candidate = (ROOT / local).read_text(encoding='utf-8')
            if local.endswith('main.py'):
                candidate = candidate.replace('from app.routers.personalization import router as personalization_router\napp.include_router(personalization_router)\n', '')
            else:
                candidate = candidate.replace('from .personalization import DesignBrief, PreferenceProfile\n', '')
            assert candidate == target.read_text(encoding='utf-8'), 'Runtime drift: ' + local
    archive = run('exec', PG, 'pg_dump', '-U', user, '-d', database, '-Fc', '--no-owner', '--no-acl')
    assert archive.startswith(b'PGDMP')
    (STATE / 'before.dump').write_bytes(archive)
    scratch = 'atelier_restore_20261201'
    run('exec', PG, 'createdb', '-U', user, scratch)
    run('exec', '-i', PG, 'pg_restore', '-U', user, '-d', scratch, '--exit-on-error', '--no-owner', '--no-acl', data=archive)
    restored = py(API, SNAPSHOT, 'POSTGRES_DB=' + scratch)
    assert restored == before, 'Restore rehearsal mismatch'
    # New modules are inert until main.py is deployed. Restore proof precedes any migration.
    for local, container, remote in FILES:
        if local.endswith('main.py'):
            continue
        run('cp', str(ROOT / local), container + ':' + remote)
    run('exec', '-e', 'POSTGRES_DB=' + scratch, API, 'alembic', 'upgrade', '20261201_0017')
    migrated = py(API, SNAPSHOT, 'POSTGRES_DB=' + scratch)
    assert migrated['revision'] == '20261201_0017'
    assert all(migrated['tables'][t] == value for t, value in before['tables'].items() if t != 'alembic_version')
    save('recovery-proof.json', {'restored_all_tables_match': True, 'scratch_migration_preserves_old_rows': True,
         'backup_sha256': hashlib.sha256(archive).hexdigest(), 'scratch_database': scratch})
    save('target.json', {'database': database, 'user': user})
    print('Backup, full restore verification and scratch migration passed')


def deploy():
    proof = json.loads((STATE / 'recovery-proof.json').read_text())
    assert proof['restored_all_tables_match'] and proof['scratch_migration_preserves_old_rows']
    assert hashlib.sha256((STATE / 'before.dump').read_bytes()).hexdigest() == proof['backup_sha256']
    try:
        run('exec', API, 'alembic', 'upgrade', '20261201_0017')
        for local, container, remote in FILES:
            run('cp', str(ROOT / local), container + ':' + remote)
        run('restart', API)
        for _ in range(30):
            try:
                with urllib.request.urlopen('http://127.0.0.1:18080/api/health/ready', timeout=5) as response:
                    assert response.status == 200
                break
            except Exception:
                time.sleep(2)
        else:
            raise RuntimeError('Runtime readiness failed')
        verify()
    except Exception:
        for local, container, remote in FILES:
            backup = STATE / 'runtime-before' / local
            if backup.exists():
                run('cp', str(backup), container + ':' + remote)
        run('restart', API)
        raise


def verify():
    before = json.loads((STATE / 'before-postgres.json').read_text())
    after = py(API, SNAPSHOT)
    changed = [t for t, v in before['tables'].items() if t != 'alembic_version' and after['tables'].get(t) != v]
    graph = py(AI, GRAPH)
    graph_before = json.loads((STATE / 'before-graph-private.json').read_text())
    ids = json.loads((STATE / 'container-ids.json').read_text())
    same_ids = all(run('inspect', '--format', '{{.Id}}', n).decode().strip() == ident for n, ident in ids.items())
    for local, container, remote in FILES:
        actual = run('exec', container, 'sha256sum', remote).decode().split()[0]
        assert actual == hashlib.sha256((ROOT / local).read_bytes()).hexdigest(), 'File verification failed'
    result = {'old_tables_unchanged': not changed, 'same_container_ids': same_ids,
              'product_graph_qdrant_recommendation_unchanged': graph == graph_before,
              'products': after['tables']['products']['count'], 'revision': after['revision']}
    save('preservation.json', result)
    assert not changed and same_ids and graph == graph_before
    print(json.dumps(result))


if __name__ == '__main__':
    {'prepare': prepare, 'deploy': deploy, 'verify': verify}[sys.argv[1]]()
