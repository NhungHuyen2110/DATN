"""Prepared retry runner. Requires NEW explicit approval of the new proposal hash.

Historical Prompt11C receipt is integrity evidence only. Nothing runs on import.
All output goes to a new, single-use directory; original failure stays immutable.
"""
import argparse
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import re
import statistics
import subprocess
import time
from unittest.mock import patch

import deploy_atelier_prompt11 as old
import accept_atelier_prompt11 as acceptance
import atelier_prompt11_readiness as policy

ROOT=old.ROOT
PROPOSAL=ROOT/'docs/ATELIER_PROMPT11_RETRY_PROPOSAL.json'
OUT=ROOT/'.local-tmp/atelier-prompt11/retry-deployment'
EVIDENCE=ROOT/'.local-tmp/atelier-prompt11/readiness-retry'

def reference(path):
    p=Path(path);b=p.read_bytes()
    return {'path':p.relative_to(ROOT).as_posix(),'bytes':len(b),'sha256':hashlib.sha256(b).hexdigest()}

def validate_references(proposal):
    for ref in proposal['execution_references']:
        if reference(ROOT/ref['path'])!=ref:raise AssertionError('Artifact drift: '+ref['path'])

def authorize(approval,expected_hash):
    observed=reference(PROPOSAL)
    if expected_hash!=observed['sha256']:raise AssertionError('New proposal hash mismatch')
    text=Path(approval).read_text(encoding='utf-8-sig')
    if expected_hash not in text or not re.search(r'approve|phê duyệt|đồng ý',text,re.I):
        raise AssertionError('NEW explicit approval of this exact retry proposal required')
    proposal=old.read(PROPOSAL);validate_references(proposal)
    return proposal,{'at':old.d.stamp(),'new_proposal':observed,'approval_attachment_sha256':hashlib.sha256(Path(approval).read_bytes()).hexdigest(),
        'actor':'Authenticated operator approval supplied in subsequent conversation; no invented display name or independent signature time'}

def docker(args,payload=None,timeout=10):
    result=subprocess.run(['docker',*args],input=payload,capture_output=True,timeout=timeout)
    if result.returncode:raise RuntimeError('Bounded Docker operation failed: '+args[0])
    return result.stdout

def child(role,code,timeout):
    prefix="import sys;sys.path[:0]=['/srv','/srv/backend','/srv/AI']\n"
    raw=docker(['exec','-i',old.d.audit.IDENTITIES[role],'python','-B','-'],(prefix+code).encode(),timeout)
    return json.loads(raw.splitlines()[-1])

RESOURCE_CODE=r'''
import json,time
from pathlib import Path
paths={'cpu':'/sys/fs/cgroup/cpu.stat','memory':'/sys/fs/cgroup/memory.current','memory_max':'/sys/fs/cgroup/memory.max',
 'memory_events':'/sys/fs/cgroup/memory.events','pids':'/sys/fs/cgroup/pids.current','pids_max':'/sys/fs/cgroup/pids.max',
 'pid1_status':'/proc/1/status','pid1_sched':'/proc/1/schedstat','network':'/proc/1/net/dev','cpu_pressure':'/proc/pressure/cpu'}
r={'at':time.time()}
for key,path in paths.items():
 p=Path(path);r[key]=p.read_text()[:8192] if p.exists() else None
print(json.dumps(r))
'''

DEPENDENCIES_CODE=r'''
import json
from neo4j import Query,READ_ACCESS
from jewelry_agents import retrieval as r
from shared.verified_attributes import CATALOG_OWNER
from qdrant_client import QdrantClient
# These are separate, read-only dependency connections. No get_dense_services(),
# embedding model, inference, graph expansion, retry or provider call.
c=QdrantClient(url=r.QDRANT_URL,timeout=3)
try:
 info=c.get_collection(r.QDRANT_COLLECTION)
 vector=info.points_count==500 and info.config.params.vectors.size==384 and info.config.params.vectors.distance.value=='Cosine'
finally:c.close()
driver=r.get_graph_driver()
try:
 with driver.session(default_access_mode=READ_ACCESS) as s:
  count=s.run(Query('MATCH(p:Product) WHERE p.projection_owner=$owner RETURN count(p) AS n',timeout=3),owner=CATALOG_OWNER).single()['n']
finally:driver.close()
print(json.dumps({'PASS':vector and count==500,'vector':bool(vector),'graph_products':count,'model_load':False,'read_only':True}))
'''

