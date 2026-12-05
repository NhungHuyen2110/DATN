"""Final maintenance runner. Default imports cannot mutate runtime.

One NEW explicit approval of FINAL_RETRY_PROPOSAL is required by CLI. Reuses
sealed A+C installation/selection/acceptance logic with revised managed I/O.
"""
import argparse
from contextlib import contextmanager,ExitStack
import copy
import hashlib
import json
from pathlib import Path
import re
import time
from unittest.mock import patch
import atelier_maintenance_runtime as maintenance
import retry_atelier_prompt11 as old

ROOT=old.ROOT
PROPOSAL=ROOT/'docs/ATELIER_PROMPT11_FINAL_RETRY_PROPOSAL.json'
OUT=ROOT/'.local-tmp/atelier-prompt11/final-retry-deployment'

def authorize(path,digest):
    if old.reference(PROPOSAL)['sha256']!=digest:raise AssertionError('Exact FINAL proposal hash required')
    text=Path(path).read_text(encoding='utf-8-sig')
    if digest not in text or not re.search(r'approve|phê duyệt|đồng ý',text,re.I):raise AssertionError('New explicit final-retry approval required')
    proposal=old.old.read(PROPOSAL)
    old.validate_references(proposal)
    return proposal,{'at':old.old.d.stamp(),'new_proposal':old.reference(PROPOSAL),'approval_attachment_sha256':hashlib.sha256(Path(path).read_bytes()).hexdigest(),
        'actor':'Authenticated operator in subsequent explicit approval; no invented name/independent signature time'}

def managed_readiness(runtime,role,rollback=False,*,name=None):
    label=name or ('readiness-'+role+('-rollback' if rollback else ''))
    since=old.START_TIMES.get((role,rollback),old.old.d.stamp())
    adapter=maintenance.ReadinessAdapter(runtime,role,since)
    preflight=runtime.output/'preflight.json'
    if preflight.exists():adapter.restart_count=old.old.read(preflight)['health'][role]['restart_count']
    rows=[]
    def emit(row):
        rows.append(row)
        with (runtime.output/(label+'.jsonl')).open('a',encoding='utf-8') as stream:stream.write(json.dumps(row)+'\n')
        print(json.dumps({'readiness':label,'slot':row['slot'],'seconds':round(row['seconds'],3),'phase':row['phase'],'recovery':row.get('observation_recovery')}),flush=True)
    try:
        with runtime.phase(label,maintenance.LIMITS[role+'_startup']):value=maintenance.readiness(role,adapter,emit=emit)
    except Exception as error:
        value={'status':'FAIL','reason':'tooling_failure','classification':'observation_unavailable','exception_class':type(error).__name__,'receipt':getattr(error,'receipt',None),'rows':rows,'full_probes':sum('full' in row for row in rows),'rollback_trigger':True}
    finally:
        try:adapter.close()
        except Exception as error:
            value={'status':'FAIL','reason':'child_cleanup_unverified','exception_class':type(error).__name__,'receipt':getattr(error,'receipt',None),'rows':rows,'rollback_trigger':True}
    with (runtime.output/(label+'.json')).open('x',encoding='utf-8') as stream:json.dump(value,stream,indent=2)
    if value['status']!='PASS':raise maintenance.process.Failure({'operation':label,'status':'FAIL','exception_class':'ReadinessFailed','result':value})
    return value

