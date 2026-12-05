"""Execute only the exact Prompt11C approval; durable budgets, no source rewriting."""
import ast
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import time
from unittest.mock import patch

import deploy_atelier_prompt10 as previous
import seal_atelier_prompt11 as sealed

d=previous.d
ROOT=previous.ROOT
OUT=ROOT/'.local-tmp/atelier-prompt11/deployment'
PROPOSAL=ROOT/'docs/ATELIER_PROMPT11_DEPLOYMENT_PROPOSAL.json'
APPROVAL=Path('C:/Users/ADMIN/.codex/attachments/ec72d450-db4f-4997-a481-cfaa3b03b700/Pasted text.txt')
EXPECTED_PROPOSAL=(37155,'3275db672e30626a0a60fc7a99587d02234c39f0810ea7c00a8e84b44f84d078')
EXPECTED_MANIFEST=(4761,'c47fdb17aecbbb9a257e3a06a23e19a93207abbc65de072a41dece9c64ff8e0e')
safe_docker=previous.safe_docker
sha=previous.sha
read=previous.read

def save(name,value):
    OUT.mkdir(parents=True,exist_ok=True)
    with (OUT/name).open('x',encoding='utf-8') as stream:json.dump(value,stream,ensure_ascii=False,indent=2)

def event(stage,**value):
    OUT.mkdir(parents=True,exist_ok=True)
    row={'at':d.stamp(),'stage':stage,**value}
    with (OUT/'events.jsonl').open('a',encoding='utf-8') as stream:stream.write(json.dumps(row,ensure_ascii=False)+'\n')
    print(json.dumps(row),flush=True)

def check(name,expected,actual):
    if expected!=actual:
        event('check_failed',check=name,expected=expected,actual=actual)
        raise AssertionError(name)

def reference(path):
    path=Path(path);body=path.read_bytes()
    return {'path':path.relative_to(ROOT).as_posix(),'sha256':sha(body),'bytes':len(body)}

def artifacts():
    body=PROPOSAL.read_bytes()
    check('exact_proposal',EXPECTED_PROPOSAL,(len(body),sha(body)))
    proposal=read(PROPOSAL);approval=APPROVAL.read_text(encoding='utf-8-sig')
    manifest_path=ROOT/proposal['manifest']['path'];manifest_body=manifest_path.read_bytes()
    check('exact_manifest',EXPECTED_MANIFEST,(len(manifest_body),sha(manifest_body)))
    check('approval_proposal',True,EXPECTED_PROPOSAL[1] in approval)
    check('approval_manifest',True,EXPECTED_MANIFEST[1] in approval)
    manifest=read(manifest_path)
    check('files',manifest['files'],proposal['files'])
    check('archives',manifest['archives'],proposal['archives'])
    refs=[proposal['manifest'],*proposal['archives'],proposal['effective_baseline'],proposal['transport']['generic_helper'],
        proposal['installed_source_regressions']['AI_selection_receipt'],
        *proposal['installed_source_regressions']['Business_selection_receipts'],
        proposal['installed_source_regressions']['isolated_PG_evidence'],
        proposal['installed_source_regressions']['isolated_real_HTTP_timeout_evidence']]
    for ref in refs:
        raw=(ROOT/ref['path']).read_bytes()
        check('artifact.'+ref['path'],(ref['bytes'],ref['sha256']),(len(raw),sha(raw)))
    for ref in proposal['archives']:
        check('approval_archive',True,ref['sha256'] in approval and str(ref['bytes']) in approval)
        sealed.validate_archive((ROOT/ref['path']).read_bytes(),[r for r in proposal['files'] if r['role']==ref['role']],ref['kind'])
    for row in proposal['files']:
        check('target_approval',True,proposal['targets'][row['role']]['container_id'] in approval)
        check('source_approval',True,row['sha256'] in approval and row['pre_sha256'] in approval)
        check('tested_candidate',row['sha256'],sha((ROOT/row['candidate_path']).read_bytes()))
    inherited=read(ROOT/'.local-tmp/atelier-prompt11/b/sealed-validation.json')
    check('inherited_mock_transport','PASS',inherited['status'])
    check('inherited_transport_helper',inherited['generic_transport']['sha256'],sha(Path(safe_docker.__file__).read_bytes()))
    return proposal,refs

def expectations(changed=()):
    proposal=read(PROPOSAL)
    rows={(r['role'],r['destination']):{'role':r['role'],'destination':r['destination'],'sha256':r['sha256'],
          'metadata':r['observed']['metadata']} for r in proposal['effective_overlap']['complete_merged_expectations']}
    for row in proposal['files']:
        rows[(row['role'],row['destination'])]={'role':row['role'],'destination':row['destination'],
            'sha256':row['sha256'] if row['role'] in changed else row['pre_sha256'],'metadata':row['metadata']}
    check('effective_destinations',19,len(rows))
    return list(rows.values())