def health(role,timeout):
    value=json.loads(docker(['inspect',old.d.audit.IDENTITIES[role]],timeout=timeout))[0]
    state=value['State']
    # Never retain Config.Env, healthcheck Output, credentials or raw payloads.
    return {'running':state['Running'],'OOMKilled':state['OOMKilled'],'restart_count':value['RestartCount'],
        'health':state.get('Health',{}).get('Status'),
        'checks':[{k:v for k,v in r.items() if k!='Output'} for r in state.get('Health',{}).get('Log',[])]}

def startup_logs(since,timeout=5):
    output={};deadline=time.monotonic()+timeout
    allowed=acceptance.old_accept.TRACE_FIELDS
    for role in ('AI','Business'):
        remaining=deadline-time.monotonic()
        if remaining<=0:raise TimeoutError('Log capture deadline')
        r=subprocess.run(['docker','logs','--timestamps','--since',since,'--tail','10000',old.d.audit.IDENTITIES[role]],capture_output=True,timeout=remaining,check=True)
        rows=[];milestones=[]
        for line in (r.stdout+r.stderr).decode(errors='replace').splitlines():
            m=re.search(r'^(\S+) .*?(Semantic startup stage=[a-z_]+ elapsed=[0-9.]+|Optional model warmup: [A-Za-z]+|Optional graph startup: [A-Za-z]+)',line)
            if m:milestones.append({'at':m[1],'message':m[2]})
            at=line.split()[0] if line.split() else None
            try:value=json.loads(line[line.index('{'):])
            except (ValueError,TypeError):continue
            if value.get('event') in acceptance.old_accept.TRACE_EVENTS:
                rows.append({'at':at,**{k:v for k,v in value.items() if k in allowed}})
            elif value.get('event')=='retrieval_source_failure':
                rows.append({'at':at,**{k:v for k,v in value.items() if k in ('event','request_id','source','error_type','reason','duration_seconds')}})
        output[role]={'events':rows,'milestones':milestones,'tail_limit':10000,'both_streams':True,'raw_retained':False}
    return output

def http_probe(role,kind,budget,outer_budget):
    if role not in ('AI','Business') or kind not in ('semantic','full'):raise ValueError('Readiness scope')
    if kind=='semantic' and role!='AI':raise ValueError('Semantic PID1 is AI only')
    path='/health/semantic' if kind=='semantic' else '/health/ready';port=8000 if role=='AI' else 8001
    code='url='+repr('http://127.0.0.1:'+str(port)+path)+'\nbudget='+repr(budget)+r'''
import json,httpx,uuid,time
request_id=str(uuid.uuid4());start=time.monotonic()
try:
 with httpx.Client(trust_env=False,timeout=budget) as c:
  r=c.get(url,headers={'X-Request-ID':request_id})
  print(json.dumps({'HTTP':r.status_code,'body':r.json(),'request_id':r.headers.get('x-request-id'),'sent_request_id':request_id,'seconds':time.monotonic()-start}))
except Exception as error:print(json.dumps({'error_type':type(error).__name__,'sent_request_id':request_id,'seconds':time.monotonic()-start}))
'''
    return child(role,code,min(budget+2,outer_budget))

def catalog_admission(logs,now):
    events=logs['AI']['events'];calls=[r for r in events if r.get('event')=='catalog_call']
    if not calls:return {'available':True,'busy':False,'cooldown_seconds':0,'basis':'No catalog call since this start; Docker liveness does not retrieve catalog'}
    latest=max(calls,key=lambda x:x['at'])
    if latest.get('outcome')=='ok':return {'available':True,'busy':False,'cooldown_seconds':0,'basis':'Latest observed catalog call completed'}
    stamp=datetime.fromisoformat(latest['at'].replace('Z','+00:00')).timestamp()
    remaining=max(0,stamp+float(latest.get('cooldown_seconds',10))+1-now)
    drained=not latest.get('busy',False) or any(r.get('event')=='catalog_snapshot' and r.get('parent_id')==latest.get('parent_id') and r.get('phase')==latest.get('phase') for r in events)
    return {'available':drained and remaining==0,'busy':not drained,'cooldown_seconds':remaining,'basis':'Observed error, matching worker snapshot completion and cooldown+1s; no gate reset'}

