"""Offline child fixtures only. No deployment, serving workload or protected DB access."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone, timedelta

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / '.local-tmp/atelier-prompt11'
CANDIDATE = OUT / 'candidate'
INPUT = ROOT / 'docs/ATELIER_PROMPT10_RESULT.json'


def sha(body):
    return hashlib.sha256(body).hexdigest()


def stamp():
    return datetime.now(timezone(timedelta(hours=7))).isoformat()


def save(name, value):
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def child(role, sources, tests, extra=None):
    prior = json.loads(INPUT.read_text(encoding='utf-8'))
    container = prior['runtime_and_data']['current_runtime'][role]['id']
    payload = {'sources': sources, 'tests': tests, 'extra': extra}
    code = r'''
import sys,json,os,io,socket,unittest,contextlib,importlib.abc,importlib.util
from unittest.mock import patch
payload=json.load(sys.stdin)
sys.path.insert(0, '/srv')
os.environ.update(LUMIERE_LOAD_DOTENV='false', HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1',
 LUMIERE_RETRIEVAL_LIMITS_ENABLED='false', LUMIERE_METRICS_ENABLED='true')
sys.dont_write_bytecode=True
class Loader(importlib.abc.MetaPathFinder,importlib.abc.Loader):
 def find_spec(self,fullname,path=None,target=None):
  return importlib.util.spec_from_loader(fullname,self) if fullname in payload['sources'] else None
 def create_module(self,spec): return None
 def exec_module(self,module):
  entry=payload['sources'][module.__name__]
  module.__file__=entry['path']
  exec(compile(entry['text'],entry['path'],'exec'),module.__dict__)
sys.meta_path.insert(0,Loader())
def ids(suite):
 if isinstance(suite,unittest.TestSuite):return sum([ids(t) for t in suite],[])
 return [suite.id()]
stream=io.StringIO()
original_connect=socket.socket.connect
allowed_network=set()
def guarded_connect(sock,address):
 if address not in allowed_network:raise AssertionError('Network denied')
 return original_connect(sock,address)
with patch.object(socket.socket,'connect',guarded_connect), contextlib.redirect_stdout(stream), contextlib.redirect_stderr(stream):
 if payload['extra']:
  namespace={'allowed_network':allowed_network}
  exec(compile(payload['extra'],'<prompt11-offline-profile>','exec'),namespace)
  receipt=namespace['receipt']
 else:
  suite=unittest.defaultTestLoader.loadTestsFromNames(payload['tests']); cases=ids(suite)
  result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
  receipt={'status':'PASS' if result.wasSuccessful() else 'FAIL','executions':result.testsRun,
   'cases':cases,'failures':len(result.failures),'errors':len(result.errors),'skipped':len(result.skipped)}
receipt.update(log=stream.getvalue(),network_denied=not allowed_network,
 network_scope='ephemeral child-owned loopback fixture only' if allowed_network else 'all sockets denied',
 container_file_writes=0,protected_database_connections=0)
print(json.dumps(receipt))
'''
    run = subprocess.run(['docker', 'exec', '-i', '-e', 'PYTHONDONTWRITEBYTECODE=1', container,
                          'python', '-B', '-c', code], input=json.dumps(payload).encode(),
                         capture_output=True, timeout=90, check=True)
    result = json.loads(run.stdout)
    result.update(at=stamp(), role=role, source_hashes={k: sha(v['text'].encode()) for k, v in sources.items()},
                  execution_scope='Separate child, in-memory source overrides; no PID1 acceptance')
    return result


def entry(path, logical):
    return {'path': '/srv/' + logical, 'text': path.read_text(encoding='utf-8-sig')}


def tests(role, candidate):
    if role == 'AI':
        names = ['test_business_catalog', 'test_public_recommendation', 'test_prompt08_recommendation_failures',
                 'test_product_visibility', 'test_recommendation_contract']
        sources = {n: entry(ROOT / 'AI/tests' / (n + '.py'), 'AI/tests/' + n + '.py') for n in names}
        sources['test_search_service'] = entry(ROOT / 'AI/tests/test_search_service.py', 'AI/tests/test_search_service.py')
        sources['test_catalog_trace'] = entry(CANDIDATE / 'AI/tests/test_catalog_trace.py', 'AI/tests/test_catalog_trace.py')
        sources['test_catalog_transport'] = entry(CANDIDATE / 'AI/tests/test_catalog_transport.py', 'AI/tests/test_catalog_transport.py')
        sources['baseline_catalog'] = entry(ROOT / '.local-tmp/atelier-prompt10/candidate/AI/jewelry_agents/business_catalog.py', 'AI/tests/baseline_catalog.py')
        if candidate:
            sources['jewelry_agents.business_catalog'] = entry(CANDIDATE / 'AI/jewelry_agents/business_catalog.py', 'AI/jewelry_agents/business_catalog.py')
        names += ['test_catalog_trace', 'test_catalog_transport']
    else:
        sources = {'test_catalog_profile': entry(OUT / 'fixtures/test_catalog_profile.py', 'backend/tests/test_catalog_profile.py')}
        if candidate:
            names = ['test_catalog_response_worker', 'test_catalog_trace']
            sources['app.routers.catalog'] = entry(CANDIDATE / 'backend/app/routers/catalog.py', 'backend/app/routers/catalog.py')
            sources['baseline_business_catalog'] = entry(ROOT / '.local-tmp/atelier-prompt10/candidate/backend/app/routers/catalog.py', 'backend/tests/baseline_business_catalog.py')
            sources['test_catalog_response_worker'] = entry(CANDIDATE / 'backend/tests/test_catalog_response_worker.py', 'backend/tests/test_catalog_response_worker.py')
            sources['test_catalog_trace'] = entry(ROOT / 'backend/tests/test_catalog_trace.py', 'backend/tests/test_catalog_trace.py')
        else:
            names = ['test_catalog_profile']
    result = child(role, sources, names)
    save(('candidate-' if candidate else 'baseline-') + role + '-tests.json', result)
    print(json.dumps({k: v for k, v in result.items() if k not in ('log', 'cases', 'source_hashes')}))
    if result['status'] != 'PASS':
        print(result['log'])
        raise SystemExit(1)


def protection():
    prior = json.loads(INPUT.read_text(encoding='utf-8'))
    expected = prior['runtime_and_data']['current_runtime']
    ids = subprocess.run(['docker', 'ps', '-q', '--no-trunc'], capture_output=True, check=True, timeout=15).stdout.decode().split()
    assert set(ids) == {v['id'] for v in expected.values()}
    rows = json.loads(subprocess.run(['docker', 'inspect', *ids], capture_output=True, check=True, timeout=15).stdout)
    states = {}
    for role, baseline in expected.items():
        d = next(d for d in rows if d['Id'] == baseline['id'])
        state = dict(id=d['Id'], image=d['Image'], config_sha256=sha(json.dumps(d['Config'], sort_keys=True).encode()),
            host_config_sha256=sha(json.dumps(d['HostConfig'], sort_keys=True).encode()),
            mounts_sha256=sha(json.dumps(d['Mounts'], sort_keys=True).encode()),
            networks={k: {x: v.get(x) for x in ('NetworkID','Aliases','IPAMConfig')} for k,v in d['NetworkSettings']['Networks'].items()},
            started_at=d['State']['StartedAt'], running=d['State']['Running'])
        assert state == baseline, 'Runtime identity/config/mount/network/start drift: '+role
        states[role] = state
    sources = {}
    for role in ('AI', 'Business'):
        paths = [r['path'] for r in prior['source_and_tests']['files'] if r['role'] == role]
        if role == 'Business':
            paths += ['backend/app/services/product_attributes.py', 'backend/app/core/database.py',
                      'backend/app/schemas/catalog.py', 'backend/app/services/product_images.py']
        code = 'from pathlib import Path\nimport hashlib\nreceipt={"status":"PASS","files":{p:hashlib.sha256(Path("/srv",p).read_bytes()).hexdigest() for p in '+repr(paths)+'}}'
        receipt = child(role, {}, [], code)
        for row in prior['source_and_tests']['files']:
            if row['role'] == role: assert receipt['files'][row['path']] == row['sha256']
        for name in paths:
            if name.startswith('backend/') and name not in [r['path'] for r in prior['source_and_tests']['files']]:
                assert receipt['files'][name] == sha((ROOT / name).read_bytes()), 'Source differs from inspected workspace file: '+name
        sources[role] = receipt
    result = {'at': stamp(), 'status': 'PASS', 'seven_runtime_seals_unchanged': True, 'states': states,
              'source_receipts': sources, 'database_reread': False,
              'data_evidence': 'Inherited Prompt10 36 seals, no protected DB connection or write in Prompt11; no fresh table-seal claim'}
    save('protection.json', result)
    print(json.dumps({k:v for k,v in result.items() if k not in ('states','source_receipts')}))


if __name__ == '__main__':
    if sys.argv[1] == 'protection':
        protection()
    elif sys.argv[1] == 'response-path':
        result = child('Business', {}, [], (OUT / 'fixtures/response_path.py').read_text(encoding='utf-8'))
        save('response-path.json', result)
        print(json.dumps({k:v for k,v in result.items() if k not in ('log','serialize_response_source')}))
    elif sys.argv[1] in ('transport', 'transport-edges'):
        sources = {
            'baseline_catalog': entry(ROOT / '.local-tmp/atelier-prompt10/candidate/AI/jewelry_agents/business_catalog.py', 'AI/tests/baseline_catalog.py'),
            'jewelry_agents.business_catalog': entry(CANDIDATE / 'AI/jewelry_agents/business_catalog.py', 'AI/jewelry_agents/business_catalog.py')}
        fixture = (OUT / 'fixtures/transport_loopback.py').read_text(encoding='utf-8')
        edges = sys.argv[1] == 'transport-edges'
        if edges:
            fixture = fixture.split('measurements = []')[0] + (OUT / 'fixtures/transport_http_edges.py').read_text(encoding='utf-8')
        result = child('AI', sources, [], fixture)
        save('transport-http-edges.json' if edges else 'transport-loopback.json', result)
        print(json.dumps({k:v for k,v in result.items() if k != 'log'}, ensure_ascii=False))
    else:
        tests(sys.argv[1], sys.argv[2] == 'candidate')
