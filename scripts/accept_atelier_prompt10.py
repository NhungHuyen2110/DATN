"""Installed-source child tests and one approved bounded serving sample."""
import json
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import deploy_atelier_prompt10 as m

p=m.p
d=m.d
OUT=m.OUT


def regressions():
    m.check('deployment','PASS_EXACT_INSTRUMENTATION_DEPLOYMENT',m.read(OUT/'deployment-result.json')['status'])
    m.verify_sources(('Business','AI'))
    for role in ('AI','Business'):
        receipt=m.read(p.OUT/('isolated-'+role.lower()+'-final.json'))
        sources={}
        for name in receipt['test_hashes']:
            path=m.ROOT/('backend/tests/test_observability.py' if name=='test_observability' else ('AI/tests/test_catalog_trace.py' if name=='test_prompt10_ai' else 'backend/tests/test_catalog_trace.py' if name=='test_prompt10_business' else 'AI/tests/'+name+'.py'))
            sources[name]=path.read_text(encoding='utf-8-sig')
            m.check('exact_prepared_test.'+name,receipt['test_hashes'][name],m.sha(sources[name].encode()))
        code='sources='+repr(sources)+'\ntests='+repr(list(sources))+'\ntest_root='+repr('/srv/AI/tests/' if role=='AI' else '/srv/backend/tests/')+r'''
import os,sys,io,json,socket,unittest,importlib.abc,importlib.util,contextlib
from unittest.mock import patch
os.environ.update(LUMIERE_LOAD_DOTENV='false',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',LUMIERE_RETRIEVAL_LIMITS_ENABLED='false',LUMIERE_METRICS_ENABLED='true')
class TestsOnlyLoader(importlib.abc.MetaPathFinder,importlib.abc.Loader):
 def find_spec(self,fullname,path=None,target=None):
  return importlib.util.spec_from_loader(fullname,self) if fullname in sources else None
 def create_module(self,spec):return None
 def exec_module(self,module):
  module.__file__=test_root+module.__name__+'.py'
  exec(compile(sources[module.__name__],module.__file__,'exec'),module.__dict__)
sys.meta_path.insert(0,TestsOnlyLoader())
def ids(suite):
 if isinstance(suite,unittest.TestSuite):return sum([ids(t) for t in suite],[])
 return [suite.id()]
stream=io.StringIO()
with patch.object(socket.socket,'connect',side_effect=AssertionError('Network denied')),contextlib.redirect_stdout(stream),contextlib.redirect_stderr(stream):
 suite=unittest.defaultTestLoader.loadTestsFromNames(tests);cases=ids(suite)
 result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
print(json.dumps({'status':'PASS' if result.wasSuccessful() else 'FAIL','executions':result.testsRun,'cases':cases,'unique_ids':len(set(cases)),
 'failures':len(result.failures),'errors':len(result.errors),'skipped':len(result.skipped),'log':stream.getvalue(),
 'failed_cases':[t.id() for t,_ in result.failures+result.errors],'network_denied':True,'container_file_writes':0,'new_schemas':0,
 'scope':'Installed application source imported from container disk in a separate child; test modules only in memory. Not direct PID1 memory attestation.'}))
'''
        result=d.audit.probe(d.audit.IDENTITIES[role],code)
        result.update(at=d.stamp(),role=role,test_hashes=receipt['test_hashes'])
        m.save('installed-tests-'+role+'.json',result)
        print(json.dumps({k:result[k] for k in ('role','status','executions','failures','errors','skipped')}),flush=True)
        m.check('installed_tests.'+role,'PASS',result['status'])
        m.check('same_test_selection.'+role,set(receipt['cases']),set(result['cases']))


TRACE_EVENTS={'catalog_call','catalog_snapshot','catalog_page','catalog_business'}
TRACE_FIELDS={'event','parent_id','read_id','child_id','phase','page','outcome','error_type','seconds','queue_seconds','get_seconds','decode_seconds','http_status','entry_to_endpoint_seconds','entry_to_headers_seconds','stages','pool_before','pool_after','cooldown_seconds','busy','total','pages'}