def readiness(role,rollback=False):
    since=START_TIMES.get((role,rollback),old.d.stamp());initial=None
    expected_restarts=old.read(OUT/'preflight.json')['health'][role]['restart_count']
    def probe(kind,budget):
        if kind=='dependencies':return child(role,DEPENDENCIES_CODE,budget)
        return http_probe(role,kind,budget,remaining())
    started=time.monotonic();wall=180 if role=='AI' else 60
    def remaining():return max(.001,wall-(time.monotonic()-started))
    def context(budget):
        nonlocal initial
        h=health(role,min(3,remaining()))
        resources=child(role,RESOURCE_CODE,min(3,remaining()))
        if initial is None:initial=resources
        logs=startup_logs(since,min(3,remaining())) if role=='AI' else {'AI':{'events':[]}}
        gate=catalog_admission(logs,time.time())
        fatal=None
        def oom(v):
            return int(next((x.split()[1] for x in (v.get('memory_events') or '').splitlines() if x.startswith('oom_kill ')),'0'))
        if h['OOMKilled'] or oom(resources)>oom(initial):fatal='oom_kill'
        if not h['running'] or h['restart_count']!=expected_restarts:fatal='unexpected_stop_or_restart'
        if h['health']=='unhealthy':fatal='docker_unhealthy'
        if int(resources.get('pids') or 0)>2048:fatal='maintenance_thread_process_safety_bound'
        return {'healthy':h['health']=='healthy','health':h,'resources':resources,'catalog':gate,'fatal':fatal,
                'milestones':logs.get('AI',{}).get('milestones',[])}
    def emit(row):
        with (OUT/('startup-'+role+('-rollback' if rollback else '')+'.jsonl')).open('a',encoding='utf-8') as f:f.write(json.dumps(row)+'\n')
        print(json.dumps({'startup':role,'rollback':rollback,'slot':row['slot'],'seconds':round(row['seconds'],3),'phase':row['phase']}),flush=True)
    value=policy.observe(role,probe,context,emit=emit,start=started)
    old.save('readiness-'+role+('-rollback' if rollback else '')+'.json',value)
    try:old.save('startup-traces-'+role+('-rollback' if rollback else '')+'.json',startup_logs(since))
    except Exception as error:old.save('startup-trace-error-'+role+('-rollback' if rollback else '')+'.json',{'error_type':type(error).__name__})
    if value['status']!='PASS':raise AssertionError('Bounded startup: '+value['reason'])
    old.event('ready',role=role,rollback=rollback,seconds=value['seconds'],full_probes=value['full_probes'])

def baseline_states(changed=(),before=None):
    return ORIGINAL_STATES(changed,before or old.read(OUT/'preflight.json')['states'])

ORIGINAL_STATES=old.states
ORIGINAL_OP=old.op
START_TIMES={}

def operation(role,action,rollback=False):
    if action=='start':START_TIMES[(role,rollback)]=old.d.stamp()
    return ORIGINAL_OP(role,action,rollback)

def preflight(proposal,receipt):
    if OUT.exists():raise AssertionError('Single retry directory already exists; no second attempt')
    # All checks complete before creation of the mutation marker or lifecycle operations.
    states=ORIGINAL_STATES(before=old.read(ROOT/proposal['effective_baseline']['path'])['states'])
    sources=old.verify_sources();protection=old.safety();indexes=old.index_reads();nets=old.previous.networks()
    old.save('approval-receipt.json',receipt)
    health_before={role:health(role,3) for role in ('AI','Business')}
    old.save('preflight.json',{'at':old.d.stamp(),'states':states,'sources':sources,**protection,'indexes':indexes,'networks':nets,'health':health_before,
        'helper_sha256':old.sha(Path(old.__file__).read_bytes()),'new_runner':reference(__file__)})
    old.save('workload-declaration.json',{'at':old.d.stamp(),**proposal['actual_serving_validation_plan'],'executed':False})

