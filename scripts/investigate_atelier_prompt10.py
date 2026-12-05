"""Prompt10 read-only runtime evidence and isolated preparation; no deploy entrypoint."""
import hashlib
import io
import json
import subprocess
import sys
import tarfile
import time
import threading
import statistics
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import investigate_atelier_prompt09 as prior

d = prior.d
ROOT = prior.ROOT
OUT = ROOT / '.local-tmp/atelier-prompt10'
CANONICAL = ('ATELIER_PROMPT09_RESULT.json', 'ATELIER_SCOPE_A_ACCEPTANCE_MATRIX.json',
             'ATELIER_KNOWN_ISSUES.md', 'ATELIER_OPERATOR_DECISIONS.md')


def sha(body):
    return hashlib.sha256(body).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def save(name, value):
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / name).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)


def actual(role, path):
    raw = d.audit.docker('cp', d.audit.IDENTITIES[role] + ':' + path, '-')
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        members = archive.getmembers()
        assert len(members) == 1 and members[0].isfile()
        member = members[0]
        body = archive.extractfile(member).read()
    return body, {k: getattr(member, k) for k in ('uid', 'gid', 'mode', 'mtime')}


def safe_probe(role, code, label):
    wrapper = 'import json,traceback\ntry:\n exec(compile(' + repr(code) + ",'<prompt10-probe>','exec'))\nexcept Exception as error:\n print(json.dumps({'probe_error_type':type(error).__name__,'frames':[{'file':f.filename,'line':f.lineno,'function':f.name} for f in traceback.extract_tb(error.__traceback__)]}))\n"
    result = d.audit.probe(d.audit.IDENTITIES[role], wrapper)
    if 'probe_error_type' in result:
        save(label + '-failure.json', result)
        print(json.dumps(result))
        raise RuntimeError('Safe read-only probe failed: ' + label)
    return result


def baseline():
    OUT.mkdir(parents=True, exist_ok=True)
    retained = OUT / 'docs-before'
    retained.mkdir(exist_ok=True)
    for name in CANONICAL:
        body = (ROOT / 'docs' / name).read_bytes()
        if (retained / name).exists():
            assert (retained / name).read_bytes() == body
        else:
            with (retained / name).open('xb') as stream:
                stream.write(body)
    checkpoint = read(ROOT / 'docs/ATELIER_PROMPT09_RESULT.json')
    assert checkpoint['at'] == '2026-12-04T11:19:25.962605+07:00'
    inherited = read(ROOT / checkpoint['protected_baseline']['evidence']['path'])
    assert sha((ROOT / checkpoint['protected_baseline']['evidence']['path']).read_bytes()) == checkpoint['protected_baseline']['evidence']['sha256']
    states = d.states()
    if not (OUT / 'runtime-state.json').exists():
        save('runtime-state.json', {'at': d.stamp(), 'states': states,
             'changed_roles': [k for k in states if states[k] != checkpoint['current_checkpoint']['runtime'][k]]})
    assert states == checkpoint['current_checkpoint']['runtime'], 'Relevant unexplained runtime drift: stop'
    data = d.audit.probe(d.B, d.old.DATA)
    if not (OUT / 'data-baseline.json').exists():
        save('data-baseline.json', data)
    changed = [k for k in data['seals'] if data['seals'][k] != inherited['data']['seals'].get(k)]
    assert not changed, 'Protected data drift: stop, tables=' + ','.join(changed)
    assets = d.audit.probe(d.B, d.ASSETS)
    if not (OUT / 'assets-baseline.json').exists():
        save('assets-baseline.json', assets)
    assert assets == inherited['assets'], 'Protected asset drift: stop'
    manifest_path = ROOT / '.local-tmp/atelier-prompt09/sealed-recommendation-delta-v2/manifest.json'
    assert sha(manifest_path.read_bytes()) == '9c4d5632f819cdf6dca85e6db3adede48b69a105c579cff96f9c1a49bc95af61'
    source = []
    for row in read(manifest_path)['files']:
        body, metadata = actual('AI', row['destination'])
        assert sha(body) == row['sha256'] == sha((ROOT / row['path']).read_bytes())
        assert metadata == row['metadata']
        source.append({**row, 'verified_installed': True})
    paths = {'AI': ['AI/api.py', 'AI/jewelry_agents/business_catalog.py', 'AI/jewelry_agents/public_recommendation.py',
                    'shared/retrieval_limits.py', 'shared/observability.py'],
             'Business': ['backend/app/routers/catalog.py', 'backend/app/core/database.py',
                          'backend/app/main.py', 'backend/app/services/product_attributes.py',
                          'shared/observability.py']}
    effective = []
    for role, names in paths.items():
        for name in names:
            body, metadata = actual(role, '/srv/' + name)
            expected = sha((ROOT / name).read_bytes())
            if role == 'Business' and name == 'shared/observability.py':
                # Prompt09 v2 is AI-only; Business retains its accepted image bytes.
                expected = '784ffcd84339522fa1b029a914c5b1ce6966c24bdff2e3390856c10c21870350'
                historical = (ROOT / '.local-tmp/docker-candidate-build-preparation/manifests/business-effective-source.json').read_text()
                assert expected in historical and name in historical
            assert sha(body) == expected, role + ':' + name + ' differs from effective baseline'
            effective.append({'role': role, 'path': name, 'sha256': sha(body), 'metadata': metadata})
    networks = d.old.inspect(d.audit.IDENTITIES['AI'])['NetworkSettings']['Networks']
    addresses = {k.rsplit('_', 1)[-1]: v['IPAddress'] for k, v in networks.items()}
    assert addresses == {'ai-data': '172.21.0.3', 'edge': '172.20.0.2', 'monitoring': '172.19.0.2'}
    result = {'at': d.stamp(), 'status': 'PASS_READONLY_BASELINE', 'states': states,
              'data': data, 'assets': assets, 'source_v2': source, 'effective': effective,
              'AI_static_IPs': addresses, 'containment': d.contained(),
              'delta3': d.source_parity(d.sealed(), 'sha256'), 'delta6': d.delta6('sha256'),
              'public_readiness': d.public(),
              'canonical_inputs': [{'path': 'docs/' + n, 'sha256': sha((retained / n).read_bytes())} for n in CANONICAL]}
    save('baseline.json', result)
    print(json.dumps({'status': result['status'], 'tables': len(data['seals']),
                      'sessions': data['seals']['user_sessions']['rows'], 'AI_static_IPs': addresses}))


METRICS = r'''
import os,json,httpx
from prometheus_client.parser import text_string_to_metric_families
port=8001 if os.getenv('POSTGRES_DB') else 8000
with httpx.Client(trust_env=False,timeout=5) as c:
 r=c.get('http://127.0.0.1:'+str(port)+'/internal/metrics',headers={'Authorization':'Bearer '+os.environ['LUMIERE_METRICS_TOKEN']})
 assert r.status_code==200
 samples=[{'name':s.name,'labels':s.labels,'value':s.value} for f in text_string_to_metric_families(r.text) for s in f.samples if s.name in ('lumiere_http_requests_total','lumiere_http_duration_seconds_count','lumiere_http_duration_seconds_sum','lumiere_ai_stage_seconds_count','lumiere_ai_stage_seconds_sum')]
print(json.dumps({'samples':samples}))
'''

TELEMETRY = r'''
import time,json
from pathlib import Path
rows=[]
for _ in range(40):
 row={'wall_time':time.time(),'monotonic':time.monotonic()}
 for name,path in {'cpu':'/sys/fs/cgroup/cpu.stat','memory':'/sys/fs/cgroup/memory.current','memory_events':'/sys/fs/cgroup/memory.events','io':'/sys/fs/cgroup/io.stat','cpu_pressure':'/proc/pressure/cpu','io_pressure':'/proc/pressure/io','pid1_sched':'/proc/1/schedstat','host_load':'/proc/loadavg'}.items():
  p=Path(path)
  row[name]=p.read_text()[:2500] if p.exists() else None
 rows.append(row)
 time.sleep(.5)
print(json.dumps({'samples':rows,'scope':'cgroup and proc read-only snapshots, no PID1 Python memory or pool attestation'}))
'''

PG_TELEMETRY = r'''
import json,time
from sqlalchemy import text
from app.core.database import engine
rows=[]
with engine.connect() as c:
 for _ in range(40):
  c.execute(text('SET TRANSACTION READ ONLY'))
  rows.append({'at':c.scalar(text('SELECT clock_timestamp()')).isoformat(),
   'activity':[dict(r._mapping) for r in c.execute(text("SELECT state,wait_event_type,wait_event,count(*) AS connections FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() GROUP BY state,wait_event_type,wait_event"))],
   'ungranted_locks':c.scalar(text('SELECT count(*) FROM pg_locks WHERE NOT granted'))})
  c.rollback()
  time.sleep(.5)
print(json.dumps({'samples':rows,'PID1_pool_occupancy':None,'scope':'separate read-only connection; aggregate database activity, not PID1 pool state'}))
'''


def metrics():
    return {role: d.audit.probe(d.audit.IDENTITIES[role], METRICS.replace(
        "port=8001 if os.getenv('POSTGRES_DB') else 8000", 'port=' + ('8001' if role == 'Business' else '8000')))
        for role in ('AI', 'Business')}


