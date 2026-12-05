"""Bounded local Prompt09 evidence. No deployment, provider I/O or serving writes."""
import hashlib
import io
import json
import statistics
import subprocess
import sys
import tarfile
import time
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import investigate_atelier_prompt08 as p

d = p.previous
ROOT = p.ROOT
OUT = ROOT / '.local-tmp/atelier-prompt09'


def save(name, value):
    OUT.mkdir(exist_ok=True, parents=True)
    with (OUT / name).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def safe_probe(container, code):
    wrapper = "import json,traceback\ntry:\n exec(compile(" + repr(code) + ",'<prompt09-probe>','exec'))\nexcept Exception as error:\n print(json.dumps({'probe_error_type':type(error).__name__,'frames':[{'file':f.filename,'line':f.lineno,'function':f.name} for f in traceback.extract_tb(error.__traceback__)]}))\n"
    result = d.audit.probe(container, wrapper)
    if 'probe_error_type' in result:
        save('retained-dependency-probe-failure.json', result)
        raise RuntimeError(str(result))
    return result


def logs(since):
    process = subprocess.run(['docker', 'logs', '--timestamps', '--since', since,
                              '--tail', '10000', d.audit.IDENTITIES['AI']],
                             capture_output=True, timeout=25, check=True)
    events = []
    for line in (process.stdout + process.stderr).decode(errors='replace').splitlines():
        start = line.find('{')
        if start < 0:
            continue
        try:
            row = json.loads(line[start:])
        except ValueError:
            continue
        if row.get('event') == 'retrieval_source_failure':
            events.append({'at': line.split()[0], **{k: row[k] for k in
                ('request_id', 'event', 'source', 'error_type', 'reason', 'duration_seconds') if k in row}})
    return events


def baseline():
    OUT.mkdir(exist_ok=True, parents=True)
    before = OUT / 'docs-before'
    before.mkdir(exist_ok=True)
    for name in ('ATELIER_SCOPE_A_ACCEPTANCE_MATRIX.json', 'ATELIER_KNOWN_ISSUES.md', 'ATELIER_OPERATOR_DECISIONS.md'):
        with (before / name).open('xb') as stream:
            stream.write((ROOT / 'docs' / name).read_bytes())
    inherited = read(ROOT / '.local-tmp/atelier-prompt08/final-readonly.json')
    states = d.states()
    data = d.audit.probe(d.B, d.old.DATA)
    assets = d.audit.probe(d.B, d.ASSETS)
    assert states == inherited['states'], 'runtime state drift'
    assert data['seals'] == inherited['data']['seals'], 'protected table drift'
    assert assets == inherited['assets'], 'accepted image drift'
    sources = [p.file_evidence('AI', path, '/srv/' + path) for path in (
        'AI/api.py', 'AI/jewelry_agents/public_recommendation.py',
        'AI/jewelry_agents/business_catalog.py', 'AI/jewelry_agents/retrieval.py',
        'shared/retrieval_limits.py', 'shared/observability.py')]
    assert all(row['runtime_sha256'] == row['local_sha256'] for row in sources)
    value = {'at': d.stamp(), 'states': states, 'data': data, 'assets': assets,
             'source': sources, 'delta3': d.source_parity(d.sealed(), 'sha256'),
             'delta6': d.delta6('sha256'), 'containment': d.contained()}
    save('baseline.json', value)
    records = read(ROOT / '.local-tmp/atelier-prompt08/recommendation-bounded-repeated-http.json')['records']
    events = logs('2026-12-04T03:00:00Z')
    matches = [{'anchor': row['anchor']['id'], 'request_id': row['request_id'],
                'status': row['response']['status'], 'seconds': row['seconds'],
                'failures': [event for event in events if event['request_id'] == row['request_id']]}
               for row in records]
    save('prompt08-degraded-correlation.json', {'at': d.stamp(), 'records': matches,
          'raw_logs_not_retained': True, 'tail_limit': 10000})
    print(json.dumps({'baseline': 'PASS', 'tables': len(data['seals']),
                     'session_rows': data['seals']['user_sessions']['rows'], 'correlation': matches}))


def get(path):
    started = time.monotonic()
    try:
        with urllib.request.urlopen('http://127.0.0.1:18080' + path, timeout=35) as response:
            return {'status': response.status, 'request_id': response.headers.get('x-request-id'),
                    'body': json.load(response), 'seconds': time.monotonic() - started}
    except urllib.error.HTTPError as response:
        return {'status': response.code, 'request_id': response.headers.get('x-request-id'),
                'body': json.load(response), 'seconds': time.monotonic() - started}


def resources():
    raw = d.audit.docker('stats', '--no-stream', '--format', '{{json .}}',
                        *d.audit.IDENTITIES.values()).decode()
    return [json.loads(line) for line in raw.splitlines()]


METRICS = r'''
import json,os,httpx
from prometheus_client.parser import text_string_to_metric_families
with httpx.Client(trust_env=False,timeout=5) as client:
 response=client.get('http://127.0.0.1:8000/internal/metrics',headers={'Authorization':'Bearer '+os.environ['LUMIERE_METRICS_TOKEN']})
 assert response.status_code==200
 samples=[]
 for family in text_string_to_metric_families(response.text):
  for sample in family.samples:
   if sample.name in ('lumiere_ai_stage_seconds_sum','lumiere_ai_stage_seconds_count','lumiere_http_duration_seconds_sum','lumiere_http_duration_seconds_count'):
    samples.append({'name':sample.name,'labels':sample.labels,'value':sample.value})
 health=client.get('http://127.0.0.1:8000/health/semantic')
print(json.dumps({'samples':samples,'semantic':health.json()}))
'''


def workload(baseline=None):
    # Route bytes and safety gates are checked before *each* workload, not just inherited.
    baseline = baseline or read(OUT / 'baseline.json')
    sources = baseline['source']
    for row in sources:
        current = p.file_evidence('AI', row['path'], row['destination'])
        assert current['runtime_sha256'] == row['runtime_sha256']
    assert d.contained() == baseline['containment']
    catalog = []
    pages = []
    for page in range(1, 6):
        response = get('/api/products?page=' + str(page) + '&page_size=100')
        pages.append({k: v for k, v in response.items() if k != 'body'})
        catalog.extend(response['body']['items'])
    live = {item['id']: item for item in catalog}
    anchors = (2, 33, 11, 12, 3, 7, 4, 6)
    assert len(live) == 499 and 1 not in live
    assert all(live[pid]['is_visible'] and live[pid]['stock'] > 0 for pid in anchors)
    outputs = []
    for label, concurrency in (('sequential', 1), ('bounded_concurrent', 2)):
        assert d.contained() == baseline['containment']
        before = d.audit.probe(d.audit.IDENTITIES['AI'], METRICS)
        resource_before = resources()
        since = d.stamp()
        def probe(pid):
            result = get('/ai/recommendations/v2?customer_id=GUEST&product_id=' + str(pid) + '&number=4')
            result['anchor'] = pid
            with (OUT / 'recommendation-observations.jsonl').open('a', encoding='utf-8') as stream:
                stream.write(json.dumps({'workload': label, **result}, ensure_ascii=False) + '\n')
            if result['status'] != 200:
                assert 'data' not in result['body']  # Failure never leaks stale commerce.
                return result
            ids = [item['ProductID'] for item in result['body']['data']]
            assert len(ids) == len(set(ids)) == 4 and pid not in ids
            assert result['body']['personalized'] is False
            from decimal import Decimal
            for item in result['body']['data']:
                fresh = live[item['ProductID']]
                assert fresh['stock'] == item['Stock'] > 0 and fresh['is_visible']
                assert Decimal(fresh['price_vnd']) == Decimal(item['SalePrice'])
                assert fresh['name'] == item['ProductName'] and item['verified_source'] == 'business_api'
            return result
        with ThreadPoolExecutor(max_workers=concurrency) as pool:
            records = list(pool.map(probe, anchors))
        after = d.audit.probe(d.audit.IDENTITIES['AI'], METRICS)
        outputs.append({'label': label, 'concurrency': concurrency, 'records': records,
                        'metrics_before': before, 'metrics_after': after,
                        'resources_before': resource_before, 'resources_after': resources(),
                        'source_failures': logs(since)})
        print(json.dumps({'workload': label, 'n': len(records),
              'ok': sum(row['body'].get('status') == 'ok' for row in records),
              'HTTP': {str(code): sum(row['status'] == code for row in records) for code in sorted({row['status'] for row in records})},
              'seconds': [round(row['seconds'], 3) for row in records]}), flush=True)
    save('serving-workload.json', {'at': d.stamp(), 'catalog_pages': pages,
          'catalog': catalog, 'workloads': outputs,
          'safety': 'Exact reviewed public local catalog+dense/Qdrant+Neo4j route; no provider branch, no restart, no failure injection.',
          'first_use': 'First naturally observed request this turn only; PID1/model already running. Not a forced cold start.'})