def deployment():
    before=old.read(OUT/'preflight.json');old.states(before=before['states']);old.verify_sources()
    old.save('mutation-started.json',{'at':old.d.stamp(),'proposal':reference(PROPOSAL)})
    changed=[]
    try:
        for role in ('Business','AI'):
            changed.append(role);old.op(role,'stop')
            if old.d.old.inspect(old.d.audit.IDENTITIES[role])['State']['Running']:raise AssertionError('Stop failed')
            old.transport(role,'source')
            row=next(r for r in old.read(old.PROPOSAL)['files'] if r['role']==role)
            old.check('exact_source_metadata',{'sha256':row['sha256'],'metadata':row['metadata']},old.previous.actual(role,row['destination']))
            old.save('installed-'+role+'-while-stopped.json',{'at':old.d.stamp(),'file':row,'stopped':True})
            old.op(role,'start');readiness(role)
        old.save('deployment-result.json',{'at':old.d.stamp(),'status':'PASS_EXACT_A_C_DEPLOYMENT','states':old.states(changed,before['states']),
            'sources':old.verify_sources(changed),'networks':old.previous.networks()})
        old.save('installed-runtime-protection.json',{'at':old.d.stamp(),**old.safety()})
        acceptance.regressions();acceptance.workload()
        value=old.read(OUT/'serving-workload.json')
        if value['stop_triggered'] or value['completed']!=32 or any(r.get('correctness')!='PASS' for r in value['records']):
            raise AssertionError('Serving acceptance failed; paired return to baseline, without attributing regression')
        assessment=assess_episode(value);old.save('serving-acceptance-checks.json',assessment)
        if not assessment['PASS']:raise AssertionError('Incomplete trace/resource acceptance evidence')
        old.save('serving-timing-analysis.json',timing_analysis(value))
        acceptance.final()
        old.save('episode-result.json',{'status':'BOUNDED_EPISODE_COMPLETE_OPERATOR_ITEM2_DECISION_REQUIRED','at':old.d.stamp(),'production_ready':False})
    except Exception as error:
        old.save('failure.json',{'at':old.d.stamp(),'error_type':type(error).__name__,'no_retry':True,'changed':changed})
        failures=[]
        for role in reversed(changed):
            try:old.rollback(role,'Paired return to baseline after failed bounded retry; no causal regression inference')
            except Exception as rollback_error:failures.append({'role':role,'error_type':type(rollback_error).__name__})
        old.save('post-failure-readonly.json',post_failure_checks(before,changed,failures))
        raise

def post_failure_checks(before,changed,failures):
    # A rollback readiness/source check can itself fail. Retain independent
    # protection observations and exact errors instead of losing the whole report.
    result={'at':old.d.stamp(),'rollback_errors':failures,'no_retry':True}
    readers={'states':lambda:old.states(changed,before['states']),'sources':old.verify_sources,
             'protection':old.safety,'indexes':old.index_reads}
    for name,reader in readers.items():
        try:result[name]=reader()
        except Exception as error:result[name]={'status':'FAIL','error_type':type(error).__name__}
    result['status']='ROLLBACK_VERIFICATION_INCOMPLETE_STOP' if failures or any(isinstance(result[k],dict) and result[k].get('status')=='FAIL' for k in readers) else 'BASELINE_RESTORED_VERIFIED_STOP'
    return result

def extended_probe(container,code):
    # Fix historical telemetry120*0.5s under a50s subprocess timeout.
    # Every child remains finite; only approved two telemetry snippets use75s.
    telemetry=[old.previous.p.TELEMETRY.replace('range(40)','range(120)'),old.previous.p.PG_TELEMETRY.replace('range(40)','range(120)')]
    role=next(k for k,v in old.d.audit.IDENTITIES.items() if v==container)
    return child(role,code,75 if code in telemetry else 50)