def safe_logs(since):
    result = {}
    allowed = ('request_id', 'event', 'source', 'error_type', 'reason', 'duration_seconds',
               'service', 'method', 'route', 'status')
    for role in ('AI', 'Business'):
        proc = subprocess.run(['docker', 'logs', '--timestamps', '--since', since,
                               '--tail', '10000', d.audit.IDENTITIES[role]], capture_output=True, timeout=25, check=True)
        events = []
        for line in (proc.stdout + proc.stderr).decode(errors='replace').splitlines():
            start = line.find('{')
            if start < 0:
                continue
            try:
                value = json.loads(line[start:])
            except ValueError:
                continue
            if value.get('event') == 'retrieval_source_failure' or ('request_id' in value and 'duration_seconds' in value):
                events.append({'at': line.split()[0], **{k: value[k] for k in allowed if k in value}})
        result[role] = {'events': events, 'both_streams': True, 'raw_retained': False}
    return result


def workload():
    base = read(OUT / 'baseline.json')
    assert d.states() == base['states']
    assert d.contained() == base['containment']
    assert d.audit.probe(d.B, d.old.DATA)['seals'] == base['data']['seals']
    # Reuse the accepted public catalog only as a correctness oracle after exact
    # protected product-table seals match; serving still performs fresh validation.
    old_workload = read(ROOT / '.local-tmp/atelier-prompt09/deployment-v2/serving-workload.json')
    live = {r['id']: r for r in old_workload['catalog']}
    assert len(live) == 499 and 1 not in live
    anchors = [2, 33, 11, 12, 3, 7, 4, 6]
    save('workload-declaration.json', {'at': d.stamp(), 'planned': 16, 'anchors_in_each_phase': anchors,
        'number': 4, 'phases': [{'label': 'sequential', 'concurrency': 1}, {'label': 'concurrency2', 'concurrency': 2}],
        'abort': 'Stop issuing on non200, transport error, correctness failure or unexplained safety drift; allow in-flight to settle; no retry.',
        'fields': ['status','request_id','anchor','degradation','output','seconds','source_failure_events','phase_metric_deltas','cgroup/proc','PG waits/locks'],
        'telemetry_limit': 'Existing metrics are aggregate; no deployed phase/page/checkout/serialization correlation. No simultaneous direct catalog probes.'})
    start = d.stamp()
    before = metrics()
    resources_before = prior.resources()
    stop = threading.Event()
    lock = threading.Lock()
    records, cancelled = [], []
    def probe(label, anchor):
        row = {'phase': label, 'anchor': anchor, 'started_at': d.stamp()}
        try:
            result = prior.get('/ai/recommendations/v2?customer_id=GUEST&product_id=' + str(anchor) + '&number=4')
            row.update(result)
            if result['status'] != 200:
                stop.set()
                assert 'data' not in result['body']
            else:
                body = result['body']
                ids = [r['ProductID'] for r in body['data']]
                assert len(ids) == len(set(ids)) == 4 and 1 not in ids and anchor not in ids
                assert body['personalized'] is False
                for item in body['data']:
                    expected = live[item['ProductID']]
                    assert expected['is_visible'] and item['Stock'] == expected['stock'] > 0
                    assert Decimal(item['SalePrice']) == Decimal(expected['price_vnd'])
                    assert item['ProductName'] == expected['name'] and item['verified_source'] == 'business_api'
                row['correctness'] = 'PASS'
                row['source_contributions'] = {'structured_dense_graph_rank_details': 'not exposed by public payload',
                                              'graph_paths': sum(len(r['GraphEvidence']) for r in body['data'])}
        except Exception as error:
            stop.set()
            row['runner_error_type'] = type(error).__name__
        finally:
            row['finished_at'] = d.stamp()
            with lock:
                records.append(row)
                with (OUT / 'serving-observations.jsonl').open('a', encoding='utf-8') as stream:
                    stream.write(json.dumps(row, ensure_ascii=False) + '\n')
        return row
    with ThreadPoolExecutor(max_workers=3) as monitor:
        telemetry = {role: monitor.submit(d.audit.probe, d.audit.IDENTITIES[role], TELEMETRY)
                     for role in ('AI', 'Business')}
        telemetry['PostgreSQL_via_readonly_child'] = monitor.submit(d.audit.probe, d.B, PG_TELEMETRY)
        phases = []
        for label, concurrency in (('sequential', 1), ('concurrency2', 2)):
            phase_before = metrics()
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                # Only one bounded batch submitted at a time; no eager map queue.
                for offset in range(0, len(anchors), concurrency):
                    batch = anchors[offset:offset + concurrency]
                    if stop.is_set():
                        cancelled.extend({'phase': label, 'anchor': a, 'attempted': False} for a in anchors[offset:])
                        break
                    futures = [pool.submit(probe, label, a) for a in batch]
                    for future in futures:
                        future.result()
            phase_rows = [r for r in records if r['phase'] == label]
            phases.append({'label': label, 'records': phase_rows, 'metrics_before': phase_before, 'metrics_after': metrics()})
        signals = {}
        for name, future in telemetry.items():
            try:
                signals[name] = future.result()
            except Exception as error:
                signals[name] = {'telemetry_error_type': type(error).__name__}
    result = {'at': d.stamp(), 'started_at': start, 'attempted': len(records), 'completed': sum('status' in r for r in records),
              'cancelled': cancelled, 'phases': phases, 'signals': signals,
              'metrics_before': before, 'metrics_after': metrics(), 'resources_before': resources_before,
              'resources_after': prior.resources(), 'logs': safe_logs(start)}
    save('serving-workload.json', result)
    print(json.dumps({'attempted': len(records), 'completed': result['completed'], 'cancelled': len(cancelled),
        'phases': [{'label': p['label'], 'statuses': [r.get('status') for r in p['records']],
                    'seconds': [round(r.get('seconds', 0), 3) for r in p['records']]} for p in phases]}))


def prepare():
    """Snapshot exact rollback bytes, then make only catalog telemetry edits."""
    base = read(OUT / 'baseline.json')
    assert d.states() == base['states']
    paths = {'AI': ['AI/jewelry_agents/business_catalog.py', 'AI/jewelry_agents/public_recommendation.py'],
             'Business': ['backend/app/main.py', 'backend/app/routers/catalog.py']}
    evidence = []
    for role, names in paths.items():
        for name in names:
            body, metadata = actual(role, '/srv/' + name)
            assert sha(body) == next(r['sha256'] for r in base['effective'] if r['role'] == role and r['path'] == name)
            path = OUT / 'effective' / role / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if path.exists():
                assert path.read_bytes() == body
            else:
                with path.open('xb') as stream:
                    stream.write(body)
            text = body.decode('utf-8-sig').replace('\r\n', '\n')
            if name.endswith('public_recommendation.py'):
                text = text.replace('from shared.observability import measure, log_source_failure',
                                    'from shared.observability import measure, log_source_failure\nfrom shared.catalog_trace import catalog_phase')
                text = text.replace("with measure('catalog'):", "with measure('catalog'), catalog_phase('initial'):")
                text = text.replace("with measure('verification'):", "with measure('verification'), catalog_phase('final'):")
            elif name.endswith('business_catalog.py'):
                text = text.replace('from shared.retrieval_limits import SharedReadGate',
                    'from shared.retrieval_limits import SharedReadGate\nfrom shared import catalog_trace as trace')
                text = text.replace('            value=_catalog_gate.call(_fetch_catalog)',
                    '            value=_catalog_gate.call(_fetch_catalog)\n            trace.emit("catalog_call", **trace.caller(), outcome="ok", seconds=round(time.perf_counter()-started,6))')
                text = text.replace("            raise CatalogUnavailable('Current catalog source unavailable within deadline') from None",
                    '            state=_catalog_gate.availability()\n            trace.emit("catalog_call", **trace.caller(), outcome="error", error_type=trace.error_type(cause or error), seconds=round(time.perf_counter()-started,6), cooldown_seconds=state["cooldown_seconds"], busy=state["busy"])\n'
                    "            raise CatalogUnavailable('Current catalog source unavailable within deadline') from None")
                start = text.index('    def page(number):')
                end = text.index('    try:\n        first,total=page(1)', start)
                old_page = text[start:end]
                # Keep the exact page validation and transport settings.
                inner = old_page[old_page.index('        with requests.Session()'):]
                inner = inner.replace('timeout=3,headers=headers)', 'timeout=3,headers=child_headers)')
                inner = inner.replace('            response=client.get', '            get_started=time.perf_counter()\n            response=client.get')
                inner = inner.replace('            response.raise_for_status()', '            get_seconds=time.perf_counter()-get_started\n            http_status=response.status_code\n            response.raise_for_status()')
                inner = inner.replace('            payload=response.json()', '            decode_started=time.perf_counter()\n            payload=response.json()\n            decode_seconds=time.perf_counter()-decode_started')
                inner = inner.replace('            return items,total', '            outcome="ok"\n            return items,total')
                nested = '\n'.join('    '+line if line else '' for line in inner.rstrip().split('\n'))
                new_page = '''    snapshot=trace.snapshot()
    snapshot_started=time.perf_counter()
    queued={1:snapshot_started}
    def page(number):
        page_started=time.perf_counter()
        child_headers,child_id=trace.page_headers(snapshot,number,headers)
        outcome,error_name,http_status='error',None,None
        get_seconds=decode_seconds=None
        try:
''' + nested + '''
        except BaseException as error:
            error_name=trace.error_type(error)
            raise
        finally:
            trace.emit('catalog_page', **snapshot, child_id=child_id, page=number,
                outcome=outcome, error_type=error_name, http_status=http_status,
                seconds=round(time.perf_counter()-page_started,6),
                queue_seconds=round(page_started-queued[number],6),
                get_seconds=get_seconds, decode_seconds=decode_seconds)
'''
                text = text[:start] + new_page + text[end:]
                text = text.replace("        with ThreadPoolExecutor(max_workers=2,thread_name_prefix='lumiere-catalog-page') as pool:",
                    "        queued.update({n:time.perf_counter() for n in range(2,(total+99)//100+1)})\n        with ThreadPoolExecutor(max_workers=2,thread_name_prefix='lumiere-catalog-page') as pool:")
                text = text.replace('        return products', '        trace.emit("catalog_snapshot", **snapshot, outcome="ok", total=total, pages=(total+99)//100, seconds=round(time.perf_counter()-snapshot_started,6))\n        return products')
                text = text.replace('        raise CatalogUnavailable("Cannot verify current product price and stock") from None',
                    '        trace.emit("catalog_snapshot", **snapshot, outcome="error", error_type=trace.error_type(exc), seconds=round(time.perf_counter()-snapshot_started,6))\n        raise CatalogUnavailable("Cannot verify current product price and stock") from None')
            elif name.endswith('main.py'):
                text = text.replace("install_observability(app, 'business-api')", "install_observability(app, 'business-api')\nfrom shared.catalog_trace import CatalogTraceMiddleware\napp.add_middleware(CatalogTraceMiddleware)")
            elif name.endswith('catalog.py'):
                text = text.replace('from app.core.database import get_db', 'from app.core.database import get_db\nfrom shared.catalog_trace import endpoint_enter, acquire_connection, stage')
                begin = text.index('    total = db.scalar', text.index('def list_products('))
                end = text.index('\n\n\n@router.get("/products/{id}"', begin)
                text = text[:begin] + '''    endpoint_enter()
    acquire_connection(db)
    with stage('count_query'):
        total = db.scalar(select(func.count()).select_from(Product).where(*filters))
    with stage('page_query'):
        items = db.scalars(
            public_product_query().where(*filters).order_by(Product.id)
            .offset((page - 1) * page_size).limit(page_size)
        ).all()
    with stage('public_dto'):
        result = public_products(db, items)
    return {"items": result, "page": page, "page_size": page_size, "total": total}''' + text[end:]
            compile(text, name, 'exec')
            proposed = OUT / 'candidate' / name
            proposed.parent.mkdir(parents=True, exist_ok=True)
            with proposed.open('x', encoding='utf-8', newline='\n') as stream:
                stream.write(text)
            evidence.append({'role': role, 'path': name, 'destination': '/srv/' + name,
                             'pre_sha256': sha(body), 'sha256': sha(proposed.read_bytes()), 'metadata': metadata,
                             'new': False})
    for role in ('AI', 'Business'):
        name = 'shared/catalog_trace.py'
        evidence.append({'role': role, 'path': name, 'destination': '/srv/' + name,
                         'pre_sha256': None, 'sha256': sha((OUT/'candidate'/name).read_bytes()),
                         'metadata': {'uid': 0, 'gid': 0, 'mode': 0o644, 'mtime': 0}, 'new': True})
    save('candidate-source.json', {'at': d.stamp(), 'kind': 'INSTRUMENTATION_ONLY_NOT_A_REPAIR', 'files': evidence})
    print(json.dumps({'candidate_destinations': len(evidence), 'runtime_changes': 0}))