def isolated(label='isolated-tests', only=None):
    names = ['test_prompt08_recommendation_failures', 'test_public_recommendation',
             'test_business_catalog', 'test_product_visibility', 'test_recommendation_contract',
             'test_retrieval_limits', 'test_topk_ranking', 'test_search_service',
             'test_internal_diagnostics', 'test_dense_anchor_expansion', 'test_request_embedding']
    sources = {name: (ROOT / 'AI/tests' / (name + '.py')).read_text(encoding='utf-8-sig') for name in names}
    sources['test_observability'] = (ROOT / 'backend/tests/test_observability.py').read_text(encoding='utf-8-sig')
    changed = {'shared.retrieval_limits': 'shared/retrieval_limits.py',
               'jewelry_agents.retrieval': 'AI/jewelry_agents/retrieval.py',
               'jewelry_agents.public_recommendation': 'AI/jewelry_agents/public_recommendation.py',
               'shared.observability': 'shared/observability.py'}
    sources.update({name: (ROOT / path).read_text(encoding='utf-8-sig') for name, path in changed.items()})
    code = "sources=" + repr(sources) + "\nonly=" + repr(only) + r'''
import os,sys,io,json,socket,unittest,importlib.abc,importlib.util,contextlib
from unittest.mock import patch
os.environ.update(LUMIERE_LOAD_DOTENV='false',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',LUMIERE_RETRIEVAL_LIMITS_ENABLED='false')
class MemoryLoader(importlib.abc.MetaPathFinder,importlib.abc.Loader):
 def find_spec(self,fullname,path=None,target=None):
  return importlib.util.spec_from_loader(fullname,self) if fullname in sources else None
 def create_module(self,spec):return None
 def exec_module(self,module):
  module.__file__='/srv/'+fullname_paths.get(module.__name__,'AI/tests/'+module.__name__+'.py')
  exec(compile(sources[module.__name__],module.__file__,'exec'),module.__dict__)
fullname_paths={'shared.retrieval_limits':'shared/retrieval_limits.py','jewelry_agents.retrieval':'AI/jewelry_agents/retrieval.py','jewelry_agents.public_recommendation':'AI/jewelry_agents/public_recommendation.py','shared.observability':'shared/observability.py'}
sys.meta_path.insert(0,MemoryLoader())
def ids(suite):
 if isinstance(suite,unittest.TestSuite):return sum([ids(t) for t in suite],[])
 return [suite.id()]
stream=io.StringIO()
with patch.object(socket.socket,'connect',side_effect=AssertionError('Real network forbidden')),contextlib.redirect_stdout(stream),contextlib.redirect_stderr(stream):
 suite=unittest.defaultTestLoader.loadTestsFromNames([only] if only else [n for n in sources if n not in fullname_paths]);cases=ids(suite)
 result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
print(json.dumps({'status':'PASS' if result.wasSuccessful() else 'FAIL','executions':result.testsRun,'cases':cases,
 'unique_ids':len(set(cases)),'failures':len(result.failures),'errors':len(result.errors),
 'network_denied':True,'container_file_writes':0,'model_loads':0,'new_schemas':0,'log':stream.getvalue()}))
'''
    result = d.audit.probe(d.audit.IDENTITIES['AI'], code)
    result['source_hashes'] = {path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest() for path in changed.values()}
    save(label + '.json', result)
    print(json.dumps({k: v for k, v in result.items() if k not in ('log', 'cases')}))
    if result['status'] != 'PASS':
        print(result['log'][-18000:])
        raise SystemExit(1)