def assess_episode(value):
    logs=value['logs'];a=logs['AI']['events'];b=logs['Business']['events']
    calls=[e for e in a if e.get('event')=='catalog_call'];pages=[e for e in a if e.get('event')=='catalog_page']
    business=[e for e in b if e.get('event')=='catalog_business']
    ids=[r.get('request_id') for r in value['records']]
    checks={'all32_unique_request_ids':len(ids)==len(set(ids))==32 and all(ids),
        'initial_final_exactly_once_per_request':len(calls)==64 and all(sum(e.get('parent_id')==pid and e.get('phase')==phase and e.get('outcome')=='ok' for e in calls)==1 for pid in ids for phase in ('initial','final')),
        'all_catalog_pages_current_HTTP200':bool(pages) and all(e.get('http_status')==200 and e.get('outcome')=='ok' for e in pages),
        'child_id_one_to_one_business':len(pages)==len(business) and len({e['child_id'] for e in pages})==len(pages) and {tuple(e.get(k) for k in ('child_id','read_id','parent_id','phase','page')) for e in pages}=={tuple(e.get(k) for k in ('child_id','read_id','parent_id','phase','page')) for e in business},
        'no_source_failures':not any(v.get('source_failures') for v in logs.values()),
        'bounded_trace_contract':all(not v['unknown_trace_keys'] and v['max_message_bytes']<=2048 for v in logs.values()),
        'all_three_resource_monitors_completed':set(value['signals'])=={'AI','Business','PG_readonly'} and all(len(v.get('samples',[]))==120 for v in value['signals'].values()),
        'six_metric_snapshots_per_service':value['metric_snapshots_per_service']==6,
        'no_forbidden_metric_labels':all(not v.get('forbidden_id_labels') for k in ('metrics_before','metrics_after') for v in value[k].values()),
        'no_telemetry_error':not any('telemetry_error_type' in v for v in value['signals'].values())}
    return {'PASS':all(checks.values()),'checks':checks,'no_follower_read_mapping_invented':True}

def timing_analysis(value):
    def summary(values):
        v=sorted(x for x in values if isinstance(x,(int,float)))
        if not v:return {'n':0}
        return {'n':len(v),'min':v[0],'median':statistics.median(v),'p95_nearest_rank':v[max(0,__import__('math').ceil(.95*len(v))-1)],'max':v[-1]}
    old_value=old.read(ROOT/'.local-tmp/atelier-prompt10/deployment/serving-workload.json')
    prior=[r for p in old_value['phases'] for r in p['records']]
    cohorts={name:summary([r.get('seconds') for r in value['records'] if r['cohort']==name]) for name in ('comparable','lifecycle_repeat')}
    a=value['logs']['AI']['events'];b=value['logs']['Business']['events']
    pages=[r for r in a if r.get('event')=='catalog_page'];business=[r for r in b if r.get('event')=='catalog_business']
    stages={key:summary([r.get(key) for r in pages]) for key in ('seconds','queue_seconds','get_seconds','decode_seconds')}
    stages['Business_entry_to_headers']=summary([r.get('entry_to_headers_seconds') for r in business])
    for key in ('connection_acquire','count_query','page_query','public_dto'):
        stages['Business_'+key]=summary([r.get('stages',{}).get(key) for r in business])
    anchors={str(anchor):{'retry_comparable':summary([r.get('seconds') for r in value['records'] if r['cohort']=='comparable' and r['anchor']==anchor]),
        'Prompt10':summary([r.get('seconds') for r in prior if r['anchor']==anchor])} for anchor in (2,33,11,12,3,7,4,6)}
    return {'cohorts':cohorts,'pooled':summary([r.get('seconds') for r in value['records']]),'per_anchor':anchors,'stage_distributions':stages,
        'causal_limit':'Spans do not separate transport from CPU/GIL/scheduling; finite local sample is not a production SLA or risk acceptance.'}

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--approval',required=True);parser.add_argument('--proposal-sha256',required=True)
    args=parser.parse_args();proposal,receipt=authorize(args.approval,args.proposal_sha256)
    with patch.object(old,'OUT',OUT),patch.object(acceptance,'OUT',OUT),patch.object(old,'states',baseline_states),patch.object(old,'readiness',readiness),patch.object(old,'op',operation),patch.object(old.d.audit,'probe',extended_probe):
        preflight(proposal,receipt);deployment()

if __name__=='__main__':main()