def isolated(role, label):
    if role == 'AI':
        names = ['test_prompt08_recommendation_failures', 'test_public_recommendation', 'test_business_catalog',
                 'test_product_visibility', 'test_recommendation_contract', 'test_retrieval_limits', 'test_topk_ranking',
                 'test_search_service', 'test_internal_diagnostics', 'test_dense_anchor_expansion', 'test_request_embedding']
        sources = {n: (ROOT / 'AI/tests' / (n + '.py')).read_text(encoding='utf-8-sig') for n in names}
        sources['test_observability'] = (ROOT / 'backend/tests/test_observability.py').read_text(encoding='utf-8-sig')
        sources['test_prompt10_ai'] = (ROOT / 'AI/tests/test_catalog_trace.py').read_text(encoding='utf-8-sig')
        mapping = {'jewelry_agents.business_catalog': 'AI/jewelry_agents/business_catalog.py',
                   'jewelry_agents.public_recommendation': 'AI/jewelry_agents/public_recommendation.py',
                   'shared.observability': 'shared/observability.py'}
    else:
        sources = {'test_prompt10_business': (ROOT / 'backend/tests/test_catalog_trace.py').read_text(encoding='utf-8-sig'),
                   'test_observability': (ROOT / 'backend/tests/test_observability.py').read_text(encoding='utf-8-sig')}
        mapping = {'app.main': 'backend/app/main.py', 'app.routers.catalog': 'backend/app/routers/catalog.py',
                   'shared.observability': 'shared/observability.py'}
    tests = list(sources)
    sources.update({m: (OUT / 'candidate' / role / p if p == 'shared/observability.py' else OUT / 'candidate' / p).read_text(encoding='utf-8-sig') for m, p in mapping.items()})
    code = 'sources=' + repr(sources) + '\nmapping=' + repr(mapping) + '\ntests=' + repr(tests) + r'''
import os,sys,io,json,socket,unittest,importlib.abc,importlib.util,contextlib
from unittest.mock import patch
os.environ.update(LUMIERE_LOAD_DOTENV='false',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',LUMIERE_RETRIEVAL_LIMITS_ENABLED='false',LUMIERE_METRICS_ENABLED='true')
class Loader(importlib.abc.MetaPathFinder,importlib.abc.Loader):
 def find_spec(self,fullname,path=None,target=None):
  return importlib.util.spec_from_loader(fullname,self) if fullname in sources else None
 def create_module(self,spec):return None
 def exec_module(self,module):
  module.__file__='/srv/'+mapping.get(module.__name__,'AI/tests/'+module.__name__+'.py')
  exec(compile(sources[module.__name__],module.__file__,'exec'),module.__dict__)
sys.meta_path.insert(0,Loader())
def ids(suite):
 if isinstance(suite,unittest.TestSuite):return sum([ids(t) for t in suite],[])
 return [suite.id()]
stream=io.StringIO()
with patch.object(socket.socket,'connect',side_effect=AssertionError('Network denied')),contextlib.redirect_stdout(stream),contextlib.redirect_stderr(stream):
 suite=unittest.defaultTestLoader.loadTestsFromNames(tests);cases=ids(suite)
 result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
print(json.dumps({'status':'PASS' if result.wasSuccessful() else 'FAIL','executions':result.testsRun,'unique_ids':len(set(cases)),
 'cases':cases,'failures':len(result.failures),'errors':len(result.errors),'skipped':len(result.skipped),'log':stream.getvalue(),
 'failed_cases':[t.id() for t,_ in result.failures+result.errors],
 'network_denied':True,'container_file_writes':0,'new_schemas':0,'scope':'Separate child in-memory candidate modules; mocks/ASGI, not PID1 serving acceptance'}))
'''
    result = d.audit.probe(d.audit.IDENTITIES[role], code)
    result['at'] = d.stamp()
    result['role'] = role
    result['candidate_hashes'] = {p: sha((OUT / 'candidate' / role / p if p == 'shared/observability.py' else OUT / 'candidate' / p).read_bytes()) for p in mapping.values()}
    result['test_hashes'] = {n: sha(sources[n].encode()) for n in tests}
    save(label + '.json', result)
    print(json.dumps({k: v for k, v in result.items() if k not in ('cases', 'log', 'candidate_hashes', 'test_hashes')}))
    if result['status'] != 'PASS':
        print(result['log'][-13000:])
        raise SystemExit(1)


def finalize_candidate():
    """Use additive existing observability, so rollback restores only existing files."""
    previous = read(OUT / 'candidate-source.json')
    files = [r for r in previous['files'] if not r['new']]
    for row in files:
        path = OUT / 'candidate' / row['path']
        value = path.read_text(encoding='utf-8')
        value = value.replace('from shared import catalog_trace as trace', 'from shared import observability as trace')
        value = value.replace('from shared.catalog_trace import ', 'from shared.observability import ')
        # Preserve duration of failed GET as well as successful transport calls.
        value = value.replace("                response=client.get(base+'/products',params={'page':number,'page_size':100},timeout=3,headers=child_headers)\n                get_seconds=time.perf_counter()-get_started",
            "                try:\n                    response=client.get(base+'/products',params={'page':number,'page_size':100},timeout=3,headers=child_headers)\n                finally:\n                    get_seconds=time.perf_counter()-get_started")
        path.write_text(value, encoding='utf-8', newline='\n')
        row['sha256'] = sha(path.read_bytes())
    extension = (OUT / 'candidate/shared/catalog_trace.py').read_text(encoding='utf-8')
    for role in ('AI', 'Business'):
        body, metadata = actual(role, '/srv/shared/observability.py')
        expected = next(r for r in read(OUT / 'baseline.json')['effective'] if r['role'] == role and r['path'] == 'shared/observability.py')
        assert sha(body) == expected['sha256'] and metadata == expected['metadata']
        retained = OUT / 'effective' / role / 'shared/observability.py'
        retained.parent.mkdir(parents=True, exist_ok=True)
        with retained.open('xb') as stream: stream.write(body)
        proposed = OUT / 'candidate' / role / 'shared/observability.py'
        proposed.parent.mkdir(parents=True, exist_ok=True)
        proposed.write_text(body.decode('utf-8-sig').replace('\r\n', '\n') + '\n\n' + extension, encoding='utf-8', newline='\n')
        compile(proposed.read_text(encoding='utf-8'), str(proposed), 'exec')
        files.append({'role': role, 'path': 'shared/observability.py', 'destination': '/srv/shared/observability.py',
                      'pre_sha256': sha(body), 'sha256': sha(proposed.read_bytes()), 'metadata': metadata, 'new': False})
    save('candidate-final-source.json', {'at': d.stamp(), 'kind': 'INSTRUMENTATION_ONLY_NOT_A_REPAIR',
        'files': files, 'limits': {'events_per_process': 4096, 'max_message_bytes': 2048},
        'initial_draft': 'Separate helper module tested98PASS; refined to append to each role existing observability, no new runtime files or absence restoration needed. Initial draft receipts retained, not final-source acceptance.'})
    print(json.dumps({'destinations': len(files), 'new_runtime_files': 0}))