def verify_sources(changed=()):
    result=[]
    for row in expectations(changed):
        actual=previous.actual(row['role'],row['destination'])
        check('source.'+row['role']+row['destination'],{'sha256':row['sha256'],'metadata':row['metadata']},actual)
        result.append({**row,'observed':actual})
    return result

def states(changed=(),before=None):
    baseline=before or read(ROOT/'.local-tmp/atelier-prompt11/b/effective-baseline.json')['states']
    actual=d.states()
    for role,value in actual.items():
        fields=[k for k in value if k!='started_at' or role not in changed]
        check('state.'+role,{k:baseline[role][k] for k in fields},{k:value[k] for k in fields})
    return actual

def index_reads():
    tree=ast.parse((ROOT/'scripts/investigate_atelier_prompt10.py').read_text(encoding='utf-8'))
    function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='final_readonly')
    code=next(n.value for n in ast.walk(function) if isinstance(n,ast.Constant) and isinstance(n.value,str) and 'from neo4j import Query,READ_ACCESS' in n.value)
    result=d.audit.probe(d.audit.IDENTITIES['AI'],code)
    check('Neo4j_products',500,len(result['graph']['ids']));check('Neo4j_edges',2500,result['graph']['relationships'])
    check('Qdrant_ids',500,len(result['vector']['ids']));check('Qdrant_dimension',384,result['vector']['dimension'])
    check('Qdrant_distance','Cosine',result['vector']['distance'])
    return result

def safety(diagnostics=True):
    # Accepted Prompt10 data/config/source snapshot, never a synthetic fixture oracle.
    baseline=read(ROOT/'.local-tmp/atelier-prompt10/deployment/final-readonly.json')
    data=d.audit.probe(d.B,d.old.DATA)
    check('all36_data_seals',baseline['data']['seals'],data['seals'])
    check('designs',baseline['data']['designs'],data['designs'])
    assets=d.audit.probe(d.B,d.ASSETS)
    check('assets',baseline['assets'],assets)
    containment=d.contained();check('containment',baseline['containment'],containment)
    value={'data':data,'assets':assets,'containment':containment}
    if diagnostics:
        loaded={role:d.audit.diagnostic(role) for role in ('Business','AI')}
        for role,item in loaded.items():
            check('PID1.'+role,1,item['pid'])
            check('declared_parity.'+role,True,all(r['loaded_parity'] for r in item['loaded_sources']))
            check('flags.'+role,baseline['loaded'][role]['flags'],item['flags'])
        check('recovery','ok',loaded['Business']['recovery_state']['status'])
        value['loaded']=loaded
    return value

def transport(role,kind,route=None):
    proposal,_=artifacts()
    check('role',True,role in ('Business','AI'));check('kind',True,kind in ('source','rollback'))
    expected=proposal['transport']['paths'][role]
    check('full_target_bound',True,proposal['targets'][role]['container_id'] in expected)
    check('route',expected,route or expected)
    item=next(r for r in proposal['archives'] if r['role']==role and r['kind']==kind)
    raw=(ROOT/item['path']).read_bytes()
    check('exact_PUT_bytes',(item['bytes'],item['sha256']),(len(raw),sha(raw)))
    return safe_docker.api('PUT',expected,raw,binary_tar=True)

def adapter_check():
    # Inherit sealed partial-write/metadata/bound tests; test only this new role/route binding.
    proposal,_=artifacts();cases=[]
    with patch.object(safe_docker,'api',return_value=None) as api:
        for role in ('Business','AI'):
            for kind in ('source','rollback'):
                transport(role,kind)
                args=api.call_args
                item=next(r for r in proposal['archives'] if r['role']==role and r['kind']==kind)
                check('binding',('PUT',proposal['transport']['paths'][role],(ROOT/item['path']).read_bytes()),args.args)
                check('binary_tar',{'binary_tar':True},args.kwargs)
                cases.append(role+':'+kind)
        for role,kind,route in [('Frontend','source',None),('AI','other',None),('Business','source',proposal['transport']['paths']['AI'])]:
            count=api.call_count
            try:transport(role,kind,route)
            except AssertionError:pass
            else:raise AssertionError('Invalid transport accepted')
            check('rejected_before_API',count,api.call_count)
    return {'status':'PASS','new_exact_bindings':cases,'invalid_scope_rejected':3,'actual_PUTs':0,
        'inherited_mock_receipt':reference(ROOT/'.local-tmp/atelier-prompt11/b/sealed-validation.json')}

