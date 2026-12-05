"""Exact approved installed-source regression selections and one32GET acceptance episode."""
import json
import os
from pathlib import Path
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from unittest.mock import patch
import urllib.request
import urllib.error

import deploy_atelier_prompt11 as m
import prepare_atelier_prompt11b as prep
import investigate_atelier_prompt11 as inherited
import accept_atelier_prompt10 as old_accept

ROOT=m.ROOT;OUT=m.OUT;d=m.d

class Captured(Exception):pass

def selection(function):
    value={}
    def collect(role,sources,tests,*args,**kwargs):
        value.update(role=role,sources=sources,tests=tests);raise Captured()
    with patch.object(inherited,'child',side_effect=collect):
        try:function()
        except Captured:pass
    assert value
    return value

def regressions():
    m.check('deployed','PASS_EXACT_A_C_DEPLOYMENT',m.read(OUT/'deployment-result.json')['status'])
    m.artifacts();m.verify_sources(('Business','AI'))
    proposals=m.read(m.PROPOSAL)['installed_source_regressions']
    groups=[('AI',selection(lambda:inherited.tests('AI',True)),proposals['AI_selection_receipt']),
        ('Business-base',selection(prep.final_business),proposals['Business_selection_receipts'][0]),
        ('Business-edges',selection(prep.response_edges),proposals['Business_selection_receipts'][1]),
        ('Business-Atelier',selection(prep.atelier_compatibility),proposals['Business_selection_receipts'][2])]
    for name,group,reference in groups:
        prior=m.read(ROOT/reference['path'])
        # Retain exact prepared test/fixture texts; strip all application overrides.
        sources={key:value for key,value in group['sources'].items() if key.startswith('test_') or key.startswith('baseline_')}
        m.check('no_application_loader_override',True,all(k.startswith(('test_','baseline_')) for k in sources))
        for key,value in sources.items():m.check('exact_test_text.'+key,prior['source_hashes'][key],m.sha(value['text'].encode()))
        result=inherited.child(group['role'],sources,group['tests'])
        result.update(group=name,application_modules_overridden=[],
            execution_scope='Installed application modules imported from container disk in a separate child; only exact test/fixture modules injected. Not PID1 serving.',
            prepared_receipt=reference)
        m.save('installed-tests-'+name+'.json',result)
        print(json.dumps({k:result[k] for k in ('group','status','executions','failures','errors','skipped')}),flush=True)
        if result['status']!='PASS':
            print(result['log'][-18000:]);raise AssertionError('installed_source_regression.'+name)
        m.check('same_selected_cases.'+name,set(prior['cases']),set(result['cases']))
    total=sum(m.read(OUT/('installed-tests-'+name+'.json'))['executions'] for name,_,_ in groups)
    m.check('exact_executions',61,total)
    m.save('installed-tests-summary.json',{'at':d.stamp(),'status':'PASS','executions':61,'AI':41,'Business':20,
        'failures':0,'errors':0,'skipped':0,'application_module_overrides':0,
        'receipts':[m.reference(OUT/('installed-tests-'+name+'.json')) for name,_,_ in groups]})

ORACLE=r'''
import json
from sqlalchemy import text
from app.core.database import engine
with engine.connect() as db:
 db.execute(text('SET TRANSACTION READ ONLY'))
 assert db.scalar(text('SELECT current_database()'))=='lumiere_test_original_data'
 assert db.scalar(text('SELECT version_num FROM alembic_version'))=='20261203_0020'
 rows=[dict(r._mapping) for r in db.execute(text('SELECT id,name,sale_price::text AS price_vnd,stock,is_visible FROM products ORDER BY id'))]
 assert len(rows)==500 and sum(r['is_visible'] for r in rows)==499 and [r['id'] for r in rows if not r['is_visible']]==[1]
 print(json.dumps({'catalog':rows,'read_only':True,'at':db.scalar(text('SELECT clock_timestamp()')).isoformat()}))
'''

def get(anchor):
    started=time.monotonic()
    path='/ai/recommendations/v2?customer_id=GUEST&product_id='+str(anchor)+'&number=4'
    try:
        with urllib.request.urlopen('http://127.0.0.1:18080'+path,timeout=15) as response:
            return {'status':response.status,'request_id':response.headers.get('x-request-id'),'body':json.load(response),'seconds':time.monotonic()-started}
    except urllib.error.HTTPError as response:
        with response:return {'status':response.code,'request_id':response.headers.get('x-request-id'),'body':json.load(response),'seconds':time.monotonic()-started}

def metrics():return old_accept.metrics()
def logs(since):return old_accept.logs(since)