def final_readonly():
    baseline = read(OUT / 'baseline.json')
    states = d.states()
    assert states == baseline['states']
    data = d.audit.probe(d.B, d.old.DATA)
    assert data['seals'] == baseline['data']['seals']
    assets = d.audit.probe(d.B, d.ASSETS)
    assert assets == baseline['assets']
    sources = []
    for row in baseline['effective']:
        body, metadata = actual(row['role'], '/srv/' + row['path'])
        assert sha(body) == row['sha256'] and metadata == row['metadata']
        sources.append(row)
    for row in baseline['source_v2']:
        body, metadata = actual('AI', row['destination'])
        assert sha(body) == row['sha256'] and metadata == row['metadata']
    loaded = {r: d.audit.diagnostic(r) for r in ('Business', 'AI')}
    assert all(v['pid'] == 1 and all(s['loaded_parity'] for s in v['loaded_sources']) for v in loaded.values())
    for value in loaded.values():
        assert all(value['flags'][k] == 'false' for k in ('PERSISTENT_GENERATION', 'IMAGE_GENERATION', 'PERSISTENT_DISPATCH'))
    assert loaded['Business']['flags']['CUSTOM_ORDER'] == 'false'
    assert loaded['Business']['recovery_state']['status'] == 'ok'
    indexes = safe_probe('AI', r'''
import json
from neo4j import Query,READ_ACCESS
from jewelry_agents import retrieval as r
from shared.verified_attributes import CATALOG_OWNER
from qdrant_client import QdrantClient
c=QdrantClient(url=r.QDRANT_URL,timeout=3)
try:
 info=c.get_collection(r.QDRANT_COLLECTION);ids=[];offset=None
 for _ in range(6):
  points,offset=c.scroll(r.QDRANT_COLLECTION,limit=100,offset=offset,with_payload=False,with_vectors=False)
  ids.extend(p.id for p in points)
  if offset is None:break
 assert sorted(ids)==list(range(1,501))
 vector={'ids':sorted(ids),'points_count':info.points_count,'dimension':info.config.params.vectors.size,'distance':info.config.params.vectors.distance.value}
 assert vector['dimension']==384 and vector['distance']=='Cosine'
finally:c.close()
driver=r.get_graph_driver()
try:
 with driver.session(default_access_mode=READ_ACCESS) as s:
  ids=[row['id'] for row in s.run(Query('MATCH(p:Product) WHERE p.projection_owner=$owner RETURN p.product_id AS id ORDER BY id',timeout=5),owner=CATALOG_OWNER)]
  edges=s.run(Query('MATCH(p:Product)-[r]->() WHERE p.projection_owner=$owner AND r.projection_owner=$owner RETURN count(r) AS n',timeout=5),owner=CATALOG_OWNER).single()['n']
 assert ids==list(range(1,501)) and edges==2500
finally:driver.close()
print(json.dumps({'vector':vector,'graph':{'ids':ids,'relationships':edges},'read_only':True,'reindex':False,'model_load':False}))
''', 'index-identity-probe')
    sql = safe_probe('Business', r'''
import json
from sqlalchemy import text
from app.core.database import engine
with engine.connect() as c:
 c.execute(text('SET TRANSACTION READ ONLY'))
 products=[dict(r._mapping) for r in c.execute(text('SELECT id,is_visible FROM products ORDER BY id'))]
 assert [p['id'] for p in products]==list(range(1,501))
 assert [p['id'] for p in products if not p['is_visible']]==[1]
 print(json.dumps({'products':len(products),'visible':sum(p['is_visible'] for p in products),'hidden_ids':[1],
 'pool_configuration_only':{'size':engine.pool.size(),'max_overflow':engine.pool._max_overflow,'timeout':engine.pool.timeout()},'PID1_pool_occupancy':None}))
''', 'SQL-identity-probe')
    containment = d.contained()
    assert containment == baseline['containment']
    log_config = {r: d.old.inspect(d.audit.IDENTITIES[r])['HostConfig'].get('LogConfig') for r in ('AI', 'Business')}
    result = {'at': d.stamp(), 'status': 'PASS_RUNTIME_UNCHANGED_DATA_SEALS_PRESERVED', 'states': states,
              'data': data, 'assets': assets, 'effective': sources, 'installed_v2': baseline['source_v2'],
              'loaded': loaded, 'index_reads': indexes, 'SQL': sql, 'containment': containment,
              'delta3': d.source_parity(d.sealed(), 'sha256'), 'delta6': d.delta6('sha256'),
              'public_readiness': d.public(), 'log_config': log_config, 'metrics': metrics(),
              'attestation_limits': 'Existing PID1 diagnostic only covers declared modules; no direct Delta3 module/pool memory inspection. Child imports are not PID1 memory.'}
    save('final-readonly.json', result)
    print(json.dumps({'status': result['status'], 'tables': len(data['seals']), 'sessions': data['seals']['user_sessions']['rows'],
        'products': sql, 'graph_products': len(indexes['graph']['ids']), 'graph_relationships': indexes['graph']['relationships'],
        'vector_ids': len(indexes['vector']['ids']), 'log_config': log_config}))


def candidate_path(row):
    return OUT / 'candidate' / row['role'] / row['path'] if row['path'] == 'shared/observability.py' else OUT / 'candidate' / row['path']


def seal():
    evidence = read(OUT / 'candidate-final-source.json')
    tests = {r: read(OUT / ('isolated-' + ('ai' if r == 'AI' else 'business') + '-final.json')) for r in ('AI', 'Business')}
    for row in evidence['files']:
        assert tests[row['role']]['status'] == 'PASS'
        assert row['sha256'] == tests[row['role']]['candidate_hashes'][row['path']] == sha(candidate_path(row).read_bytes())
        body, metadata = actual(row['role'], row['destination'])
        assert sha(body) == row['pre_sha256'] and metadata == row['metadata']
        assert body == (OUT / 'effective' / row['role'] / row['path']).read_bytes()
    directory = OUT / 'sealed-catalog-instrumentation'
    directory.mkdir(exist_ok=False)
    archives = []
    for role in ('Business', 'AI'):
        members = [r for r in evidence['files'] if r['role'] == role]
        for kind in ('source', 'rollback'):
            path = directory / (role.lower() + '-' + kind + '.tar')
            with tarfile.open(path, 'x', format=tarfile.USTAR_FORMAT) as archive:
                for row in members:
                    body = candidate_path(row).read_bytes() if kind == 'source' else (OUT / 'effective' / role / row['path']).read_bytes()
                    member = tarfile.TarInfo(row['destination'].lstrip('/'))
                    member.size = len(body)
                    for k, v in row['metadata'].items(): setattr(member, k, v)
                    archive.addfile(member, io.BytesIO(body))
            with tarfile.open(path) as archive:
                assert len(archive.getmembers()) == 3
                for member, row in zip(archive.getmembers(), members):
                    assert member.isfile() and not member.issym() and not member.islnk()
                    assert member.name == row['destination'].lstrip('/')
                    assert sha(archive.extractfile(member).read()) == row['sha256' if kind == 'source' else 'pre_sha256']
                    assert {k: getattr(member, k) for k in row['metadata']} == row['metadata']
            archives.append({'role': role, 'kind': kind, 'path': str(path.relative_to(ROOT)).replace('\\', '/'),
                             'sha256': sha(path.read_bytes()), 'bytes': path.stat().st_size,
                             'generic_64KiB_bound_satisfied': path.stat().st_size <= 65536})
    manifest = {'at': d.stamp(), 'status': 'SEALED_INSTRUMENTATION_ONLY_NOT_DEPLOYED', 'files': evidence['files'],
                'archives': archives, 'target_ids': {r: d.audit.IDENTITIES[r] for r in ('AI', 'Business')},
                'tests': {r: {'path': str((OUT / ('isolated-' + ('ai' if r == 'AI' else 'business') + '-final.json')).relative_to(ROOT)).replace('\\','/'),
                              'executions': t['executions']} for r, t in tests.items()},
                'configuration_schema_changes': 0, 'new_runtime_files': 0, 'limits': evidence['limits']}
    path = directory / 'manifest.json'
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'manifest': str(path.relative_to(ROOT)), 'sha256': sha(path.read_bytes()), 'archives': archives}))