def preflight():
    check('no_prior_attempt',False,(OUT/'mutation-started.json').exists())
    proposal,refs=artifacts()
    checkpoint=read(ROOT/'docs/ATELIER_PROMPT11_RESULT.json')
    check('input_checkpoint','2026-12-04T13:51:04.529742+07:00',checkpoint['at'])
    retained=OUT/'docs-before';retained.mkdir(parents=True,exist_ok=False)
    for name in ('ATELIER_PROMPT11_RESULT.json','ATELIER_SCOPE_A_ACCEPTANCE_MATRIX.json','ATELIER_KNOWN_ISSUES.md','ATELIER_OPERATOR_DECISIONS.md'):
        (retained/name).write_bytes((ROOT/'docs'/name).read_bytes())
    adapter=adapter_check()
    state=states();sources=verify_sources();protection=safety();indexes=index_reads();nets=previous.networks()
    log_config={role:d.old.inspect(d.audit.IDENTITIES[role])['HostConfig'].get('LogConfig') for role in ('AI','Business')}
    expected_logs=read(ROOT/'.local-tmp/atelier-prompt10/deployment/supplemental-readonly-corrected.json')['log_config']
    check('log_rotation',expected_logs,log_config)
    save('approval-receipt.json',{'observed_at':d.stamp(),'actor':'Authenticated operator in current user message','display_name':None,
        'independently_signed_at':None,'approval_timestamp_basis':'Observed receipt only; no independent signed time supplied',
        'attachment_sha256':sha(APPROVAL.read_bytes()),'proposal':reference(PROPOSAL),'manifest':proposal['manifest'],'archives':proposal['archives'],
        'scope':'Exact2source files, Business+AI maintenance,61installed regressions,32GET once,maxconcurrency2,conditional source rollback only; no residual-risk/ScopeB/C/production/provider/payment approval.'})
    save('workload-declaration.json',{'at':d.stamp(),**proposal['actual_serving_validation_plan'],'executed':False})
    save('preflight.json',{'at':d.stamp(),'status':'PASS_EXACT_FRESH_PREFLIGHT','states':state,'sources':sources,**protection,
        'indexes':indexes,'networks':nets,'log_config':log_config,'artifacts':refs,'adapter':adapter,
        'helper_sha256':sha(Path(__file__).read_bytes()),'generic_transport_sha256':sha(Path(safe_docker.__file__).read_bytes())})
    event('preflight',status='PASS',effective_sources=len(sources),tables=len(protection['data']['seals']),sessions=protection['data']['seals']['user_sessions']['rows'])