@contextmanager
def hooks(runtime,output=OUT):
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    original_regressions=old.acceptance.regressions;original_workload=old.acceptance.workload;original_rollback=old.old.rollback
    def regressions():
        with runtime.phase('installed_tests',480):return original_regressions()
    def workload():
        try:
            with runtime.phase('actual_serving',900):return original_workload()
        except Exception as error:
            # The inherited batch loop always settles its active futures on
            # context exit. Preserve partial/cancelled evidence even if metrics,
            # logs, oracle or outer deadline fails outside its request try block.
            path=output/'serving-workload.json'
            if not path.exists():
                ledger=output/'serving-observations.jsonl';rows=[json.loads(line) for line in ledger.read_text(encoding='utf-8').splitlines()] if ledger.exists() else []
                schedule=[{'cohort':c,'phase':p,'anchor':a} for c in ('comparable','lifecycle_repeat') for p in ('sequential','concurrency2') for a in (2,33,11,12,3,7,4,6)]
                attempted={(v['cohort'],v['phase'],v['anchor']) for v in rows}
                path.write_text(json.dumps({'status':'FAILED_CLOSED_PARTIAL_EPISODE','planned':32,'attempted':len(rows),'completed':sum('status' in v for v in rows),'records':rows,
                    'cancelled':[v for v in schedule if (v['cohort'],v['phase'],v['anchor']) not in attempted],'in_flight':0,'max_concurrency':2,'no_retries':True,'error_class':type(error).__name__,'error_receipt':getattr(error,'receipt',None)},indent=2),encoding='utf-8')
            raise
    def rollback(role,reason):
        with runtime.phase('rollback_'+role,300,rollback=True):return original_rollback(role,reason)
    def health(role,timeout=None):
        v=runtime.inspect(old.old.d.audit.IDENTITIES[role]);s=v['State']
        return {'running':s['Running'],'OOMKilled':s['OOMKilled'],'restart_count':v['RestartCount'],'health':s.get('Health',{}).get('Status'),
            'checks':[{k:v for k,v in x.items() if k!='Output'} for x in s.get('Health',{}).get('Log',[])]}
    with ExitStack() as stack:
        replacements=[(old,'OUT',output),(old,'PROPOSAL',PROPOSAL),(old.old,'OUT',output),(old.acceptance,'OUT',output),
            (old.old,'states',old.baseline_states),(old.old,'op',old.operation),(old.old,'readiness',lambda role,rollback=False:managed_readiness(runtime,role,rollback)),
            (old,'readiness',lambda role,rollback=False:managed_readiness(runtime,role,rollback)),
            (old.old,'rollback',rollback),(old.old,'transport',runtime.transport),(old.old.d.audit,'probe',runtime.probe),
            (old.old.d.audit,'docker',runtime.docker),(old.old.d.old,'inspect',runtime.inspect),(old.old.previous,'raw_get',runtime.raw_get),
            (old,'health',health),(old.acceptance.inherited,'child',runtime.installed_child),(old.acceptance,'get',runtime.recommendation),
            (old.acceptance,'logs',runtime.logs),(old.acceptance,'regressions',regressions),(old.acceptance,'workload',workload)]
        for module,name,value in replacements:stack.enter_context(patch.object(module,name,value))
        yield

def run(proposal,receipt,runtime):
    # Runtime output directory may contain its own process evidence, but no prior
    # preflight/mutation/workload receipt. Never reuse a maintenance attempt.
    if any((OUT/name).exists() for name in ('preflight.json','mutation-started.json','approval-receipt.json')):raise AssertionError('Single final retry only')
    with hooks(runtime):
        with runtime.phase('fresh_preflight',300):
            baseline=old.old.read(ROOT/proposal['effective_baseline']['path'])
            states=old.ORIGINAL_STATES(before=baseline['states']);sources=old.old.verify_sources();protection=old.old.safety();indexes=old.old.index_reads();nets=old.old.previous.networks()
            old.old.save('approval-receipt.json',receipt)
            old.old.save('preflight.json',{'at':old.old.d.stamp(),'states':states,'sources':sources,**protection,'indexes':indexes,'networks':nets,
                'health':{role:old.health(role) for role in ('AI','Business')},'new_runner':old.reference(__file__),'tooling':proposal['tooling']})
            old.old.save('workload-declaration.json',{'at':old.old.d.stamp(),**proposal['actual_serving_validation_plan'],'executed':False})
        old.deployment()

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--approval',required=True);parser.add_argument('--proposal-sha256',required=True)
    args=parser.parse_args();proposal,receipt=authorize(args.approval,args.proposal_sha256)
    if OUT.exists():raise AssertionError('Final retry directory already exists')
    runtime=maintenance.Runtime(OUT,approved_hash=args.proposal_sha256)
    run(proposal,receipt,runtime)

if __name__=='__main__':main()