def dependencies():
    code = r'''
import json,time,ast,inspect,httpx
from jewelry_agents import business_catalog as c,retrieval as r
from unittest.mock import patch
from neo4j import Query,READ_ACCESS
page_times=[]
original=c.requests.Session.get
def get(self,*args,**kwargs):
 started=time.monotonic()
 response=original(self,*args,**kwargs)
 page_times.append({'page':kwargs['params']['page'],'seconds':time.monotonic()-started,'bytes':len(response.content)})
 return response
started=time.monotonic()
with patch.object(c.requests.Session,'get',get):catalog=c._fetch_catalog()
catalog_seconds=time.monotonic()-started
graph=[]
driver=r.get_graph_driver()
for pid in (2,11):
 started=time.monotonic()
 rows=r._graph_search_candidates('',{'reference_product':catalog[pid],'required_relationships':[]},driver=driver)
 graph.append({'anchor':pid,'seconds':time.monotonic()-started,'candidates':len(rows)})
tree=ast.parse(inspect.getsource(r._graph_search_candidates))
cypher=next(n.value.value for n in ast.walk(tree) if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='cypher' for t in n.targets) and '$source_id' in n.value.value)
from shared.verified_attributes import CATALOG_OWNER,REVIEW_OWNER,reviews_enabled
reference=catalog[2]
with driver.session(default_access_mode=READ_ACCESS) as session:
 summary=session.run(Query('PROFILE '+cypher,timeout=5),source_id=2,category=reference['CategoryID'],material=reference['MaterialID'],gemstone=reference['GemstoneID'],required=[],styles=[],review_enabled=reviews_enabled(),catalog_owner=CATALOG_OWNER,review_owner=REVIEW_OWNER).consume()
 def plan(node):
  return {'operator':node['operatorType'],'rows':node.get('rows'),'db_hits':node.get('dbHits'),'children':[plan(x) for x in node.get('children',[])]}
 profile=plan(summary.profile)
driver.close()
client=r.qdrant_client
from qdrant_client import QdrantClient
client=QdrantClient(url=r.QDRANT_URL,timeout=3)
info=client.get_collection(r.QDRANT_COLLECTION)
point=client.retrieve(r.QDRANT_COLLECTION,ids=[2],with_vectors=True)[0]
started=time.monotonic()
points=client.query_points(r.QDRANT_COLLECTION,query=point.vector,limit=100,with_payload=True).points
vector={'seconds':time.monotonic()-started,'dimension':info.config.params.vectors.size,'distance':info.config.params.vectors.distance.value,'returned':len(points),'query_kind':'Stored anchor vector; Qdrant latency only, not public text embedding'}
client.close()
print(json.dumps({'catalog_seconds':catalog_seconds,'catalog_count':len(catalog),'catalog_pages':page_times,'graph':graph,'graph_profile':profile,'qdrant':vector,'model_loaded':False,'read_only':True}))
'''
    value = safe_probe(d.audit.IDENTITIES['AI'], code)
    sql = r'''
import json
from sqlalchemy import text
from app.core.database import engine
from app.routers.catalog import public_product_query
from app.models import Product
with engine.connect() as connection:
 connection.execute(text('SET TRANSACTION READ ONLY'))
 activity=[dict(row._mapping) for row in connection.execute(text("SELECT state,wait_event_type,count(*) AS connections FROM pg_stat_activity WHERE datname=current_database() GROUP BY state,wait_event_type"))]
 query=public_product_query().where(Product.is_visible.is_(True)).order_by(Product.id).limit(100)
 compiled=query.compile(engine,compile_kwargs={'literal_binds':True})
 plan=connection.execute(text('EXPLAIN (ANALYZE,BUFFERS,FORMAT JSON) '+str(compiled))).scalar()[0]
 def summarize(node):
  return {k:node[k] for k in ('Node Type','Actual Rows','Actual Total Time','Shared Hit Blocks','Shared Read Blocks') if k in node}|{'Plans':[summarize(p) for p in node.get('Plans',[])]}
 print(json.dumps({'activity':activity,'catalog_plan':summarize(plan['Plan']),'planning_ms':plan['Planning Time'],'execution_ms':plan['Execution Time'],'pool_configuration_only':{'size':engine.pool.size(),'max_overflow':engine.pool._max_overflow,'timeout':engine.pool.timeout()},'PID1_pool_occupancy':'Not exposed by existing diagnostics; child pool occupancy is not worker evidence','read_only':True}))
'''
    value['business_SQL'] = safe_probe(d.B, sql)
    save('dependency-measurements.json', {'at': d.stamp(), **value})
    print(json.dumps(value))


def comparison(evidence_name='isolated-before-after'):
    """Comparable deterministic source-contention experiment; not a live latency claim."""
    paths = {'shared.retrieval_limits': 'shared/retrieval_limits.py',
             'jewelry_agents.retrieval': 'AI/jewelry_agents/retrieval.py',
             'jewelry_agents.public_recommendation': 'AI/jewelry_agents/public_recommendation.py',
             'shared.observability': 'shared/observability.py'}
    current = {name: (ROOT / path).read_text(encoding='utf-8-sig') for name, path in paths.items()}
    old = {}
    for name, path in paths.items():
        raw, _ = d.old.file_bytes(d.audit.IDENTITIES['AI'], '/srv/' + path)
        old[name] = raw.decode('utf-8-sig')
    all_results = {}
    for label, sources in (('before', old), ('after', current)):
        code = "sources=" + repr(sources) + r'''
import os,sys,importlib.abc,importlib.util,socket,json,time,threading,statistics
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
os.environ.update(LUMIERE_LOAD_DOTENV='false',LUMIERE_RETRIEVAL_LIMITS_ENABLED='true',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1')
class Loader(importlib.abc.MetaPathFinder,importlib.abc.Loader):
 def find_spec(self,fullname,path=None,target=None):return importlib.util.spec_from_loader(fullname,self) if fullname in sources else None
 def create_module(self,spec):return None
 def exec_module(self,module):
  module.__file__='/srv/'+module.__name__.replace('.','/')+'.py'
  exec(compile(sources[module.__name__],module.__file__,'exec'),module.__dict__)
sys.meta_path.insert(0,Loader())
with patch.object(socket.socket,'connect',side_effect=AssertionError('Network forbidden')):
 from jewelry_agents import public_recommendation as service,retrieval as r
 from shared.retrieval_limits import SourceGate
 catalog={pid:{'ProductID':pid,'ProductName':'Fixture '+str(pid),'CategoryID':1,'MaterialID':2,'GemstoneID':6,'Category':'Ring','Material':'Silver','Gemstone':'CZ','Price':'100.25','Stock':3} for pid in (2,33,11,12,3,7,4,6,69,70,71,72)}
 source_calls={'dense':0,'graph':0};lock=threading.Lock();active={'dense':0,'graph':0};peak={'dense':0,'graph':0}
 def dense(query,top_k,eligible_ids,**kwargs):
  with lock:source_calls['dense']+=1;active['dense']+=1;peak['dense']=max(peak['dense'],active['dense'])
  try:
   time.sleep(.04)
   return [{'ProductID':pid,'score':.7} for pid in sorted(eligible_ids,reverse=True)]
  finally:
   with lock:active['dense']-=1
 def graph(query,understanding):
  with lock:source_calls['graph']+=1;active['graph']+=1;peak['graph']=max(peak['graph'],active['graph'])
  try:
   time.sleep(.02);anchor=understanding['reference_product']['ProductID']
   return [{'ProductID':pid,'paths':[{'relationship':'MADE_OF','target_id':2,'source_product_id':anchor,'candidate_product_id':pid}]} for pid in sorted(catalog) if pid!=anchor]
  finally:
   with lock:active['graph']-=1
 def fetch():time.sleep(.01);return {pid:dict(row) for pid,row in catalog.items()}
 result={}
 with patch.object(service,'fetch_catalog',side_effect=fetch),patch.object(r,'_search_qdrant',side_effect=dense),patch.object(r,'_graph_search_candidates',side_effect=graph):
  for label,concurrency in [('sequential',1),('concurrent',2)]:
   dense_gate,graph_gate=SourceGate('fixture-dense'),SourceGate('fixture-graph')
   before=dict(source_calls);rows=[]
   try:
    with patch.object(r,'_dense_gate',dense_gate),patch.object(r,'_graph_gate',graph_gate),ThreadPoolExecutor(max_workers=concurrency) as pool:
     def run(pid):
      started=time.monotonic();items,degraded=service.recommend_public(pid,4)
      return {'anchor':pid,'seconds':time.monotonic()-started,'degraded':degraded,'items':items}
     rows=list(pool.map(run,(2,33,11,12,3,7,4,6)))
    result[label]={'records':rows,'source_calls':{k:source_calls[k]-before[k] for k in before},'peak_source_workers':dict(peak)}
   finally:dense_gate.close();graph_gate.close()
 print(json.dumps(result))
'''
        all_results[label] = safe_probe(d.audit.IDENTITIES['AI'], code)
    reference = {row['anchor']: row['items'] for row in all_results['before']['sequential']['records']}
    for label in ('sequential', 'concurrent'):
        assert all(row['items'] == reference[row['anchor']] and not row['degraded']
                   for row in all_results['after'][label]['records'])
    assert any(row['degraded'] for row in all_results['before']['concurrent']['records'])
    save(evidence_name + '.json', {'at': d.stamp(), 'results': all_results,
         'source_hashes': {path: hashlib.sha256((ROOT / path).read_bytes()).hexdigest() for path in paths.values()},
         'same_full_source_ranking_and_fields': True,
         'scope': '32 synthetic recommendation calls: 8 sequential +8 concurrent per version; same .01s catalog/.04s dense/.02s graph fixtures, concurrency1/2, no network/model/serving writes. Not counted as unit test executions; no actual serving improvement claim.'})
    print(json.dumps({version: {label: {'n': len(batch['records']),
         'full_source': sum(not row['degraded'] for row in batch['records']),
         'latency': {'min': min(row['seconds'] for row in batch['records']),
                     'median': statistics.median(row['seconds'] for row in batch['records']),
                     'max': max(row['seconds'] for row in batch['records'])},
         'source_calls': batch['source_calls'], 'peak_source_workers': batch['peak_source_workers']}
         for label, batch in result.items()} for version, result in all_results.items()}))