def op(role,action,rollback=False):
    check('operation_role',True,role in ('Business','AI'));check('operation_action',True,action in ('stop','start'))
    path=OUT/'operations.jsonl';rows=[json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []
    check('one_operation_per_stage',0,sum(r['role']==role and r['action']==action and r['rollback']==rollback for r in rows))
    check('max_total',True,sum(r['action']==action for r in rows)<4)
    row={'at':d.stamp(),'role':role,'action':action,'rollback':rollback,'container':read(PROPOSAL)['targets'][role]['container_id']}
    with path.open('a',encoding='utf-8') as f:f.write(json.dumps(row)+'\n')
    event('lifecycle',**row)
    d.audit.docker(*(['stop','-t','25'] if action=='stop' else ['start']),row['container'])

def readiness(role,rollback=False):
    plan=read(PROPOSAL)['readiness_bound'][role];deadline=time.monotonic()+plan['wall_seconds'];rows=[]
    # The child performs all observations within the exact wall/call budget.
    code='plan='+repr(plan)+'\nport='+('8001' if role=='Business' else '8000')+'\n'+r'''
import json,httpx,time
rows=[];deadline=time.monotonic()+plan['wall_seconds']
with httpx.Client(trust_env=False,timeout=2) as client:
 for n in range(plan['max_ready_GETs']):
  if time.monotonic()>=deadline:break
  row={'attempt':n+1}
  try:
   ready=client.get('http://127.0.0.1:'+str(port)+'/health/ready',timeout=min(2,max(.001,deadline-time.monotonic())))
   row['ready_HTTP']=ready.status_code
   if ready.status_code==200 and port==8000 and time.monotonic()<deadline:
    semantic=client.get('http://127.0.0.1:8000/health/semantic',timeout=min(2,max(.001,deadline-time.monotonic())))
    row['semantic_HTTP']=semantic.status_code;row['semantic_ready']=semantic.json().get('ready') is True
  except Exception as error:row['error_type']=type(error).__name__
  rows.append(row)
  if row.get('ready_HTTP')==200 and (port==8001 or row.get('semantic_HTTP')==200 and row.get('semantic_ready')):break
  time.sleep(min(1,max(0,deadline-time.monotonic())))
print(json.dumps({'rows':rows,'within_deadline':time.monotonic()<=deadline,'seconds':plan['wall_seconds']-(deadline-time.monotonic())}))
'''
    result=d.audit.probe(d.audit.IDENTITIES[role],code)
    health=d.old.inspect(d.audit.IDENTITIES[role])['State'].get('Health',{}).get('Status')
    last=result['rows'][-1] if result['rows'] else {}
    remaining=max(0,deadline-time.monotonic())
    while health!='healthy' and remaining>0:
        time.sleep(min(1,remaining));health=d.old.inspect(d.audit.IDENTITIES[role])['State'].get('Health',{}).get('Status');remaining=max(0,deadline-time.monotonic())
    result.update(health=health,wall_with_health_seconds=plan['wall_seconds']-max(0,deadline-time.monotonic()))
    save('readiness-'+role+('-rollback' if rollback else '')+'.json',result)
    check('readiness_HTTP.'+role,200,last.get('ready_HTTP'));check('healthy.'+role,'healthy',health)
    if role=='AI':check('semantic_ready',True,last.get('semantic_ready'))
    check('readiness_wall.'+role,True,remaining>0)
    event('ready',role=role,attempts=len(result['rows']),health=health,seconds=round(result['wall_with_health_seconds'],3))

def rollback(role,reason):
    check('one_source_rollback',False,(OUT/('rollback-'+role+'-started.json')).exists())
    save('rollback-'+role+'-started.json',{'at':d.stamp(),'reason':reason})
    if d.old.inspect(d.audit.IDENTITIES[role])['State']['Running']:op(role,'stop',True)
    check('rollback_stopped',False,d.old.inspect(d.audit.IDENTITIES[role])['State']['Running'])
    transport(role,'rollback')
    row=next(r for r in read(PROPOSAL)['files'] if r['role']==role)
    check('rollback_exact',{'sha256':row['pre_sha256'],'metadata':row['metadata']},previous.actual(role,row['destination']))
    op(role,'start',True);readiness(role,True)
    save('rollback-'+role+'-result.json',{'at':d.stamp(),'status':'PASS_EXACT_SOURCE_ROLLBACK','redeploy_forbidden':True})

def deploy():
    before=read(OUT/'preflight.json');artifacts()
    check('helper_unchanged',before['helper_sha256'],sha(Path(__file__).read_bytes()))
    check('no_previous_mutation',False,(OUT/'mutation-started.json').exists())
    states(before=before['states']);verify_sources();check('networks',before['networks'],previous.networks())
    save('mutation-started.json',{'at':d.stamp(),'proposal':reference(PROPOSAL)})
    changed=[]
    for role in ('Business','AI'):
        try:
            states(changed,before['states']);verify_sources(changed)
            op(role,'stop')
            check('stopped',False,d.old.inspect(d.audit.IDENTITIES[role])['State']['Running'])
            transport(role,'source')
            row=next(r for r in read(PROPOSAL)['files'] if r['role']==role)
            installed=previous.actual(role,row['destination'])
            check('installed_exact',{'sha256':row['sha256'],'metadata':row['metadata']},installed)
            save('installed-'+role+'-while-stopped.json',{'at':d.stamp(),'stopped':True,'file':row,'observed':installed})
            op(role,'start');readiness(role);changed.append(role)
        except Exception as error:
            event('deployment_failure',role=role,error_type=type(error).__name__)
            # Failures in this exact bounded installation path are declared rollback triggers.
            rollback(role,'Installation integrity or bounded readiness failure')
            for earlier in changed:rollback(earlier,'Return to pre-window source state after paired acceptance failure')
            save('deployment-failure.json',{'at':d.stamp(),'role':role,'error_type':type(error).__name__,'no_retry':True})
            raise
    result={'at':d.stamp(),'status':'PASS_EXACT_A_C_DEPLOYMENT','states':states(changed,before['states']),
        'sources':verify_sources(changed),'networks':previous.networks()}
    check('networks_unchanged',before['networks'],result['networks'])
    save('deployment-result.json',result);event('deployment',status='PASS',stops=2,starts=2,rollback=0)

if __name__=='__main__':{'preflight':preflight,'deploy':deploy}[sys.argv[1]]()
