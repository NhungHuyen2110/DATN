"""Prompt11B source preparation, guarded fixtures and sealing. No deployment entrypoint."""
import base64
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
from datetime import datetime, timezone, timedelta

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / '.local-tmp/atelier-prompt11/b'
P10 = ROOT / 'docs/ATELIER_PROMPT10_RESULT.json'

def stamp(): return datetime.now(timezone(timedelta(hours=7))).isoformat()
def sha(body): return hashlib.sha256(body).hexdigest()
def read(path): return json.loads(Path(path).read_text(encoding='utf-8-sig'))
def ref(path):
    path = Path(path)
    body = path.read_bytes()
    return {'path':path.relative_to(ROOT).as_posix(),'sha256':sha(body),'bytes':len(body)}
def save(name,value):
    path = OUT / name
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x',encoding='utf-8',newline='\n') as stream:
        json.dump(value,stream,ensure_ascii=False,indent=2)
        stream.write('\n')
def docker(args, body=None):
    p = subprocess.run(['docker',*args],input=body,capture_output=True,timeout=60)
    if p.returncode: raise RuntimeError('Read-only Docker operation failed: '+args[0])
    return p.stdout

def inventory():
    # Reuse only the read-only expected-source merger, including effective overlaps.
    import deploy_atelier_prompt10 as old
    prior = read(P10)
    rows = old.source_expectations(('AI','Business'))
    expected = prior['runtime_and_data']['current_runtime']
    current = {}
    running = docker(['ps','-q','--no-trunc']).decode().split()
    assert set(running) == {v['id'] for v in expected.values()}
    for role,v in expected.items():
        info = json.loads(docker(['inspect',v['id']]))[0]
        state = old.d.old.seal(info)
        assert state == v, 'Runtime drift: '+role
        current[role] = state
    receipts = []
    for role in sorted({r['role'] for r in rows}):
        subset = [r for r in rows if r['role']==role]
        paths = [r['destination'] for r in subset]
        if role in ('AI','Business'):
            code = 'import json,base64,os,hashlib\npaths='+repr(paths)+r'''
values=[]
for path in paths:
 b=open(path,'rb').read();s=os.stat(path)
 values.append({'path':path,'sha256':hashlib.sha256(b).hexdigest(),
 'body':base64.b64encode(b).decode(),'metadata':{'uid':s.st_uid,'gid':s.st_gid,'mode':s.st_mode&0o7777,'mtime':int(s.st_mtime)}})
print(json.dumps(values))
'''
            values = json.loads(docker(['exec','-i','-e','PYTHONDONTWRITEBYTECODE=1',expected[role]['id'],'python','-B','-'],code.encode()))
        else:
            values = []
            for row in subset:
                observed = old.actual(role,row['destination'])
                values.append({'path':row['destination'],**observed})
        for row in subset:
            observed = next(v for v in values if v['path']==row['destination'])
            assert row['sha256']==observed['sha256'], 'Source drift: '+row['destination']
            assert all(observed['metadata'][k]==v for k,v in row['metadata'].items()), 'Metadata drift'
            if 'body' in observed:
                path = OUT/'effective'/role/row['destination'].removeprefix('/srv/')
                path.parent.mkdir(parents=True,exist_ok=True)
                body=base64.b64decode(observed['body'])
                if path.exists(): assert path.read_bytes()==body
                else:path.write_bytes(body)
            receipts.append({**row,'observed':{k:v for k,v in observed.items() if k!='body'}})
    save('final-preservation.json' if sys.argv[1]=='inventory-final' else 'effective-baseline.json',{'at':stamp(),'status':'PASS','states':current,'sources':receipts,
        'scope':'Fresh container identity/config/image/mount/network/start seals and effective source/metadata only. No DB table-seal reread.'})
    print(json.dumps({'status':'PASS','containers':len(current),'effective_source_destinations':len(receipts)}))


def pg_integration():
    runner = ROOT/'.local-tmp/atelier-custom-order/pg_runner.py'
    namespace={'__file__':str(runner),'__name__':'prompt11b_test_relay'}
    exec(compile(runner.read_text(encoding='utf-8').split("with Server(('127.0.0.1', 0), Relay) as server:")[0],str(runner),'exec'),namespace)
    from sqlalchemy.engine import URL
    import os
    with namespace['Server'](('127.0.0.1',0),namespace['Relay']) as server:
        thread=namespace['threading'].Thread(target=server.serve_forever,name='prompt11b-PG-relay')
        thread.start()
        access=namespace['access']
        os.environ['ATELIER_TEST_DATABASE_URL']=URL.create('postgresql+psycopg',username=access['role'],password=access['password'],
            host='127.0.0.1',port=server.server_address[1],database=access['database']).render_as_string(hide_password=False)
        os.environ['PROMPT11B_PG_RELAY_PORT']=str(server.server_address[1])
        try:
            scope={'__file__':str(OUT/'fixtures/integrated_pg.py'),'__name__':'prompt11b_integrated'}
            exec(compile((OUT/'fixtures/integrated_pg.py').read_text(encoding='utf-8'),scope['__file__'],'exec'),scope)
            result=scope['run']()
            save('integrated-pg-timeout.json' if sys.argv[1]=='pg-timeout' else 'integrated-pg.json',result)
            print(json.dumps({k:v for k,v in result.items() if k not in ('log','cases','source_hashes','measurements')}))
            if result['status']!='PASS':
                print(result['log'][-16000:])
                raise SystemExit(1)
        finally:
            server.shutdown();thread.join(5)
            assert not thread.is_alive()