def seal(version='v2'):
    tests = read(OUT / 'isolated-tests-v2.json')
    comparison = read(OUT / 'isolated-before-after-v2.json')
    assert tests['status'] == 'PASS' and tests['source_hashes'] == comparison['source_hashes']
    directory = OUT / ('sealed-recommendation-delta-' + version)
    directory.mkdir(exist_ok=False)
    files = []
    contents = {}
    for path, digest in tests['source_hashes'].items():
        body = (ROOT / path).read_bytes()
        assert hashlib.sha256(body).hexdigest() == digest
        raw = d.audit.docker('cp', d.audit.IDENTITIES['AI'] + ':/srv/' + path, '-')
        with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
            member = archive.getmembers()[0]
            previous = archive.extractfile(member).read()
            metadata = {key: getattr(member, key) for key in ('uid', 'gid', 'mode', 'mtime')}
        baseline = next(row for row in read(OUT / 'baseline.json')['source'] if row['path'] == path)
        assert hashlib.sha256(previous).hexdigest() == baseline['runtime_sha256']
        assert metadata == baseline['metadata']
        files.append({'role': 'AI', 'path': path, 'destination': '/srv/' + path,
                      'sha256': digest, 'rollback_sha256': hashlib.sha256(previous).hexdigest(),
                      'metadata': metadata})
        contents[path] = body, previous
    archives = []
    for name, index, field in (('source.tar', 0, 'sha256'), ('rollback.tar', 1, 'rollback_sha256')):
        with tarfile.open(directory / name, 'x') as archive:
            for row in files:
                content = contents[row['path']][index]
                member = tarfile.TarInfo(row['destination'].lstrip('/'))
                member.size = len(content)
                for key, value in row['metadata'].items():
                    setattr(member, key, value)
                archive.addfile(member, io.BytesIO(content))
        with tarfile.open(directory / name) as archive:
            members = archive.getmembers()
            assert len(members) == 4
            for member, row in zip(members, files):
                assert member.isfile() and member.name == row['destination'].lstrip('/')
                assert hashlib.sha256(archive.extractfile(member).read()).hexdigest() == row[field]
                assert all(getattr(member, key) == value for key, value in row['metadata'].items())
        archives.append({'path': str((directory / name).relative_to(ROOT)).replace('\\', '/'),
                         'sha256': hashlib.sha256((directory / name).read_bytes()).hexdigest()})
    manifest = {'at': d.stamp(), 'status': 'SEALED_NOT_DEPLOYED', 'files': files,
                'archives': archives, 'metadata_rule': 'Preserve exact prior UID/GID/mode/mtime for source and rollback; source content identified by SHA256.',
                'tests': str((OUT / 'isolated-tests-v2.json').relative_to(ROOT)).replace('\\', '/'),
                'comparison': str((OUT / 'isolated-before-after-v2.json').relative_to(ROOT)).replace('\\', '/'),
                'affected_services': ['AI'], 'configuration_changes': 0, 'schema_changes': 0}
    with (directory / 'manifest.json').open('x', encoding='utf-8') as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=2)
    print(json.dumps({'sealed': manifest['status'], 'files': len(files), 'archives': archives,
                      'manifest_sha256': hashlib.sha256((directory / 'manifest.json').read_bytes()).hexdigest()}))


def final(label='final-readonly-v2'):
    baseline = read(OUT / 'baseline.json')
    data = d.audit.probe(d.B, d.old.DATA)
    states = d.states()
    assets = d.audit.probe(d.B, d.ASSETS)
    assert states == baseline['states']
    assert data['seals'] == baseline['data']['seals']
    assert assets == baseline['assets']
    actual = [p.file_evidence('AI', row['path'], row['destination']) for row in baseline['source']]
    for row, initial in zip(actual, baseline['source']):
        assert row['runtime_sha256'] == initial['runtime_sha256'] and row['metadata'] == initial['metadata']
    loaded = {role: d.audit.diagnostic(role) for role in ('AI', 'Business')}
    assert all(row['loaded_parity'] for value in loaded.values() for row in value['loaded_sources'])
    save(label + '.json', {'at': d.stamp(), 'status': 'PASS_PROTECTED_BASELINE_RUNTIME_UNCHANGED',
          'states': states, 'data': data, 'assets': assets, 'source': actual,
          'loaded': loaded, 'delta3': d.source_parity(d.sealed(), 'sha256'),
          'delta6': d.delta6('sha256'), 'containment': d.contained(),
          'accounting': d.audit.probe(d.B, d.audit.ACCOUNTING),
          'serving_source_config_schema_mutations': 0, 'runtime_restarts': 0,
          'provider_payment_calls': 0, 'agent_session_mutations': 0})
    print(json.dumps({'protected_tables': len(data['seals']), 'sessions': data['seals']['user_sessions']['rows'],
                      'images': len(assets['images']), 'usage': data['seals']['atelier_ai_usage']['rows'],
                      'holds': data['outstanding_neurons'], 'runtime_unchanged': True}))