def logs(since):
    result={}
    for role in ('AI','Business'):
        process=subprocess.run(['docker','logs','--timestamps','--since',since,'--tail','10000',d.audit.IDENTITIES[role]],capture_output=True,timeout=25,check=True)
        events=[];others=[];unknown_keys=[];lines=0;max_bytes=0
        for line in (process.stdout+process.stderr).decode(errors='replace').splitlines():
            lines+=1;start=line.find('{')
            if start<0:continue
            try:value=json.loads(line[start:])
            except ValueError:continue
            if value.get('event') in TRACE_EVENTS:
                n=len(line[start:].encode());max_bytes=max(max_bytes,n)
                extra=set(value)-TRACE_FIELDS
                if extra:unknown_keys.append(sorted(extra))
                # Retain every catalog event including unmatched IDs; no payload-bearing raw logs.
                timestamp=line.split()[0]
                valid_timestamp=bool(re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z',timestamp))
                events.append({'at':timestamp if valid_timestamp else None,'timestamp_unavailable':not valid_timestamp,'message_bytes':n,**{k:v for k,v in value.items() if k in TRACE_FIELDS}})
            elif value.get('event')=='retrieval_source_failure':
                others.append({'at':line.split()[0],**{k:value[k] for k in ('event','request_id','source','error_type','reason','duration_seconds') if k in value}})
        result[role]={'events':events,'source_failures':others,'unknown_trace_keys':unknown_keys,'max_message_bytes':max_bytes,'line_count':lines,'both_streams':True,'raw_retained':False}
    return result


def metrics():
    code=p.METRICS.replace("samples=[{'name'", "all_families=list(text_string_to_metric_families(r.text))\n forbidden_labels=[{'metric':s.name,'keys':sorted(s.labels)} for f in all_families for s in f.samples if any(k in ('request_id','parent_id','child_id','read_id') for k in s.labels)]\n samples=[{'name'")
    code=code.replace("print(json.dumps({'samples':samples}))", "print(json.dumps({'samples':samples,'forbidden_id_labels':forbidden_labels}))")
    return {role:d.audit.probe(d.audit.IDENTITIES[role],code.replace("port=8001 if os.getenv('POSTGRES_DB') else 8000",'port='+('8001' if role=='Business' else '8000'))) for role in ('AI','Business')}


def workload():
    m.check('single_workload',False,(OUT/'workload-declaration.json').exists())
    for role in ('AI','Business'):m.check('installed_tests','PASS',m.read(OUT/('installed-tests-'+role+'.json'))['status'])
    m.stable_states(('Business','AI'));m.verify_sources(('Business','AI'));m.safety()
    old=m.read(m.ROOT/'.local-tmp/atelier-prompt09/deployment-v2/serving-workload.json')
    live={r['id']:r for r in old['catalog']}
    m.check('oracle',499,len(live))
    anchors=[2,33,11,12,3,7,4,6]
    m.save('workload-declaration.json',{'at':d.stamp(),'planned':16,'anchors':anchors,'number':4,'max_concurrency':2,'ingress':'http://127.0.0.1:18080/','abort':'non200/correctness/drift; settle inflight; no retry','no_direct_catalog_probes':True})
    started=d.stamp();before=metrics();resources_before=p.prior.resources()
    stop=threading.Event();lock=threading.Lock();records=[];cancelled=[];phases=[];inflight=0;peak=0
    def probe(label,anchor):
        nonlocal inflight,peak
        row={'phase':label,'anchor':anchor,'started_at':d.stamp(),'attempted':True}
        with lock:inflight+=1;peak=max(peak,inflight)
        try:
            value=p.prior.get('/ai/recommendations/v2?customer_id=GUEST&product_id='+str(anchor)+'&number=4');row.update(value)
            if value['status']!=200:
                stop.set();row['correctness']='FAIL_CLOSED' if 'data' not in value['body'] else 'UNEXPECTED_DATA_ON_ERROR'
            else:
                body=value['body'];ids=[r['ProductID'] for r in body['data']]
                assert len(ids)==len(set(ids))==4 and anchor not in ids and 1 not in ids and body['personalized'] is False
                for item in body['data']:
                    expected=live[item['ProductID']]
                    assert expected['is_visible'] and item['Stock']==expected['stock']>0
                    assert Decimal(item['SalePrice'])==Decimal(expected['price_vnd'])
                    assert item['ProductName']==expected['name'] and item['verified_source']=='business_api'
                row['correctness']='PASS';row['checked_items']=len(ids)
        except Exception as error:
            stop.set();row['runner_error_type']=type(error).__name__;row['correctness']='RUNNER_OR_CORRECTNESS_FAILURE'
        finally:
            row['finished_at']=d.stamp()
            with lock:
                inflight-=1;records.append(row)
                with (OUT/'serving-observations.jsonl').open('a',encoding='utf-8') as stream:stream.write(json.dumps(row,ensure_ascii=False)+'\n')
            print(json.dumps({'phase':label,'anchor':anchor,'status':row.get('status'),'request_id':row.get('request_id'),'seconds':row.get('seconds'),'correctness':row.get('correctness')}),flush=True)
        return row
    with ThreadPoolExecutor(max_workers=3) as monitor:
        futures={role:monitor.submit(d.audit.probe,d.audit.IDENTITIES[role],p.TELEMETRY) for role in ('AI','Business')}
        futures['PG_readonly']=monitor.submit(d.audit.probe,d.B,p.PG_TELEMETRY)
        for label,concurrency in (('sequential',1),('concurrency2',2)):
            phase_before=metrics()
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                for offset in range(0,len(anchors),concurrency):
                    if stop.is_set():
                        cancelled.extend({'phase':label,'anchor':a,'attempted':False} for a in anchors[offset:]);break
                    running=[pool.submit(probe,label,a) for a in anchors[offset:offset+concurrency]]
                    for future in running:future.result()
                    # Capture bounded trace evidence after each batch, before rotation.
                    capture=logs(started)
                    with (OUT/'trace-latest.json').open('w',encoding='utf-8') as stream:json.dump(capture,stream,ensure_ascii=False)
                    if any(v['unknown_trace_keys'] or v['max_message_bytes']>2048 for v in capture.values()):stop.set()
                    containment=d.contained()
                    if containment!=m.read(OUT/'preflight.json')['containment']:stop.set()
            phases.append({'label':label,'records':[r for r in records if r['phase']==label],'metrics_before':phase_before,'metrics_after':metrics()})
        signals={}
        for name,future in futures.items():
            try:signals[name]=future.result()
            except Exception as error:signals[name]={'telemetry_error_type':type(error).__name__}
    result={'at':d.stamp(),'started_at':started,'planned':16,'attempted':len(records),'completed':sum('status' in r for r in records),'cancelled':cancelled,'in_flight':inflight,'peak_in_flight':peak,'phases':phases,'signals':signals,'logs':logs(started),'metrics_before':before,'metrics_after':metrics(),'resources_before':resources_before,'resources_after':p.prior.resources(),'stop_triggered':stop.is_set()}
    m.save('serving-workload.json',result)
    print(json.dumps({'planned':16,'attempted':result['attempted'],'completed':result['completed'],'cancelled':len(cancelled),'in_flight':inflight,'peak':peak,'events':{r:len(v['events']) for r,v in result['logs'].items()}}),flush=True)


def final():
    result={'at':d.stamp(),'states':m.stable_states(('Business','AI')),'sources':m.verify_sources(('Business','AI')),**m.safety(),'metrics':metrics(),'networks':m.networks()}
    m.save('final-readonly.json',result)
    print(json.dumps({'final_protection':'PASS','tables':len(result['data']['seals']),'sessions':result['data']['seals']['user_sessions']['rows']}))


if __name__=='__main__':{'regressions':regressions,'workload':workload,'final':final}[sys.argv[1]]()