def reference(path):
    return {'path': str(path.relative_to(ROOT)).replace('\\', '/'), 'sha256': sha(path.read_bytes()), 'bytes': path.stat().st_size}


def documents():
    now = d.stamp()
    baseline = read(OUT / 'baseline.json')
    final = read(OUT / 'final-readonly.json')
    serving = read(OUT / 'serving-workload.json')
    inherited = read(OUT / 'docs-before/ATELIER_PROMPT09_RESULT.json')
    seal_path = OUT / 'sealed-catalog-instrumentation/manifest.json'
    manifest = read(seal_path)
    tests = [read(OUT / n) for n in ('isolated-ai-1.json', 'isolated-business-1.json', 'isolated-ai-final.json', 'isolated-business-final.json')]
    assert all(t['status'] == 'PASS' for t in tests)
    assert final['data']['seals'] == baseline['data']['seals'] and final['states'] == baseline['states']
    final_tests = tests[2:]
    final_unique = set(tid for batch in final_tests for tid in batch['cases'])
    all_unique = set(tid for batch in tests for tid in batch['cases'])
    executions = sum(batch['executions'] for batch in tests)
    def write_new(path, value):
        with path.open('x', encoding='utf-8') as stream: json.dump(value, stream, ensure_ascii=False, indent=2)
    limits = [
        'Staff legacy demo UI không phải production UI; actual Staff API acceptance được kế thừa.',
        'Chatbot chỉ nghiệm thu deterministic shipping, chưa nghiệm thu freeform LLM.',
        'Direct Delta3 PID1 module-memory attestation vẫn không có; diagnostic chỉ chứng minh declared modules.',
        'Không real settlement; automatic manufacturing pricing thiếu BOM/rates đã xác minh; quote và estimate NULL.',
        'ATELIER-004 production OPEN/BLOCKED; custom commerce disabled; Scope B option C chỉ là proposal, Scope B/C không activate.',
        'Không human relevance benchmark, trained KGRec hoặc measured quality improvement; không tự đặt production SLA.'
    ]
    gap = ('Catalog reliability vẫn OPEN: current final ReadTimeout e9e2c985-baf4-dd99-93dd-93c5f0281715 '
           '(3.092951s) và cooldown deb4f6a3-57e2-b9a5-d8fe-046aa4f17089 giữ nguyên. '
           'Prompt10 16/16 HTTP200 không chứng minh đã sửa. Instrumentation-only đã seal/test, chưa deploy; '
           'cần approval hẹp để thu phase/page/Business acquire/query/response evidence trước khi xét sửa hoặc đóng item2.')
    proposal = {
        'at': now, 'status': 'SEALED_INSTRUMENTATION_ONLY_APPROVAL_REQUIRED_NOT_DEPLOYED', 'approved': False,
        'purpose': 'Phân biệt HTTP page timeout, queue/drain, Business scheduling, acquire connection, query/DTO/response wall time; không claim reliability fix.',
        'causal_basis': {'proven': 'Final catalog ReadTimeout -> fail-closed503, tiếp theo gate cooldown503; dense/graph thành công. Current deployed telemetry không chỉ ra page hoặc PID1 pool wait.',
                         'root_cause_established': False, 'speculative_repair': False},
        'manifest': reference(seal_path), 'archives': manifest['archives'], 'files': manifest['files'],
        'targets': {r: {'container_id': final['states'][r]['id'], 'current_started_at': final['states'][r]['started_at']} for r in ('Business', 'AI')},
        'preserve': {'runtime_states_before': reference(OUT / 'final-readonly.json'),
            'v2_manifest_sha256': '9c4d5632f819cdf6dca85e6db3adede48b69a105c579cff96f9c1a49bc95af61',
            'allowed_v2_overlap': 'Only public_recommendation.py adds initial/final phase context; AI shared/observability.py appends catalog telemetry. Exact pre/proposed hashes pinned in files. shared/retrieval_limits.py and retrieval.py remain exact v2 hashes. No deadline/admission/result-sharing/cache/retry change.',
            'Business_observability': 'Append to Business accepted784ffcd8... bytes semantically; do not replace with AI version. Original per-role functions unchanged.',
            'Delta3_Delta6': 'All effective Delta3 and Delta6 application hashes/metadata must remain exact baseline including approved atelier_orders overlap. Business main only adds catalog middleware; lifespan/recovery/auth semantics untouched.',
            'AI_static_IPs': baseline['AI_static_IPs'], 'networks': 'Preserve all7 container IDs/config/mount/network/aliases/static assignments; only two explicitly approved start timestamps may change.',
            'data': '36 table seals exact,55 sessions separately handled on legitimate operator lifecycle,5 images,10 usage,300 neuron holds,2 CLOSED campaigns,no effective policies,ring submitted revision1 and selected regenerated image,quote/estimateNULL,other3unsubmitted; no data restore/normalization.'},
        'transport': {'method': 'Established raw Docker archive API PUT; copyUIDGID=false&noOverwriteDirNonDir=true, entire sealed tar bytes, no CLI cp/repack/split/substitution.',
            'paths': {r: '/containers/' + d.audit.IDENTITIES[r] + '/archive?path=/&copyUIDGID=false&noOverwriteDirNonDir=true' for r in ('Business', 'AI')},
            'generic_max_bytes': 65536, 'all_archives_within_generic_bound': all(a['bytes'] <= 65536 for a in manifest['archives']),
            'whitelist_extension_required': False,
            'executor': 'No deployment executor run or authorization created by Prompt10. Before approved execution, bind exact role/target/archive digest+size+paths, validate3regular unique members and exact metadata; run mocked transport helper checks before stop. Existing generic helper limit unchanged.'},
        'logging': {'events_per_process_lifetime': 4096, 'max_message_bytes': 2048, 'max_message_bytes_per_process': 8388608,
            'Docker_existing_rotation': final['log_config'], 'configuration_changes': 0,
            'privacy': 'Canonical UUID IDs + phase/page/timings/status/error class + numeric pool snapshots only; no query strings, bodies, cookies, auth headers, SQL text/parameters, secrets/customer/provider payloads; IDs never Prometheus labels.',
            'behavior': 'Warning logger used because existing request INFO events absent; failed logger cannot alter serving result; trace disabled when existing metrics flag false; missing/invalid trace headers leave route unchanged.',
            'limits': 'Budget caps message bytes, excludes Docker envelope overhead; logs rotate existing10m x3/service. Once4096 attempts consumed, no more trace messages until process lifecycle changes. No restart authorized merely to reset telemetry.'},
        'deployment_sequence_AFTER_NEW_APPROVAL': [
            'Read-only fresh preflight: exact all runtime/source/config/IP/data/containment seals, absence of drift, exact archives/test hashes. Relevant unexplained drift stops execution.',
            'One bounded Business stop; install only business-source.tar through raw archive API; verify exact hashes+uid/gid/mode/mtime before one Business start; observe readyHTTP200 and healthy.',
            'One bounded AI stop; install only ai-source.tar through raw archive API; verify exact hashes+metadata before one AI start; observe ready/semantic readiness using existing background warmup, no duplicate load/download.',
            'Read-only diagnostics parity for declared modules, protection/containment checks and targeted child regressions; no public diagnostic endpoint or live injection.',
            'Exactly one8sequential+8concurrency2 serving sample anchors2,33,11,12,3,7,4,6 number4, max2; collect page/phase/Business trace with existing aggregate PG/host signals. Stop issuing on non200/correctness/drift; settleinflight; no immediate retry.',
            'Final all protected seals/runtime overlap check. Four-category browser evidence inherited if response/UI unchanged; targeted read-only revalidation only if changed behavior warrants it. Instrumentation success does not close reliability defect.'
        ],
        'readiness_bound': {'Business': 'At most35 local ready observations, each existing short timeout; no repeated start.',
                            'AI': 'At most65 seconds for existing startup/warmup readiness observations, no timeout change to recommendation/catalog calls.'},
        'service_operations_max_proposed': {'deployment_stop': {'Business': 1, 'AI': 1}, 'deployment_start': {'Business': 1, 'AI': 1},
            'rollback_stop': {'Business': 1, 'AI': 1}, 'rollback_start': {'Business': 1, 'AI': 1},
            'all_other_services': 0, 'max_stop_total_including_rollback': 4, 'max_start_total_including_rollback': 4,
            'no_recreate_rebuild_reload_or_network_changes': True},
        'rollback': {'archives': [a for a in manifest['archives'] if a['kind'] == 'rollback'],
            'triggers': ['Exact source/metadata/target/config/IP mismatch', 'Readiness failure after bounded observation',
                         'New security/privacy/correctness regression attributable to delta', 'Unexpected protected data drift or forbidden provider/payment activity: contain and stop, preserve evidence; never roll back data'],
            'existing_catalog_timeout': 'Abort acceptance sample and retain evidence; recurring pre-existing503 alone is not proof instrumentation caused it. No arbitrary v2 rollback.',
            'scope': 'At most one source rollback cycle per changed service using exact role rollback tar; restore only3preexistingfiles/service. No DB/config restore, no automatic deployment retry after rollback.'},
        'tests': [reference(OUT / n) for n in ('isolated-ai-final.json', 'isolated-business-final.json')],
        'acceptance_limits': ['Instrumentation acceptance is observable correctness, bounded/redacted telemetry, preservedfailclosed/admission, all requests counted; no invented SLA or statistical sample threshold.',
                              'SharedReadGate coalesces an unfinished read. Child trace belongs to executing leader context; follower call is separately logged but exact follower-to-read ID association not added. Do not interpret missing follower children as dropped requests.',
                              'connection_acquire includes pool wait/new connection/pre-ping; query spans include Python/driver wall time; entry-to-endpoint includes dependency/thread scheduling, not exact purequeue. Headers/body timing bounds response path, not pure serialization.',
                              'Current instrumentation does not expose DNS/TCP handshake split, every statement duration, backendPID/client identity, internal AnyIO limiter, direct Delta3 memory or exact whole-request deadline. Follow-up needs its own evidence-driven scope.'],
        'single_operator_decision_required': 'Approve this exact manifest and four role-specific archive hashes/sizes, one stop/install/start per Business+AI and at most one source rollback cycle each if triggers occur, bounded16GET+read-only telemetry only. No reliability closure/residualrisk/ScopeB/C/provider/payment/commerce/config/schema authorization.'
    }
    proposal_path = ROOT / 'docs/ATELIER_PROMPT10_DEPLOYMENT_PROPOSAL.json'
    write_new(proposal_path, proposal)
    workloads = []
    for phase in serving['phases']:
        rows = phase['records']
        def delta(metric, stage):
            def value(samples):
                return sum(s['value'] for s in samples['AI']['samples'] if s['name'] == metric and s['labels'].get('stage') == stage and s['labels'].get('outcome') == 'ok')
            return value(phase['metrics_after']) - value(phase['metrics_before'])
        workloads.append({'phase': phase['label'], 'attempted': len(rows), 'HTTP200': sum(r.get('status') == 200 for r in rows),
            'full_source_available': sum(r.get('body', {}).get('status') == 'ok' for r in rows), 'degraded': sum(r.get('body', {}).get('status') == 'degraded' for r in rows),
            'latency_seconds': {'min': min(r['seconds'] for r in rows), 'median': statistics.median(r['seconds'] for r in rows), 'max': max(r['seconds'] for r in rows)},
            'stage_success_counts': {s: delta('lumiere_ai_stage_seconds_count', s) for s in ('catalog', 'dense', 'graph', 'verification')},
            'stage_success_seconds_sum': {s: delta('lumiere_ai_stage_seconds_sum', s) for s in ('catalog', 'embedding', 'vector', 'dense', 'graph', 'verification', 'fusion')},
            'records': [{k: r[k] for k in ('phase', 'anchor', 'started_at', 'finished_at', 'status', 'request_id', 'seconds', 'correctness', 'source_contributions')} for r in rows]})
    pg = serving['signals']['PostgreSQL_via_readonly_child']['samples']
    pgwaits = [r for r in pg if r['ungranted_locks'] or any(s['wait_event_type'] not in (None, 'Client') for s in r['activity'])]
    findings = {
        'proven': [
            'Exact deployedAIv2 installed hashes/metadata and all7identities/config/starttimestamps unchanged; Business older observability is documented accepted role-specific source, not unexplained drift.',
            'Knowncurrent e9e2c985... dense+graph success followed by finalcatalog ReadTimeout3.092951s -> HTTP5033.291s; deb4f6a3... next initialcatalog gatecooldown5030.003s. No causal evidence implicates v2.',
            'Public flow: initial fullsnapshot -> structured baseline -> dense(top100)/graph(top100)serial -> second fullsnapshot -> authoritative price/stock/name and eligibility hydration -> RRF output; personalizedfalse, customer_id cannot authorize personalization. No independent public lexical retriever; diagnosticsearch_service is distinct.',
            'Each snapshot firstGETpage1 synchronously determines total499; page_size100, fivepages; pages2..5 ThreadPoolExecutor2. New Session/page, trust_envfalse, requests scalar timeout3 => connect and read-inactivity budgets, not a3s total snapshot deadline. Session closes after page; no crosspage connection reuse/retries/cache.',
            'Catalog uses existing SharedReadGate4s/cooldown10: one snapshot worker globally perAIprocess, coalesces only unfinished identicalcatalogread with originaldeadline, deepcopypercaller/no completedcache. At most2downstream pageGETs globally in this singleAIprocess, not4 simply because2publicrequests overlap. These preexisting catalog semantics are distinct from v2 dense/graph no-crossquery-sharing.',
            'All pageheaders inherit leaderparentID, worker copy_context preserves parent; pageexecutor lacks phase/childtrace presently. Existing failure event records parent/type/duration only. Executor context exit drains running pages; timed-out synchronous work not forcibly cancelled; gate holds singleworker untilcompletion.',
            'Business /products is synchronous FastAPI route, get_dblazy SessionLocal with finallyclose; countvisible, joined pagequery orderedid and batched reviewedattrs, DTO validation then FastAPI serialization/ASGIresponse. SQL poolconfiguration5+overflow10/pooltimeout3/connecttimeout3; OperationalError/InterfaceError/PoolTimeout become redacted503 RetryAfter5.',
            'Prompt10 finite16GET produced16HTTP200,16ok/fullsourceavailable,0degraded,64correct outputchecks,0cancelled. Successfuldense/graph8counts each perphase; exact finaldenseRRFrankcontribution not exposed. Current failure evidence2/25 is preserved separately.',
            'Existing protectedmetrics available, but both logstreams show0structured request/source events during successfulsample; no deployed perpage/phase, poolcheckout, SQLwall or response segment tracing. No invasive PID1tracing or publicendpoint introduced.'
        ],
        'supported_not_established': [
            'Short-lived Sessions necessarily forego crosspage TCP pooling; extra connectionsetup may increase exposure to scheduling/transportdelay. This does not prove a network defect or cause of either503.',
            'Near3s HTTP read versus3s SQL poolwait are compatible durations but cannot establish actual pool exhaustion. FiveidlePGconnections are not PID1 checkedout counts.',
            'Sampled40PG snapshots show no ungrantedlocks or nonClientwaitevents, and sampledAI/Businesscgroup counters show no throttling/OOM. These exclude only observed sample states, not sub-sample or historicaltransients.',
            'Firstcurrent request3.641s and one1.797s sequentialrequest retain intermittentlatency signal. Aggregate stages cannot assign their slowtime to exactpage/worker/pool/model component.'
        ],
        'unverified_hypotheses': ['HTTP/DNS/connect/read transport delay', 'AI pageworker or Business AnyIO/thread scheduling delay',
            'Business actual connectioncheckout/pre-ping/newconnection delay', 'PostgreSQL transient lock/wait/execution delay',
            'DTO/response serialization or transportbackpressure', 'Host/VM/container resource contention'],
        'not_observable_under_current_constraints': ['DirectPID1 SQLpooloccupancy/internal workerqueues', 'Historical failingpage/Businessentry/exit/query/backendwait correlation',
            'Perrequestinitial/finalcatalogtiming or exact workerqueue timing from existing aggregatehistograms', 'ExactdensecandidateRRFranks/contribution in publicpayload'],
        'confidence': 'High failingcomponent/propagation; deeper rootcause unresolved. Instrumentation is diagnostic preparation only.',
        'historical_link': 'Prompt08 c04119c6... graph3.010s degraded then finalcatalog3.468sReadTimeout/endtoend12.524s; currentdense/graphsucceeded. Same dependency/contract, no proof of identical deepercause.',
        'alternatives_rejected': ['No timeout/pool/worker increase without causal evidence', 'No retries/cache/stalefallback/disabledcooldown/source removal',
            'No stale finalsnapshot or hundreds of perIDcalls; no existing batchID contract', 'No SQL/index/reindex/config/model/network architecture changes justified by current healthyplans or sample'],
        'source_locations': ['AI/jewelry_agents/public_recommendation.py:recommend_public', 'AI/jewelry_agents/business_catalog.py:fetch_catalog/_fetch_catalog',
            'shared/retrieval_limits.py:SharedReadGate.call_with_timeout and SourceGate._call', 'shared/observability.py:ObservabilityMiddleware/log_source_failure',
            'backend/app/routers/catalog.py:list_products/public_product_query', 'backend/app/core/database.py:get_db/engine',
            'backend/app/services/product_attributes.py:public_products/active_reviews', 'backend/app/main.py:database_unavailable/install_observability']
    }
    safety = {k: 0 for k in ('provider_inference_calls', 'provider_metadata_calls', 'payment_webhook_calls', 'protected_runtime_stops',
        'protected_runtime_starts', 'protected_runtime_restarts', 'rollbacks', 'unauthorized_data_changes', 'campaign_activations',
        'effective_policy_activations', 'outstanding_FLUX_hold_releases', 'Git_operations', 'protected_runtime_source_config_schema_changes')}
    safety['basis'] = 'Agent-action inventory: only localpublicGET, existinginternalmetrics/diagnosticGET, Dockerread/childprobes, in-memorynetwork-deniedtests and localfilewrites. Final36seals/usage/holds/assets/containment and exactall7start/config/source attestations corroborate no protectedmutations; counts do not claim unseen externaloperator traffic.'
    result = {'at': now, 'timezone': 'Asia/Bangkok (UTC+07:00)',
        'status': 'INSTRUMENTATION_PREPARED_ISOLATED_TESTS_PASS_SEALED_APPROVAL_REQUIRED_ROOT_CAUSE_UNRESOLVED_SCOPE_A_PARTIAL_PRODUCTION_BLOCKED',
        'input_checkpoint': {'at': inherited['at'], 'status': inherited['status'], 'matches_requested': True, 'newer_checkpoint_found': False},
        'canonical_inputs': baseline['canonical_inputs'], 'runtime_and_data': {
            'baseline': reference(OUT / 'baseline.json'), 'final': reference(OUT / 'final-readonly.json'), 'states': final['states'],
            'AI_static_IPs': baseline['AI_static_IPs'], 'installed_v2': final['installed_v2'],
            'data_seals': {'unchanged': 36, 'business_tables': 35, 'sessions': 55, 'session_lifecycle_changes_observed': 0, 'session_mutations': 0},
            'SQL': final['SQL'], 'Neo4j_products': 500, 'Neo4j_relationships': 2500,
            'Qdrant_IDs': 500, 'Qdrant_dimensions': 384, 'Qdrant_distance': 'Cosine', 'images': 5, 'usage_records': 10,
            'provider_historical_totals_preserved': {'Groq_POST': 5, 'FLUX_POST': 5, 'provider_metadata_GET': 0, 'provider_reported_tokens': 5303, 'FLUX_estimated_neurons': 288, 'FLUX_outstanding_neuron_holds': 300},
            'campaigns_CLOSED': 2, 'effective_policies_absent_both_roles': True, 'ring': {k: v for k, v in final['assets'].items() if k != 'images'},
            'Delta3_Delta6': 'Exacteffectivehashes/metadata PASS; unchanged starts/declaredPID1parity. Direct3Delta3modules-memoryattestation remains unavailable.',
            'attestation_limits': final['attestation_limits']},
        'catalog_reliability': findings,
        'historical_Prompt09_serving': {'complete_sample': {'n': 16, 'HTTP200': 16, 'full_source': 16},
            'initial_interrupted': {'attempted': 5, 'HTTP200': 3, 'HTTP503': 2, 'planned_cancelled': 3}, 'browser': {'categories': 4, 'GETs': 4, 'HTTP200': 4},
            'total_including_browser': {'actual_GETs': 25, 'HTTP200': 23, 'HTTP503': 2},
            'failure_request_ids': ['e9e2c985-baf4-dd99-93dd-93c5f0281715', 'deb4f6a3-57e2-b9a5-d8fe-046aa4f17089'],
            'accepted_comparison': {'before': {'sequential_full_source': '8/8', 'sequential_median': .445, 'concurrency2_full_source': '4/8', 'concurrency2_median': .3205},
                                    'after': {'sequential_full_source': '8/8', 'sequential_median': .328, 'concurrency2_full_source': '8/8', 'concurrency2_median': .3515}},
            'not_replaced_by_current_success': True},
        'Prompt10_serving': {'declaration': reference(OUT / 'workload-declaration.json'), 'evidence': reference(OUT / 'serving-workload.json'),
            'planned': 16, 'attempted': serving['attempted'], 'completed': serving['completed'], 'cancelled': serving['cancelled'],
            'HTTP200': 16, 'HTTP_non200': 0, 'full_source_available': 16, 'degraded': 0, 'max_concurrency': 2, 'number': 4,
            'candidate_checks': 64, 'workloads': workloads, 'failure_IDs': [], 'new_browser_observations': 0,
            'perphase_catalog': 'Eachphase8initial+8finalsuccess counts from PID1metrics; exactperrequest/page detail not currentlyobservable. Underlyingfullsourcesuccess does not quantify perdensefinalrank contribution.',
            'telemetry': {'samples_each': 40, 'sample_period_seconds': .5, 'PG_ungranted_or_nonClient_wait_samples': len(pgwaits),
                'sampled_cgroup_throttling_or_OOM': False, 'PID1_pool_occupancy': None, 'AI_Business_structured_events_in_sample': 0,
                'limits': '20s bounded monitoring contains allsamplewindows; childDBconnection/execCPU introduces monitoringoverhead. No directcatalogprobes or extra publicconcurrency; discreteobservations cannot rule out briefunseenwaits.'},
            'interpretation': 'Equivalentworkloadonly. Newseqmedian0.359s/max3.641s, concurrency2median0.3905s; no causalperformanceimprovement, coldstartguarantee, SLA or eliminationclaim. Historical2/25 staysseparate.'},
        'source_and_tests': {'kind': 'Instrumentation-only, no speculative reliability repair.',
            'files': manifest['files'], 'application_root_files_modified': 0, 'isolated_candidate_destinations': 6,
            'new_test_files': ['AI/tests/test_catalog_trace.py', 'backend/tests/test_catalog_trace.py'], 'new_test_IDs': 13,
            'Prompt10_successful_executions_all_drafts': executions, 'Prompt10_unique_test_IDs_all_drafts': len(all_unique),
            'final_source_executions': sum(t['executions'] for t in final_tests), 'final_source_unique_test_IDs': len(final_unique),
            'service_qualified_final_IDs': sum(t['unique_ids'] for t in final_tests),
            'count_note': '98initialdraft+99final=197executions across95unqualifiedIDs. FourunchangedObservabilityTests executed in bothservices count twice in executions, once in globaluniqueIDs. FinalAI89/Business10;13newIDs(7AI+6Business).',
            'failures': 0, 'corrected_unit_test_failures': 0, 'skipped': 0, 'offline_only': True, 'new_PG_HTTP_test_IDs': 0,
            'isolated_PG_schemas_created': 0, 'cleanup': '0newschemas/resources persisted; all mocked pageexecutors/sessions closed in tests, childprocesses exited; inherited67/67schemascleaned unchanged.',
            'inherited': {'installed_source_tests_Prompt09': 94, 'Prompt09_successful_executions': 328, 'Prompt09_unique_IDs': 95,
                'Prompt06_to09_successful_executions': 486, 'not_486_unique_tests': True, 'PG_HTTP_unique_IDs': 53, 'schemas_cleaned': '67/67',
                'new_cumulative_successful_executions_Prompt06_to10': 486 + executions,
                'reuse': 'ExactunchangedDelta3/Delta6/auth/ownership/privatecache/AtelierRAG/provenance contracts and fourbrowsercategories remain applicable. No protectedmutation/browser or broad commerce/provider suite rerun.'},
            'retained_preparation_failures': ['Sandbox Dockerpipeaccessdenied; read-only escalation succeeded, no service action.',
                'Baseline verifier initially compared Businessobservability to AIv2localfile; reconciled exactacceptedBusiness784ffcd8 hash via business-effective-source manifest, no runtime drift.',
                'Initialcandidatebuilder expected LF in installed CRLFtext; fixedlocalnormalization, exactrollbackbytes retained.',
                'Read-only Qdrantprobe used unsupportedcontextmanager(TypeError); safeframes retained, correctedexplicitclose; finalidentityreadPASS. No applicationdefect/testPASS fabricated.'],
            'receipts': [reference(OUT / n) for n in ('isolated-ai-1.json', 'isolated-business-1.json', 'isolated-ai-final.json', 'isolated-business-final.json')]},
        'deployment_boundary': {'proposal': reference(proposal_path), 'manifest': reference(seal_path), 'archives': manifest['archives'],
            'deployed': False, 'operator_approval_record': None, 'proposed_service_operations': proposal['service_operations_max_proposed'],
            'next_decision': proposal['single_operator_decision_required']},
        'Scope_A': {'scoped_PASS': 18, 'item2': 'PARTIAL', 'catalog_issue': 'OPEN', 'remaining_gap': gap,
            'affected_matrix_entries': [2,3,9,13,18,19], 'other18_statuses_preserved': True, 'criteria_relaxed': False,
            'residual_risk_accepted_by_agent_or_operator': False, 'limitations': limits},
        'safety_totals': safety,
        'evidence': [reference(p) for p in sorted(OUT.rglob('*.json')) if p.name != 'ATELIER_PROMPT10_RESULT.json'],
        'next_operator_action': proposal['single_operator_decision_required']}
    matrix_path = ROOT / 'docs/ATELIER_SCOPE_A_ACCEPTANCE_MATRIX.json'
    matrix = read(matrix_path)
    assert matrix_path.read_bytes() == (OUT / 'docs-before/ATELIER_SCOPE_A_ACCEPTANCE_MATRIX.json').read_bytes()
    matrix['at'] = now
    matrix['prompt10_result'] = 'docs/ATELIER_PROMPT10_RESULT.json'
    matrix['remaining_applicable_gap'] = gap
    for item in matrix['items']:
        if item['number'] in (2,3,9,13,18,19):
            item['prompt10_applicability'] = {'runtime': 'Unchanged exactcheckpointv2;36seals/55sessions/images/usage/holds preserved.',
                'prepared_only': 'Instrumentation-only6destinations isolated; final99executions/95uniqueIDs PASS; not deployed/servingfix.',
                'serving': 'Newfinite16GET200/fullsource; historical23/25HTTP200+2/25HTTP503 retained;4categorybrowser evidence inherited.',
                'closure': 'Item2 remainsPARTIAL; other scoped statuses preserved, no criteria/SLA relaxation.'}
        if item['number'] == 2:
            item['pending_operator_input'] = gap
    matrix_path.write_text(json.dumps(matrix, ensure_ascii=False, indent=2), encoding='utf-8')
    for name, title, body in (
        ('ATELIER_KNOWN_ISSUES.md', 'Prompt10 — catalog vẫn OPEN; instrumentation đã chuẩn bị',
         'CheckpointPrompt09 khớp; runtime/v2/data seals giữ nguyên. Một mẫu16GET:16HTTP200/fullsource,0degraded/cancelled; seqmedian0.359s(max3.641s), concurrency2median0.3905s. Không thay thế historical23/25HTTP200+2/25HTTP503. Cơ chế latency sâu chưa xác định: thiếu phase/page/Businesscheckout/response correlation; không suy pool exhaustion từ hai timeout gần3s. Instrumentation-only6destinations đã seal; final99executions/95uniqueIDsPASS,13testIDsmới; chưa deploy, chưa sửa reliability. ScopeA18scopedPASS/item2PARTIAL. Tất cả limitations và ScopeB/C/production blockers giữ nguyên.'),
        ('ATELIER_OPERATOR_DECISIONS.md', 'Prompt10 — một quyết định deployment hẹp đang chờ; chưa có approval',
         'Không ghi nhận quyết định mới hoặc residual-risk acceptance. Proposal instrumentation-only cho Business+AI, exact manifest/4archives trong linkedproposal; đề xuất1stop/install/start mỗi service và tốiđa1source rollbackcycle mỗi service theo triggers,0servicekhác. Cần approval mới đúng hashes/sizes trước bất kỳ runtime mutation; sauinstallchỉ một mẫu8sequential+8concurrency2/max2 cùng telemetry. Không authorize provider/payment/config/schema/commerce/ScopeB/C;300holds/twoCLOSEDcampaigns giữ nguyên.')):
        path = ROOT / 'docs' / name
        previous = path.read_bytes()
        assert previous == (OUT / 'docs-before' / name).read_bytes()
        section = '<!-- PROMPT10_CURRENT_START -->\n## ' + title + ' — ' + now + '\n\n' + body + '\n\n[Kết quả Prompt10](ATELIER_PROMPT10_RESULT.json) · [Exact sealed proposal](ATELIER_PROMPT10_DEPLOYMENT_PROPOSAL.json). Các checkpoint bên dưới là lịch sử.\n<!-- PROMPT10_CURRENT_END -->\n\n'
        path.write_bytes(section.encode('utf-8') + previous)
    result['canonical_updates'] = [reference(ROOT / 'docs' / name) for name in CANONICAL if name != 'ATELIER_PROMPT09_RESULT.json']
    assert (ROOT / 'docs/ATELIER_PROMPT09_RESULT.json').read_bytes() == (OUT / 'docs-before/ATELIER_PROMPT09_RESULT.json').read_bytes()
    write_new(ROOT / 'docs/ATELIER_PROMPT10_RESULT.json', result)
    print(json.dumps({'status': result['status'], 'at': now, 'manifest': proposal['manifest'], 'tests': {'executions': executions, 'unique': len(all_unique), 'final_executions': 99, 'final_unique': len(final_unique)}, 'Scope_A_item2': 'PARTIAL'}))