def documents():
    now = d.stamp()
    status = 'SOURCE_ISOLATED_PASS_CURRENT_CONTENTION_IDENTIFIED_DEPLOYMENT_PENDING_SCOPE_A_PARTIAL_PRODUCTION_BLOCKED'
    final_state = read(OUT / 'final-readonly-v2.json')
    seal_path = OUT / 'sealed-recommendation-delta-v2/manifest.json'
    manifest = read(seal_path)
    def reference(path):
        return {'path': str(path.relative_to(ROOT)).replace('\\', '/'),
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
    def write(name, value):
        with (ROOT / 'docs' / name).open('x', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
    def distribution(rows):
        values = [row['seconds'] for row in rows]
        return {'n': len(values), 'minimum': min(values), 'median': statistics.median(values),
                'maximum': max(values), 'unit': 'seconds', 'percentiles': 'Not reported for n=8; no production reliability/SLA inference.'}
    workload = read(OUT / 'serving-workload.json')
    current = []
    for batch in workload['workloads']:
        before = {(s['name'], tuple(sorted(s['labels'].items()))): s['value'] for s in batch['metrics_before']['samples']}
        deltas = [{**s, 'value': s['value'] - before.get((s['name'], tuple(sorted(s['labels'].items()))), 0)}
                  for s in batch['metrics_after']['samples']]
        current.append({'label': batch['label'], 'concurrency': batch['concurrency'],
            'latency': distribution(batch['records']), 'HTTP': {'200': len(batch['records'])},
            'full_source_success': sum(row['body']['status'] == 'ok' for row in batch['records']),
            'degraded': sum(row['body']['status'] == 'degraded' for row in batch['records']),
            'reasons': batch['source_failures'],
            'stage_metric_deltas': [s for s in deltas if s['value'] and
                 (s['name'].startswith('lumiere_ai_stage') or s['labels'].get('route') == '/recommendations/v2')]})
    comparisons = read(OUT / 'isolated-before-after-v2.json')
    comparison_summary = {version: {name: {'latency': distribution(batch['records']),
         'full_source': sum(not row['degraded'] for row in batch['records']),
         'degraded': sum(bool(row['degraded']) for row in batch['records']),
         'source_calls': batch['source_calls'], 'peak_source_workers': batch['peak_source_workers']}
         for name, batch in batches.items()} for version, batches in comparisons['results'].items()}
    tests = [read(OUT / name) for name in ('isolated-tests.json', 'isolated-tests-final.json', 'isolated-tests-v2.json')]
    inherited_cases = read(ROOT / '.local-tmp/atelier-prompt08/recommendation-container-tests.json')['cases']
    assert set(inherited_cases) <= set(tests[-1]['cases'])
    assert tests[-1]['source_hashes'] == comparisons['source_hashes'] == {row['path']: row['sha256'] for row in manifest['files']}
    expected = {row['destination']: {'sha256': row['runtime_sha256'], 'metadata': row['metadata']} for row in final_state['source']}
    for row in manifest['files']:
        expected[row['destination']] = {'sha256': row['sha256'], 'metadata': row['metadata']}
    proposal = {'at': now, 'status': 'NOT_APPROVED_NOT_DEPLOYED_V2_ONLY',
        'required_by': 'Operator Prompt09 sections XII/XIV: separate approval for every serving source/config mutation; prior Delta3 approval cannot be reused.',
        'manifest': reference(seal_path), 'archives': manifest['archives'], 'files': manifest['files'],
        'affected_services': ['AI 8595ec52beef only'], 'Business_Frontend_other_services': 'No installation or restart.',
        'source_config_schema': 'Four AI source destinations only; config/schema/provider/model/campaign changes zero.',
        'effective_targeted_AI_manifest': expected,
        'effective_other_manifests': {'Delta3': final_state['delta3'], 'Delta6': final_state['delta6'],
            'rule': 'No overlap with recommendation delta. Retain all accepted Delta3/effective Delta6 bytes+metadata, never compare approved atelier_orders.py overlap against obsolete Delta6 hash.'},
        'preflight': ['Fresh explicit approval bound to this manifest SHA256 and both archive digests.',
            'Verify local tested source hashes, archive members (regular files only, exact four destinations), hashes, UID/GID/mode/mtime.',
            'Fresh same seven IDs/config/mount/network/image seals; capture current started_at and all36 table/image seals. New session drift must be attributed, not overwritten.',
            'Verify exact four runtime rollback hashes+metadata and all unaffected sources. On any drift stop; do not force obsolete checksum.',
            'Confirm campaigns CLOSED, policies absent, production AI/image/dispatch/custom commerce disabled and300 holds retained.',
            'No need to solve production provider/real-commerce prerequisites for disabled local recommendation deployment.'],
        'transport': 'After approval only: stop exact AI container; send sealed source.tar bytes through established safe_docker.api PUT /containers/8595ec52beef/archive?path=/&copyUIDGID=false&noOverwriteDirNonDir=true with binary_tar=True. Verify while stopped; start same container. Metadata-preserving method from Delta3; do not use ownership-rewriting CLI cp.',
        'restart_scope': {'AI_deployment_stop_start_max': 1, 'AI_rollback_stop_start_max': 1, 'other_services': 0},
        'readiness': 'Bounded at most35 health/live+Docker health observations at1s intervals (2s HTTP timeout each); then cheap health/semantic at2s intervals at most65 observations to cover existing120s background warmup. Query health/ready once after semantic readiness. Distinguish API liveness from model readiness. No duplicate model warmup, provider call or unlimited polling.',
        'post_deploy': ['Verify exact hashes+UID/GID/mode/mtime and effective expected manifest, unchanged other services and Delta3/Delta6.',
            'Existing declared PID1 diagnostics plus fresh startup/readiness evidence; do not claim direct memory attestation for unlisted recommendation modules.',
            'One8-anchor sequential plus one8-anchor concurrency2 public workload, same number4, with safe metrics/resource snapshots and fresh candidate price/stock/name checks.',
            'Record source counts/reasons and wait/latency tradeoff. No assertion that every optional source must always succeed; resolve reproducible admission failures while work fits original budgets.',
            'Reuse valid four-category browser evidence if frontend unchanged; targeted new rendering check if actual response contract differs.',
            'Verify36 table seals/5images/10usage/300holds and disabled gates after acceptance.'],
        'rollback': 'On installation/readiness/assertion failure: preserve labeled stage, expected/actual hash+metadata diagnostics; stop AI if necessary, install exact rollback.tar through same raw archive transport, verify four rollback hashes+metadata before start; same bounded readiness and all unaffected source/data checks. Never restore DB or reset legitimate sessions. If rollback fails, stop and report; no repeated restart loop.',
        'expected_behavior': 'One source worker plus at most one waiting public caller. Admission and execution share original budget; no cross-query result sharing/cache/retry. Successful-source rankings unchanged; concurrent degraded rankings can change when previously rejected source now contributes.',
        'risks': ['Waiting can increase response latency and hold up to one extra sync request thread per source; overload, timeout and cooldown can still degrade.',
            'A Python worker already running cannot be forcibly cancelled; late work stays bounded and its result is discarded. Shutdown wakes pending caller. No new ASGI disconnect cancellation guarantee.',
            'Initial/final full catalog pagination and no overall aggregate recommendation deadline remain existing contracts. Historical final-catalog503 deeper cause remains unknown.',
            'AI restart naturally initializes its existing local model under current startup policy. This turn did not restart or reload it.'],
        'regressions': reference(OUT / 'isolated-tests-v2.json'),
        'comparison': reference(OUT / 'isolated-before-after-v2.json'),
        'superseded_not_installable': '.local-tmp/atelier-prompt09/sealed-recommendation-delta (v1): retained unchanged; deadline test subsequently exposed defect. Only v2 proposed.'}
    write('ATELIER_PROMPT09_DEPLOYMENT_PROPOSAL.json', proposal)
    remaining = 'Approve and deploy exact sealed recommendation v2, then verify actual serving8sequential+8concurrency2 with stage/source/candidate evidence. Historical deeper503cause remains unknown; explicit operator local residual-risk decision follows current acceptance, not invented closure.'
    matrix_path = ROOT / 'docs/ATELIER_SCOPE_A_ACCEPTANCE_MATRIX.json'
    matrix = read(matrix_path)
    assert reference(matrix_path)['sha256'] == reference(OUT / 'docs-before' / matrix_path.name)['sha256']
    matrix.update(at=now, status='PARTIAL_SCOPE_A_RECOMMENDATION_SOURCE_FIX_VERIFIED_SERVING_DEPLOYMENT_PENDING',
                  remaining_applicable_gap=remaining)
    for item in matrix['items']:
        item['prompt09_applicability'] = {'evidence': 'docs/ATELIER_PROMPT09_RESULT.json',
            'serving': 'Unchanged source/runtime; prior scoped serving evidence remains applicable.',
            'isolated_delta': 'Four AI source files; original fail-fast defaults for chat/Atelier retained. Affected82offline tests PASS.' if item['number'] in (2, 3, 9, 13, 18, 19) else 'No affected application contract change; inherited scope/limitations retained.'}
        if item['number'] == 2:
            item.update(status='PARTIAL_CURRENT_FUNCTIONAL_PASS_ISOLATED_CONTENTION_FIX_PASS_DEPLOYMENT_PENDING',
                current_source_runtime_applicability='Serving remains pre-fix; final four-file local AI delta v2 tested/sealed, no deployment.',
                affected_regressions='82 final unique offline tests PASS, includes all39Prompt08 IDs; no serving failure injection.',
                new_checks=['Prompt08 nine degraded:8dense in_flight,1graph in_flight; no timeout in those9.',
                            'Prompt09 actual16GET200: sequential8full-source; concurrency2 fourfull-source/fourdegraded dense in_flight.',
                            'Final synthetic before/after concurrency2 full-source2/8->8/8, unchanged single worker; waiting increases median latency; no serving improvement claim.'],
                actual_serving_vs_isolated='Current functional serving PASS; reproducible contention fix only isolated PASS. Historical final-catalog503 deepercause OPEN.',
                pending_operator_input=remaining)
    matrix['prompt09_result'] = 'docs/ATELIER_PROMPT09_RESULT.json'
    matrix_path.write_text(json.dumps(matrix, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    scope_b = {'status': 'PREPARED_ONLY_NOT_ACTIVATED',
        'plan_inherited': reference(ROOT / 'docs/ATELIER_PROMPT07_PROVIDER_SAFETY_PLAN.json'),
        'recommendation': 'Existing option C: new supervised explicit-risk local campaign; production ATELIER-004 stays BLOCKED.',
        'missing_evidence': ['Redacted Groq org/project/account alias and credential label mapping, scopes/status/expiry; Cloudflare exact account/token-label scope. No secret values.',
            'Current usage/headroom including shared consumers, fixed/trailing windows, existing unknown/held exposure; reuse prior dashboard observations only as dated evidence.',
            'Applicable enforcement scope and in-flight/reject/timeout/overage billing evidence. Explicitly accept residual unknown per-request/financial exposure for bounded local scope; do not label6000tokens/60neurons hard bounds.'],
        'proposed_authorization_NOT_APPROVED': {'owner': 'Customer13, existing valid authenticated session; approver identity/time not filled',
            'roles': 'Operator supervises each generation; Admin7/Staff6 only within separately stated read scope; no quote/order/payment/fulfillment writes.',
            'new_campaign': True, 'operations': ['Ring content+image; human pause', 'Necklace content+image; human pause', 'Earrings content+image; human pause', 'Bracelet content+image; human pause', 'One accepted ring image-only regeneration; human pause'],
            'Groq_model': 'openai/gpt-oss-120b', 'Cloudflare_model': '@cf/black-forest-labs/flux-1-schnell',
            'max_new_calls': {'Groq_POST': 4, 'FLUX_POST': 5, 'provider_metadata_GET': 0},
            'local_reservations_only': {'max_new_tokens': 24000, 'max_new_neurons': 300,
                'existing_neuron_holds': 300, 'worst_case_combined_neuron_holds': 600,
                'note': 'Arithmetic for proposal only, not installed caps/headroom/financial ceiling. Fresh approval must explicitly cover cumulative historical rows+new calls/holds; cap300 would not admit another300 held. Never reset ledger or release old holds.'},
            'limits': {'concurrency_global_provider_owner': 1, 'shared_calls_per60s': 1,
                'cooldown_seconds': 30, 'reservation_TTL_seconds': 180, 'campaign_expiry_max_minutes': 60,
                'image_attempts_per_design_including_failure_unknown': 3, 'owner_lifetime_image_attempts': 12},
            'unknown_outcome': 'Stop on first failure/unknown; no automatic replay/retry/new attempt. Retain full hold, durable invocation state and recovery lineage; explicit reconciliation before any later operation.',
            'closure': 'Close new campaign and revoke effective policies on completion/failure/expiry; verify both old campaigns remain CLOSED and all holds retained.'},
        'approval_requirements': 'Fresh real approver/time/expiry, exact new campaign/owner/account/evidence digests, cumulative limits and explicit residual risk; separate source/config activation approval if needed. No campaign/policy/credentials provisioned now.',
        'commerce_prerequisites': 'Real settlement, automatic manufacturing inputs and public hosting are separate; do not require all of them before bounded local AI UAT.'}
    successful = sum(test['executions'] for test in tests)
    unique = len(set(sum([test['cases'] for test in tests], [])))
    result = {'at': now, 'status': status, 'current_checkpoint': {'at': now, 'status': status,
        'database': 'lumiere_test_original_data', 'alembic': '20261203_0020', 'ingress': 'http://127.0.0.1:18080/',
        'runtime': final_state['states'], 'next_action': remaining},
        'inherited_checkpoint': reference(ROOT / 'docs/ATELIER_PROMPT08_RESULT.json'),
        'diagnosis': {'Prompt08_degraded': {'requests': 16, 'ok': 7, 'degraded': 9,
            'dense_in_flight': 8, 'graph_in_flight': 1, 'dense_timeout': 0, 'graph_timeout': 0,
            'catalog_failure': 0, 'lexical_failure': 0, 'embedding_initialization_failure_in_these9': 0,
            'evidence': reference(OUT / 'prompt08-degraded-correlation.json')},
            'root_cause': 'SourceGate is intentionally single-flight and immediately rejects overlaps. Public concurrent requests therefore lose a healthy optional source. This is admission contention, distinct from timeout/cooldown/legitimate empty results.',
            'diagnostic_difference': 'PID1 diagnostics sequential query-based search_service: lexical token rankings + dense(top_k pool)+graph expansion from dense anchors. Public path: product-reference structured attribute baseline +dense top100 filtered by eligible IDs + strict reference graph top100, sequential sources, two full catalog reads, RRF, final authoritative hydration. Diagnostic success does not prove concurrent public reliability.',
            'lexical': 'Public path has structured SQL-verified attribute baseline, no independent lexical retriever. Do not call it lexical failure or fake lexical contribution. Diagnostic search_service really does lexical retrieval.',
            'empty_source': 'Successful empty dense/graph results do not mark degraded. Optional source exceptions mark degraded; catalog failure maps503. HTTP200 and full-source contribution/relevance are separate.'},
        'actual_serving': {'recommendation_GETs': 16, 'HTTP200': 16, 'full_source': 12, 'degraded': 4,
            'candidate_checks': 64, 'anchors': [2, 33, 11, 12, 3, 7, 4, 6], 'number': 4,
            'workloads': current, 'evidence': reference(OUT / 'serving-workload.json'),
            'first_use': workload['first_use'], 'repair_claim': False,
            'safety': workload['safety'], 'browser': 'Four-category actual browser/cards/images/link evidence inherited Prompt08; frontend and serving response source unchanged; no cart/Quick Add click or new session.'},
        'latency_and_resources': {'dependencies': read(OUT / 'dependency-measurements.json'),
            'findings': ['Two full catalog snapshots, five paginated GETs each at499 products; page2..5 concurrency2, no retries/cache. Final second snapshot is intentional fresh validation, not removed.',
                'Each page uses a new short-lived requests.Session. This loses cross-page/ongoing TCP pooling; only two page GETs in flight. Current100ms catalog snapshot does not prove this caused historical ReadTimeout.',
                'Candidate-ID final hydration evaluated: no existing batch-ID public catalog contract; per-ID GET would require potentially hundreds of requests to preserve skipped-candidate filling and anchor validation. No speculative new Business endpoint or change to hydration consistency.',
                'Business joins five lookup relations; public_products batches reviewed attributes, no observed N+1. Current limited SELECT plan uses product index/lookup indexes and Memoize; no evidence justifying new index/schema mutation.',
                'Reference graph is fixed two-hop traversal, top100; sampled plan NodeUniqueIndexSeek and447 intermediate expansion rows. Driver reused in PID1, session per read; no graph/index/relationship rebuild or query simplification.',
                'Dense uses existing singleton local model and Qdrant client, dimension384Cosine/version checks and eligible-ID filter. Public model.encode occurs per request; Qdrant get_collection validation per query. No model load/reload/download/reindex in Prompt09.',
                'Dense+graph remain serial because no measured need for extra resource fan-out. No retries or timeout increases. Source budgets unchanged; no new global request deadline.',
                'ASGI endpoints are sync threadpool functions; retrieval work runs in bounded source worker. No demonstrated event-loop blocking. Worker concurrency/actual PID1 SQL pool occupancy not exposed; child pool occupancy is not worker evidence.',
                'Docker snapshots before/after workloads show no sampled memory cap exhaustion; low snapshot CPU cannot exclude transient scheduling contention. No continuous monitoring or peak-CPU claim.'],
            'stage_coverage': {'observed': 'Client end-to-end and proxy/AI aggregate duration, PID1 dense/graph aggregate stage histograms, separate catalog/page/graph/Qdrant/SQL read probes.',
                'new_isolated_instrumentation': 'Existing protected metrics only: initial catalog, final verification, fusion; embedding and vector query sub-stages. No new public diagnostic endpoint.',
                'limits': 'Embedding versus Qdrant split, per-request final catalog timing, worker queue time and frontend render time were not fully measurable on unchanged serving. New metric labels are tested but not deployed; do not invent per-stage times or attribute unmeasured residual to a particular component.'}},
        'source_fix': {'status': 'ISOLATED_PASS_SEALED_V2_NOT_DEPLOYED', 'files': manifest['files'],
            'behavior': proposal['expected_behavior'], 'deadline_edge_case': 'Offline red test proves completion after original deadline could escape if Future already done. V2 records worker completion timestamp and rejects late result; red retained and final82PASS.',
            'instrumentation': 'Bounded existing metric labels, no query text/IDs/secrets as labels. Full-source fusion/current commerce validation retained.'},
        'before_after': {'final_comparison': comparison_summary, 'scope': comparisons['scope'],
            'same_full_source_ranking_and_fields': comparisons['same_full_source_ranking_and_fields'],
            'interpretation': 'Synthetic concurrent full-source2/8->8/8; successful dense4->8,graph6->8, peak1worker/source unchanged. Median rises about53->83ms because useful work now waits/runs. No serving latency/reliability/quality improvement claim.',
            'interim_comparisons': 'Two earlier32-call synthetic comparisons retained; final32 shown.96synthetic comparison calls total, never counted as unit tests or actual GETs.'},
        'quality_and_integrity': {'live_candidate_checks': 64, 'public_catalog': 499,
            'valid_visibility_stock_price_name_identity': True, 'anchor_exclusion_deduplication': True,
            'graph_paths_observed': sum(len(item['GraphEvidence']) for batch in workload['workloads'] for row in batch['records'] for item in row['body']['data']),
            'relevance': 'Category/material/gemstone shared-attribute observations inherited/current candidates; verified graph paths; reviewed Style only when available, never inferred. No human relevance benchmark or quality-improvement/trained-KGRec claim.',
            'dense_contribution_limit': 'PID1 successful dense stage observed; public response does not expose per-candidate RRF source ranks. Exact dense final-rank contribution cannot be quantified from current public payload; diagnostic ranks belong to a different path. Offline fusion equality verifies unchanged successful-source semantics.',
            'privacy': 'Public item-to-item personalized=false; customer_id echo does not enable personalization. Atelier authenticated personalization remains separate with unchanged default gates and inherited owner isolation.',
            'contracts': 'Current authoritative Business price/stock/name only, no vector/graph commerce metadata; final catalog fail-closed503 retained. Quick Add IDs/stock handlers and valid links/images inherited, no unauthorized writes.',
            'technologies_preserved': ['KGRec graph-based retrieval (not claimed trained)', 'RAG-Rec', 'Hybrid RRF recommender', 'Authenticated personalized product design retrieval']},
        'regressions': {'final_batch': {'executions': tests[-1]['executions'], 'unique_IDs': tests[-1]['unique_ids'], 'failures': 0,
            'all39Prompt08IDs_included': True, 'receipt': reference(OUT / 'isolated-tests-v2.json')},
            'Prompt09_successful_executions': successful, 'Prompt09_unique_successful_IDs': unique,
            'count_detail': '71interim+81instrumentation+82final=234successful executions;83unique IDs across those batches (one earlier test ID renamed).1deliberate red execution excluded. Final82 includes all39Prompt08 tests.',
            'inherited_successful_executions': 158, 'combined_successful_executions': 158 + successful,
            'unique_PG_HTTP_IDs_unchanged': 53, 'schemas_cleaned_inherited': 67, 'new_schemas': 0,
            'failure_contracts': 'Graph/dense timeout and legitimate fallback; final catalog503/no stale fields; fresh recovery; empty/missing/hidden/stale products; dedupe/ranking; invalid credentials/caller identity; concurrent admission, overflow, unchanged budgets, close/wait cancellation and late result rejection. Running sync worker cannot be forcibly cancelled.',
            'browser_limits': 'Frontend unchanged; loading/error/empty/success/card/link/stock behavior inherited existing applicable source/browser tests, not falsely counted as new browser execution.',
            'retained_failures': ['deadline-reproduction.json:1expected FAIL before correction; excluded from PASS.',
                'Two dependency probe attempts selected non-reference Cypher (ClientError); corrected extraction explicitly selects $source_id. Safe frames retained in retained-dependency-probe-failure.json; first tool failure also retained in conversation. No application defect inferred.',
                'Final first-pass comparison stored as concurrent.json due helper variable naming; evidence retained unchanged and final v2 has correct path. No archive/evidence overwritten.']},
        'historical_503': {'status': 'DEEPER_CATALOG_LATENCY_CAUSE_UNRESOLVED_NOT_CLAIMED_REPAIRED',
            'request_id': 'c04119c6e6495246a933127bfe8f997b',
            'inherited_causality': 'Graph3.010s timeout handled degraded; final Business3.468s ReadTimeout ->CatalogUnavailable ->503; e2e12.524s. No contemporaneous worker/pool/host samples.',
            'recurrence_plan': 'Capture existing requestID/time and safe source failure type/reason; correlate proxy duration with protected AI catalog/embedding/vector/graph/verification metrics, bounded catalog/page probes, aggregate PG wait/pool signals and Docker snapshots. No old URL request or historical re-investigation.',
            'local_residual_acceptance_proposal': 'After v2 serving verification and preserved data/source semantics, operator may accept historical unknown deepercause for bounded local ScopeA with recurrence plan. Do not require impossible historical telemetry forever; no operator acceptance fabricated or issue deletion.'},
        'Scope_A': {'status': matrix['status'], 'scoped_PASS_items': 18, 'PARTIAL_item': 2,
            'remaining_actionable_gap': remaining, 'matrix': 'docs/ATELIER_SCOPE_A_ACCEPTANCE_MATRIX.json',
            'limits_preserved': ['Staff legacy orders demo rows labelled; actual Staff API authorization inheritedPASS, demo UI not production-ready.',
                'Chatbot deterministic shippingPASS only; full freeform/provider dialogue not accepted.',
                'Owned payment-sessionGET avoided because expiry may mutate state.',
                'Delta3 direct three-module memory attestation unavailable; strongest source/startup/HTTP evidence retained.',
                'Real custom commerce/payment settlement not executed; automatic manufacturing pricing lacks verified inputs.']},
        'protected_baseline': {'evidence': reference(OUT / 'final-readonly-v2.json'),
            'all36_table_seals_unchanged': True, 'business_tables': 35, 'sessions': 55,
            'images': 5, 'historical_usage': 10, 'neuron_holds': 300, 'campaigns_CLOSED': 2,
            'effective_policies_absent': True, 'ring_revision': 1, 'official_quote': None,
            'other_three_ready_unsubmitted': final_state['assets']['other_three_ready_unsubmitted'],
            'Delta3_effectiveDelta6_parity': 'PASS', 'all7container_states_config_start_times_unchanged': True},
        'deployment': reference(ROOT / 'docs/ATELIER_PROMPT09_DEPLOYMENT_PROPOSAL.json'),
        'Scope_B_operator_actions': scope_b,
        'operations': {'provider_inference_metadata_payment_webhook_calls': 0, 'campaign_activations_rearms': 0,
            'holds_released': 0, 'serving_source_config_schema_mutations': 0, 'runtime_restarts_deployments': 0,
            'serving_session_cart_wishlist_order_quote_payment_fulfillment_writes': 0,
            'model_provider_account_changes_downloads_reindex': 0, 'Git_commands': 0,
            'build_pull_prune_DB_restore_migrations': 0, 'existing_artifacts_moved_renamed_deleted': 0,
            'ScopeB_production_AI_custom_commerce_hosting_activated': False, 'secrets_printed': False},
        'file_governance': {'application_source': {'new': 0, 'modified': 4},
            'tests': {'new_modules': 0, 'modified_modules': 3},
            'reusable_scripts': {'new': 1, 'path': 'scripts/investigate_atelier_prompt09.py'},
            'canonical_documents': {'new': 2, 'modified': 3, 'no_separate_checkpoint': True},
            'temporary_evidence_files_including_prior_doc_retention': len([path for path in OUT.rglob('*') if path.is_file() and not any(part.startswith('sealed-') for part in path.parts)]),
            'deployment_rollback_artifacts': {'new': 6, 'current_v2': 3, 'superseded_v1_retained': 3,
                'reason': 'Two source+rollback+manifest seals; v1 retained immutably after demonstrated deadline edge defect, v2 only proposed.'},
            'reason': 'One helper, existing test modules, consolidated result and only necessary deployment proposal. Evidence separates serving, offline comparison, tests, baseline and retained failures; docs-before preserves hashed canonical lineage.',
            'future_phase': {'name': 'Project Structure Cleanup & Release Preparation',
                'when': 'After functional completion/operator UAT and before final hosting package.',
                'candidates_only': ['Historical evidence/retry/rollback archives outside runtime package', 'Local investigation/browser helpers and environment-specific outputs', 'Test fixtures/caches/dev dependencies according to release target'],
                'actions_now': 'No bulk inventory/move/rename/delete/prune/cleanup.'}},
        'evidence': [reference(path) for path in sorted(OUT.rglob('*.json'))],
        'next_actions': [remaining, 'Then prepare fresh operator evidence/explicit campaign authorization per inherited safety plan; ScopeB remains unactivated.',
                         'Keep production ATELIER-004 blocked until authoritative safeguards; real-commerce prerequisites remain separate.']}
    for name, heading, body in (
        ('ATELIER_KNOWN_ISSUES.md', 'Prompt09 — recommendation reliability / Scope A',
         'Prompt08 đủ9degraded được correlate:8dense in_flight +1graph in_flight, không phải9timeout. Prompt09 serving16GET200:8tuần tự full-source,4/8concurrency2full-source;4dense in_flight. Final catalog vẫn fail-closed. Bản sửa bounded admission+deadline+metrics:82final testsPASS, chưa deploy. ScopeA18scopedPASS/item2PARTIAL chờ exactv2 deployment và serving recheck. Historical503 deeper catalog latency cause vẫn OPEN; không claim đã sửa. Staff demo/full dialogue/real settlement/automatic pricing/direct Delta3 memory limitations giữ nguyên.'),
        ('ATELIER_OPERATOR_DECISIONS.md', 'Prompt09 — prepared decisions, no new approval recorded',
         'Chờ approval riêng cho AI4-file sealedv2;1AI deployment stop/start và tối đa1rollback, không Business/config/schema/campaign mutation. Manifest `9c4d5632f819cdf6dca85e6db3adede48b69a105c579cff96f9c1a49bc95af61`. Local historical-risk acceptance chỉ đề xuất sau serving validation, chưa ghi nhận quyết định thay operator. ScopeB optionC kế thừa: mới4Groq/5FLUX/0metadataGET, owner13, concurrency1/30s cooldown/TTL180/expiry≤60min và humanpause; cần account/headroom/cumulative allocation+explicit risk approval.6000tokens/60neurons là localreserve;300holds cũ giữ nguyên,2campaignsCLOSED. Production004BLOCKED.')):
        path = ROOT / 'docs' / name
        assert reference(path)['sha256'] == reference(OUT / 'docs-before' / name)['sha256']
        previous = path.read_text(encoding='utf-8-sig')
        section = ('<!-- PROMPT09_CURRENT_START -->\n## ' + heading + ' — ' + now + '\n\n' + body + '\n\n'
                   '[Consolidated result](ATELIER_PROMPT09_RESULT.json) · [Exact deployment proposal](ATELIER_PROMPT09_DEPLOYMENT_PROPOSAL.json). '
                   'Earlier dated checkpoints below remain historical. Future phase: Project Structure Cleanup & Release Preparation; no cleanup now.\n<!-- PROMPT09_CURRENT_END -->\n\n')
        path.write_text(section + previous, encoding='utf-8')
    write('ATELIER_PROMPT09_RESULT.json', result)
    print(json.dumps({'status': status, 'final_tests': 82, 'Prompt09_successful_executions': successful,
                      'Scope_A': matrix['status'], 'proposal_manifest': proposal['manifest']}))


if __name__ == '__main__':
    {'baseline': baseline, 'workload': workload, 'isolated': isolated, 'dependencies': dependencies,
     'comparison': comparison, 'comparison-final': lambda: comparison('isolated-before-after-final'),
     'isolated-final': lambda: isolated('isolated-tests-final'),
     'isolated-v2': lambda: isolated('isolated-tests-v2'),
     'comparison-v2': lambda: comparison('isolated-before-after-v2'),
     'deadline-red': lambda: isolated('deadline-reproduction', 'test_retrieval_limits.RetrievalLimitTests.test_admission_rejects_completed_work_that_finished_after_original_deadline'),
     'seal': seal, 'final': final, 'documents': documents}[sys.argv[1]]()