def response_edges():
    import investigate_atelier_prompt11 as inherited
    candidate=ROOT/'.local-tmp/atelier-prompt11/candidate'
    sources={
        'app.routers.catalog':inherited.entry(candidate/'backend/app/routers/catalog.py','backend/app/routers/catalog.py'),
        'baseline_business_catalog':inherited.entry(OUT/'effective/Business/backend/app/routers/catalog.py','backend/tests/baseline_business_catalog.py'),
        'test_catalog_response_worker':inherited.entry(candidate/'backend/tests/test_catalog_response_worker.py','backend/tests/test_catalog_response_worker.py'),
        'test_catalog_profile':inherited.entry(ROOT/'.local-tmp/atelier-prompt11/fixtures/test_catalog_profile.py','backend/tests/test_catalog_profile.py'),
        'test_response_edges':inherited.entry(OUT/'fixtures/test_response_edges.py','backend/tests/test_response_edges.py')}
    result=inherited.child('Business',sources,['test_response_edges'])
    save('response-edges.json',result)
    print(json.dumps({k:v for k,v in result.items() if k not in ('log','cases','source_hashes')}))
    if result['status']!='PASS':print(result['log']);raise SystemExit(1)


def final_business():
    import investigate_atelier_prompt11 as inherited
    candidate=ROOT/'.local-tmp/atelier-prompt11/candidate'
    sources={
        'app.routers.catalog':inherited.entry(candidate/'backend/app/routers/catalog.py','backend/app/routers/catalog.py'),
        'baseline_business_catalog':inherited.entry(OUT/'effective/Business/backend/app/routers/catalog.py','backend/tests/baseline_business_catalog.py'),
        'test_catalog_response_worker':inherited.entry(candidate/'backend/tests/test_catalog_response_worker.py','backend/tests/test_catalog_response_worker.py'),
        'test_catalog_profile':inherited.entry(ROOT/'.local-tmp/atelier-prompt11/fixtures/test_catalog_profile.py','backend/tests/test_catalog_profile.py'),
        'test_catalog_trace':inherited.entry(candidate/'backend/tests/test_catalog_trace.py','backend/tests/test_catalog_trace.py')}
    result=inherited.child('Business',sources,['test_catalog_response_worker','test_catalog_trace'])
    save('final-business.json',result)
    print(json.dumps({k:v for k,v in result.items() if k not in ('log','cases','source_hashes')}))
    if result['status']!='PASS':print(result['log']);raise SystemExit(1)


def atelier_compatibility():
    import investigate_atelier_prompt11 as inherited
    names=['test_atelier_recommendation','test_design_brief','test_customer_content','test_auth_profile']
    sources={name:inherited.entry(ROOT/'backend/tests'/(name+'.py'),'backend/tests/'+name+'.py') for name in names}
    # These legacy personalization tests use SQLite and no persisted foundation
    # objects. Keep their real auth/ranking checks, excluding only the three
    # PostgreSQL-only foundation tables from memory-fixture DDL.
    original='self.base.metadata.create_all(self.engine)'
    replacement="self.base.metadata.create_all(self.engine, tables=[t for t in self.base.metadata.tables.values() if t.name not in {'atelier_designs','atelier_generation_runs','atelier_ai_usage'}])"
    assert sources['test_auth_profile']['text'].count(original)==1
    sources['test_auth_profile']['text']=sources['test_auth_profile']['text'].replace(original,replacement)
    sources['app.routers.catalog']=inherited.entry(ROOT/'.local-tmp/atelier-prompt11/candidate/backend/app/routers/catalog.py','backend/app/routers/catalog.py')
    tests=['test_atelier_recommendation.AtelierRecommendationTests.'+name for name in (
        'test_auth_scope_and_revision','test_cold_start_content_fallback_and_business_constraints',
        'test_final_revalidation_discards_newly_hidden_and_price_changed','test_verified_style_evidence_included_only_when_review_enabled')]
    result=inherited.child('Business',sources,tests)
    save('atelier-compatibility.json',result)
    print(json.dumps({k:v for k,v in result.items() if k not in ('log','cases','source_hashes')}))
    if result['status']!='PASS':print(result['log']);raise SystemExit(1)


if __name__=='__main__':
    {'inventory':inventory,'inventory-final':inventory,'pg-integration':pg_integration,'pg-timeout':pg_integration,'response-edges':response_edges,
     'final-business':final_business,'atelier-compatibility':atelier_compatibility}[sys.argv[1]]()