def workload():
    m.check('installed_tests','PASS',m.read(OUT/'installed-tests-summary.json')['status'])
    m.check('single_workload_attempt',False,(OUT/'workload-started.json').exists())
    declaration=m.read(OUT/'workload-declaration.json')
    m.check('planned_requests',32,declaration['planned_recommendation_GETs'])
    m.artifacts();m.states(('Business','AI'));m.verify_sources(('Business','AI'))
    # Exactly one fresh authoritative oracle; data-seal comparison after sampling
    # establishes no intervening product mutation without extra catalog HTTP GETs.
    oracle=d.audit.probe(d.B,ORACLE);m.save('authoritative-oracle.json',oracle)
    live={r['id']:r for r in oracle['catalog'] if r['is_visible']}
    before=metrics();resources_before=m.previous.p.prior.resources()
    started=d.stamp();m.save('workload-started.json',{'at':started,'planned':32,'max_concurrency':2,'client_timeout':15,'no_retries':True})
    stop=threading.Event();lock=threading.Lock();records=[];phases=[];inflight=0;peak=0;signals={}
    schedule=[{'cohort':cohort,'phase':phase,'anchor':anchor} for cohort in ('comparable','lifecycle_repeat')
              for phase in ('sequential','concurrency2') for anchor in declaration['anchors']]
    def request(item):
        nonlocal inflight,peak
        row={**item,'started_at':d.stamp(),'attempted':True}
        with lock:inflight+=1;peak=max(peak,inflight)
        try:
            result=get(item['anchor']);row.update(result)
            if result['status']!=200:
                row['correctness']='FAIL_CLOSED' if 'data' not in result['body'] else 'UNEXPECTED_DATA_ON_ERROR';stop.set()
            else:
                body=result['body'];items=body['data'];ids=[r['ProductID'] for r in items]
                assert body['status']=='ok' and body['personalized'] is False and body['success'] is True
                assert len(ids)==len(set(ids))==4 and item['anchor'] not in ids and 1 not in ids
                for value in items:
                    expected=live[value['ProductID']]
                    assert value['Stock']==expected['stock']>0 and expected['is_visible']
                    assert Decimal(value['SalePrice'])==Decimal(expected['price_vnd'])
                    assert value['ProductName']==expected['name'] and value['verified_source']=='business_api'
                row.update(correctness='PASS',checked_items=4)
        except Exception as error:
            row.update(runner_error_type=type(error).__name__,correctness='RUNNER_OR_CORRECTNESS_FAILURE');stop.set()
        finally:
            row['finished_at']=d.stamp()
            with lock:
                inflight-=1;records.append(row)
                with (OUT/'serving-observations.jsonl').open('a',encoding='utf-8') as stream:stream.write(json.dumps(row,ensure_ascii=False)+'\n')
            print(json.dumps({k:row.get(k) for k in ('cohort','phase','anchor','status','request_id','seconds','correctness')}),flush=True)
    telemetry=m.previous.p.TELEMETRY.replace('range(40)','range(120)')
    pgtelemetry=m.previous.p.PG_TELEMETRY.replace('range(40)','range(120)')
    with ThreadPoolExecutor(max_workers=3) as monitors:
        futures={role:monitors.submit(d.audit.probe,d.audit.IDENTITIES[role],telemetry) for role in ('AI','Business')}
        futures['PG_readonly']=monitors.submit(d.audit.probe,d.B,pgtelemetry)
        for cohort in ('comparable','lifecycle_repeat'):
            if stop.is_set():break
            for phase,concurrency in (('sequential',1),('concurrency2',2)):
                if stop.is_set():break
                with ThreadPoolExecutor(max_workers=concurrency) as pool:
                    items=[s for s in schedule if s['cohort']==cohort and s['phase']==phase]
                    for offset in range(0,8,concurrency):
                        if stop.is_set():break
                        running=[pool.submit(request,item) for item in items[offset:offset+concurrency]]
                        for future in running:future.result()
                        capture=logs(started)
                        (OUT/'trace-latest.json').write_text(json.dumps(capture,ensure_ascii=False),encoding='utf-8')
                        if any(value['unknown_trace_keys'] or value['max_message_bytes']>2048 for value in capture.values()):stop.set()
                        if d.contained()!=m.read(OUT/'preflight.json')['containment']:stop.set()
                phases.append({'label':cohort+'/'+phase,'cohort':cohort,'phase':phase,
                    'records':[r for r in records if r['cohort']==cohort and r['phase']==phase],
                    'metrics_after':metrics()})
            if cohort=='comparable' and not stop.is_set():
                gap_started=time.monotonic();gap_at=d.stamp();print(json.dumps({'observation_gap':'START','seconds':30}),flush=True)
                # Exactly30seconds, no recommendation GET during the gap.
                while time.monotonic()-gap_started<30:time.sleep(min(.5,30-(time.monotonic()-gap_started)))
                m.save('observation-gap.json',{'started_at':gap_at,'finished_at':d.stamp(),'seconds':time.monotonic()-gap_started,'recommendation_GETs':0})
                print(json.dumps({'observation_gap':'COMPLETE'}),flush=True)
        for role,future in futures.items():
            try:signals[role]=future.result()
            except Exception as error:signals[role]={'telemetry_error_type':type(error).__name__}
    attempted={(r['cohort'],r['phase'],r['anchor']) for r in records}
    cancelled=[{**s,'attempted':False} for s in schedule if (s['cohort'],s['phase'],s['anchor']) not in attempted]
    result={'at':d.stamp(),'started_at':started,'planned':32,'attempted':len(records),'completed':sum('status' in r for r in records),
        'cancelled':cancelled,'in_flight':inflight,'peak_in_flight':peak,'records':records,'phases':phases,
        'signals':signals,'logs':logs(started),'metrics_before':before,'metrics_after':metrics(),
        'resources_before':resources_before,'resources_after':m.previous.p.prior.resources(),'stop_triggered':stop.is_set(),
        'metric_snapshots_per_service':len(phases)+2,'no_retries':True,'oracle':m.reference(OUT/'authoritative-oracle.json')}
    m.save('serving-workload.json',result)
    print(json.dumps({k:result[k] for k in ('planned','attempted','completed','in_flight','peak_in_flight','stop_triggered','metric_snapshots_per_service')}),flush=True)

def final():
    result={'at':d.stamp(),'states':m.states(('Business','AI')),'sources':m.verify_sources(('Business','AI')),
        'networks':m.previous.networks(),**m.safety(),'indexes':m.index_reads()}
    before=m.read(OUT/'preflight.json');m.check('networks_final',before['networks'],result['networks'])
    m.save('final-readonly.json',result)
    print(json.dumps({'final_protection':'PASS','tables':len(result['data']['seals']),'sessions':result['data']['seals']['user_sessions']['rows']}))

if __name__=='__main__':{'regressions':regressions,'workload':workload,'final':final}[sys.argv[1]]()
