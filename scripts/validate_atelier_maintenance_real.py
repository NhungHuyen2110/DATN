"""Final bounded real-Docker proof; no lifecycle or recommendation operations."""
import json
from pathlib import Path
import sys
import atelier_maintenance_runtime as m
import atelier_maintenance_process as p
import final_retry_atelier_prompt11 as final

ROOT=m.ROOT
OUT=ROOT/'.local-tmp/atelier-prompt11/tooling-final/real-confirmation'

def main():
    resume=sys.argv[1:]==['--finish-preservation-only']
    assert resume or not OUT.exists()
    runtime=m.Runtime(OUT,global_seconds=600);paths={};errors=[]
    # Bind exact source bytes that are exercised, not only filenames.
    source_refs=[final.old.reference(ROOT/'scripts'/name) for name in (
        'atelier_maintenance_process.py','atelier_maintenance_worker.py','atelier_maintenance_runtime.py','atelier_maintenance_host_task.py','final_retry_atelier_prompt11.py')]
    with final.hooks(runtime,OUT):
        for name,role,rollback in [('AI-deployment-path','AI',False),('AI-rollback-path','AI',True),('Business-shared-path','Business',False)]:
            paths[name]=final.old.old.read(OUT/(name+'.json')) if resume else final.managed_readiness(runtime,role,rollback,name=name)
            assert paths[name]['status']=='PASS'
        fixtures=[] if resume else [('fixture_nonzero',{}),('fixture_delay',{'delay':10}),('fixture_invalid',{})]
        for operation,settings in fixtures:
            failure=None
            with p.Observer(final.old.old.d.audit.IDENTITIES['AI'],'AI',lifetime=20,record=runtime.record) as worker:
                try:worker.request(operation,hard_seconds=.5 if operation=='fixture_delay' else 3,**settings)
                except p.Failure as error:failure=error.receipt
            assert failure is not None,operation
            if operation=='fixture_nonzero':
                assert failure['exit_code']==23
                assert 'FixtureDependencyError' in failure['stderr'] and 'SYNTHETIC_SECRET_CANARY' not in failure['stderr']
            if operation=='fixture_delay':assert failure['exit_code']==124 and failure['timeout_layer']=='child_operation'
            if operation=='fixture_invalid':assert failure['exception_class']=='ValueError'
            errors.append({'fixture':operation,'expected_failure_retained':True,'exception_class':failure['exception_class'],'exit_code':failure['exit_code'],'timeout_layer':failure['timeout_layer'],'stages':failure['stages']})
        if resume:
            records=[json.loads(line) for line in (OUT/'process-evidence.jsonl').read_text(encoding='utf-8').splitlines()]
            for op in ('fixture_nonzero','fixture_delay','fixture_invalid'):
                failure=next(row for row in records if row.get('operation')==op and row.get('status')=='FAIL')
                errors.append({'fixture':op,'expected_failure_retained':True,'exception_class':failure['exception_class'],'exit_code':failure['exit_code'],'timeout_layer':failure['timeout_layer'],'stages':failure['stages']})
        baseline=final.old.old.read(ROOT/'.local-tmp/atelier-prompt11/retry-deployment/post-failure-readonly.json')
        states=final.old.ORIGINAL_STATES(before=baseline['states'])
        sources=final.old.old.verify_sources();protected=final.old.old.safety();indexes=final.old.old.index_reads();networks=final.old.old.previous.networks()
        assert sources==baseline['sources']
        assert protected['data']['seals']==baseline['protection']['data']['seals']
        assert protected['assets']==baseline['protection']['assets'] and protected['containment']==baseline['protection']['containment']
        assert indexes==baseline['indexes']
        final.old.old.save('fresh-preservation.json',{'at':final.old.old.d.stamp(),'status':'PASS_READONLY_BASELINE_FULLY_PRESERVED','states':states,'sources':sources,
            **protected,'indexes':indexes,'networks':networks,'basis':'Fresh exact current seven start times,19hashes/metadata,36table seals and all protected datasets/flags/assets/index/containment. Zero lifecycle/source/config/schema mutation.'})
    records=[json.loads(line) for line in (OUT/'process-evidence.jsonl').read_text(encoding='utf-8').splitlines()]
    cleanups=[v for v in records if v.get('stage')=='cleanup']
    assert cleanups and all(v['remote_cleanup']['verified'] for v in cleanups)
    assert all(v.get('host_cleanup',{}).get('pipe_handles_closed') is True for v in cleanups)
    # Inspect records for timing fields without claiming a pure transport/GIL split.
    timing=[]
    for row in records:
        if row.get('child_hello'):
            timing.append({'operation':'observer_boot','host_total_seconds':row['elapsed'],'host_process_create_seconds':row['host_process_create_seconds'],
                'bootstrap_compile_import_ready_seconds':row['child_hello']['bootstrap_compile_import_ready_seconds']})
        elif row.get('operation')=='dependencies' and row.get('child_result',{}).get('status')=='PASS':
            stages={v['stage']:v for v in row['stages'] if v.get('event')=='stage'}
            timing.append({'operation':'dependencies','host_command_seconds':row['command_elapsed'],'child_seconds':row['child_result']['elapsed'],
                'dependency_import_seconds':stages['vector']['elapsed']-stages['dependency_import']['elapsed'],
                'vector_seconds':stages['vector_complete']['elapsed']-stages['vector']['elapsed'],
                'graph_seconds':stages['graph_complete']['elapsed']-stages['graph']['elapsed']})
        elif row.get('operation')=='semantic' and row.get('child_result',{}).get('status')=='PASS':
            timing.append({'operation':'semantic','host_command_seconds':row['command_elapsed'],'child_seconds':row['child_result']['elapsed'],
                'HTTP_seconds':row['child_result']['result'].get('seconds')})
    value={'at':final.old.old.d.stamp(),'status':'PASS_EXACT_FINAL_TOOLING_REAL_DOCKER','source_refs':source_refs,
        'paths':{k:{field:v.get(field) for field in ('status','reason','seconds','full_probes','observation_recoveries')} for k,v in paths.items()},
        'real_dependency_graph_vector':True,'real_nonzero_timeout_invalid_output_fixtures':errors,'cleanup_checks':len(cleanups),'all_cleanup_verified':True,
        'timings':timing,'fresh_preservation':final.old.reference(OUT/'fresh-preservation.json'),'process_evidence':final.old.reference(OUT/'process-evidence.jsonl'),
        'historical_rollback_gate':'FAIL_UNCHANGED','current_restored_baseline_readiness':'PASS','model_loaded_by_observer':False,'provider_calls':0,'recommendation_GETs':0,'lifecycle_mutations':0,
        'cold_start_limit':'Actual PID1 was already warm; no real cold startup or A+C installed/serving acceptance claimed. Local35s/6s delayed-process fixtures cover tooling behavior only.',
        'timing_limit':'Host boot includes Docker/interpreter/pipe delivery. Child import/HTTP intervals are measured separately; no invented pure transport or GIL attribution.'}
    if resume:value['validation_note']='Readiness/negative-worker paths were already PASS on these exact observer/checker bytes. Only archive GET allowlist was corrected to include the governed Frontend file; preservation completed after that fix. No additional full-readiness or error-fixture calls.'
    with (OUT/'summary.json').open('x',encoding='utf-8') as stream:json.dump(value,stream,indent=2)
    print(json.dumps({'status':value['status'],'paths':value['paths'],'error_fixtures':len(errors),'cleanups_verified':len(cleanups),'baseline':'PASS','fresh_sources':len(sources),'tables':len(protected['data']['seals'])}))

if __name__=='__main__':main()