def validate_artifacts():
    """Validate all final seals plus retain exact initial tested draft by its hashes."""
    original = read(OUT / 'candidate-source.json')
    draft = OUT / 'initial-tested-draft'
    for row in original['files']:
        target = draft / row['path']
        if target.exists():
            assert sha(target.read_bytes()) == row['sha256']
            continue
        if row['new']:
            value = (OUT / 'candidate/shared/catalog_trace.py').read_text(encoding='utf-8')
            value = value.replace('import threading\n', '')
            value = value.replace('_event_budget = 4096  # Per process lifetime: at most 8 MiB of message bytes.\n_event_lock = threading.Lock()\n', '')
            value = value.replace('    global _event_budget\n', '')
            begin = value.index('            message = json.dumps(value, separators=')
            end = value.index('\n    except Exception:', begin)
            value = value[:begin] + "            logging.getLogger('lumiere.catalog').warning(json.dumps(value, separators=(',', ':')))" + value[end:]
        else:
            value = (OUT / 'candidate' / row['path']).read_text(encoding='utf-8')
            value = value.replace('from shared import observability as trace', 'from shared import catalog_trace as trace')
            value = value.replace('from shared.observability import catalog_phase', 'from shared.catalog_trace import catalog_phase')
            value = value.replace('from shared.observability import CatalogTraceMiddleware', 'from shared.catalog_trace import CatalogTraceMiddleware')
            value = value.replace('from shared.observability import endpoint_enter, acquire_connection, stage', 'from shared.catalog_trace import endpoint_enter, acquire_connection, stage')
            value = value.replace("                try:\n                    response=client.get(base+'/products',params={'page':number,'page_size':100},timeout=3,headers=child_headers)\n                finally:\n                    get_seconds=time.perf_counter()-get_started",
                "                response=client.get(base+'/products',params={'page':number,'page_size':100},timeout=3,headers=child_headers)\n                get_seconds=time.perf_counter()-get_started")
        assert sha(value.encode()) == row['sha256'], row['path'] + ' initial draft reconstruction hash mismatch'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(value.encode())
    # Retain both exact initial test source generations as evidenced, not rerun.
    for role, module, path in (('ai', 'test_prompt10_ai', 'AI/tests/test_catalog_trace.py'),
                               ('business', 'test_prompt10_business', 'backend/tests/test_catalog_trace.py')):
        value = (ROOT / path).read_text(encoding='utf-8-sig')
        if role == 'ai':
            value = value.replace('from shared import observability as trace, observability', 'from shared import catalog_trace as trace, observability')
            value = value[:value.index('\n    def test_record_size_and_lifetime_budget_bound_logging')].rstrip() + '\n'
        else:
            value = value.replace('from shared import observability as trace', 'from shared import catalog_trace as trace')
        assert sha(value.encode()) == read(OUT / ('isolated-' + role + '-1.json'))['test_hashes'][module]
        target = draft / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists(): assert target.read_bytes() == value.encode()
        else: target.write_bytes(value.encode())
    result = read(ROOT / 'docs/ATELIER_PROMPT10_RESULT.json')
    proposal = read(ROOT / 'docs/ATELIER_PROMPT10_DEPLOYMENT_PROPOSAL.json')
    manifest = read(ROOT / proposal['manifest']['path'])
    assert sha((ROOT / proposal['manifest']['path']).read_bytes()) == proposal['manifest']['sha256']
    assert proposal['files'] == manifest['files'] == result['source_and_tests']['files']
    for arc in manifest['archives']:
        path = ROOT / arc['path']
        assert sha(path.read_bytes()) == arc['sha256'] and path.stat().st_size == arc['bytes'] <= 65536
        rows = [r for r in manifest['files'] if r['role'] == arc['role']]
        with tarfile.open(path) as archive:
            assert len(archive.getmembers()) == len(rows) == 3
            for member, row in zip(archive.getmembers(), rows):
                assert member.isfile() and member.name == row['destination'].lstrip('/')
                assert sha(archive.extractfile(member).read()) == row['sha256' if arc['kind'] == 'source' else 'pre_sha256']
                assert {k: getattr(member, k) for k in row['metadata']} == row['metadata']
    for row in manifest['files']:
        assert sha(candidate_path(row).read_bytes()) == row['sha256']
    for item in result['evidence'] + result['canonical_updates'] + result['source_and_tests']['receipts']:
        assert sha((ROOT / item['path']).read_bytes()) == item['sha256'], item['path']
    assert sha((ROOT / result['deployment_boundary']['proposal']['path']).read_bytes()) == result['deployment_boundary']['proposal']['sha256']
    matrix = read(ROOT / 'docs/ATELIER_SCOPE_A_ACCEPTANCE_MATRIX.json')
    old_matrix = read(OUT / 'docs-before/ATELIER_SCOPE_A_ACCEPTANCE_MATRIX.json')
    assert [(i['number'], i['status']) for i in matrix['items']] == [(i['number'], i['status']) for i in old_matrix['items']]
    assert (ROOT / 'docs/ATELIER_PROMPT09_RESULT.json').read_bytes() == (OUT / 'docs-before/ATELIER_PROMPT09_RESULT.json').read_bytes()
    for name in ('ATELIER_KNOWN_ISSUES.md', 'ATELIER_OPERATOR_DECISIONS.md'):
        assert (ROOT / 'docs' / name).read_bytes().endswith((OUT / 'docs-before' / name).read_bytes())
    save('artifact-validation.json', {'at': d.stamp(), 'status': 'PASS', 'manifest_sha256': proposal['manifest']['sha256'],
        'archives_verified': 4, 'destinations_verified': 6, 'prior_canonical_bytes_preserved': True,
        'initial_tested_draft_exact_hash_retention': True, 'matrix_status_changes': 0,
        'scope': 'Local artifact/hash/metadata consistency checks, not application tests or deployment.'})
    print(json.dumps({'artifact_validation': 'PASS', 'runtime_operations': 0, 'matrix_status_changes': 0}))


if __name__ == '__main__':
    {'baseline': baseline, 'workload': workload, 'prepare': prepare,
     'finalize-candidate': finalize_candidate,
     'test-ai': lambda: isolated('AI', 'isolated-ai-final'),
     'test-business': lambda: isolated('Business', 'isolated-business-final'),
     'final-readonly': final_readonly, 'seal': seal, 'documents': documents,
     'validate-artifacts': validate_artifacts}[sys.argv[1]]()
