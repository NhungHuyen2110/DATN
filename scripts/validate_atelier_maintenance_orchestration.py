"""Exercise actual orchestration with synthetic adapters; all external calls denied."""
import contextlib
from contextlib import ExitStack
import copy
import io
import json
from pathlib import Path
import socket
import subprocess
import tempfile
from types import SimpleNamespace
import uuid
from unittest.mock import patch
import atelier_maintenance_runtime as m
import final_retry_atelier_prompt11 as final
from test_atelier_maintenance_final import Rig,status,G

old=final.old;ROOT=final.ROOT
BASE=old.old.read(ROOT/'.local-tmp/atelier-prompt11/retry-deployment/preflight.json')
LIVE=old.old.read(ROOT/'.local-tmp/atelier-prompt11/retry-deployment/post-failure-readonly.json')
REAL_READINESS=m.readiness

class FakeRuntime(m.Runtime):
    def __init__(self,path,scenario):
        super().__init__(path);self.scenario=scenario;self.running={'AI':True,'Business':True};self.active={v['role']:v['pre_sha256'] for v in old.old.read(old.old.PROPOSAL)['files']};self.calls=[];self.trace={'AI':[],'Business':[]};self.attempts=0;self.readiness_calls={};self.test_runs=0
    def docker(self,*args,payload=None):
        if args[0]=='stats':return b'{"fixture_only":true}\n'
        if args[0] not in ('stop','start'):raise AssertionError('Unexpected dry-run Docker operation')
        role=next(k for k,v in old.old.d.audit.IDENTITIES.items() if args[-1].startswith(v))
        self.running[role]=args[0]=='start';self.calls.append({'role':role,'action':args[0],'fixture_only':True});return b''
    def inspect(self,ident):
        role=next(k for k,v in old.old.d.audit.IDENTITIES.items() if ident.startswith(v))
        return {'State':{'Running':self.running[role]}}
    def transport(self,role,kind,route=None):
        assert not self.running[role]
        proposal=old.old.read(old.old.PROPOSAL);item=next(r for r in proposal['archives'] if r['role']==role and r['kind']==kind)
        body=(ROOT/item['path']).read_bytes();old.old.sealed.validate_archive(body,[v for v in proposal['files'] if v['role']==role],kind)
        row=next(v for v in proposal['files'] if v['role']==role);self.active[role]=row['sha256'] if kind=='source' else row['pre_sha256']
        self.calls.append({'role':role,'archive':kind,'sha256':item['sha256'],'fixture_only':True})
    def probe(self,container,code):
        if 'SELECT id,name,sale_price' in code:
            return {'read_only':True,'catalog':[{'id':i,'name':'fixture-'+str(i),'price_vnd':'100.00','stock':5,'is_visible':i!=1} for i in range(1,501)]}
        if 'range(120)' in code:return {'samples':[{'fixture_only':True} for _ in range(120)]}
        raise AssertionError('Unexpected dry-run child')
    def logs(self,since):return {role:{'events':copy.deepcopy(events),'source_failures':[],'unknown_trace_keys':[],'max_message_bytes':500,'fixture_only':True} for role,events in self.trace.items()}
    def recommendation(self,anchor):
        self.attempts+=1;pid=str(uuid.uuid4())
        if self.scenario=='serving_failure':return {'status':503,'request_id':pid,'body':{'detail':'isolated fixture failure'},'seconds':.1}
        ids=[i for i in range(2,501) if i!=anchor][:4]
        for phase in ('initial','final'):
            rid=str(uuid.uuid4())
            self.trace['AI'].append({'event':'catalog_call','parent_id':pid,'phase':phase,'outcome':'ok','seconds':.1})
            self.trace['AI'].append({'event':'catalog_snapshot','parent_id':pid,'phase':phase,'read_id':rid,'outcome':'ok','total':499,'pages':5,'seconds':.1})
            for page in range(1,6):
                row={'parent_id':pid,'phase':phase,'read_id':rid,'child_id':str(uuid.uuid4()),'page':page,'outcome':'ok','http_status':200,'seconds':.01}
                self.trace['AI'].append({'event':'catalog_page',**row});self.trace['Business'].append({'event':'catalog_business',**row})
        return {'status':200,'request_id':pid,'seconds':.1,'body':{'status':'ok','success':True,'personalized':False,'data':[{'ProductID':i,'ProductName':'fixture-'+str(i),'SalePrice':'100.00','Stock':5,'verified_source':'business_api','GraphEvidence':[]} for i in ids]}}
    def installed_child(self,role,sources,tests,extra=None):
        # No test code is run; receipts identify the intended selection only.
        self.test_runs+=1
        if self.scenario=='installed_failure':raise AssertionError('Isolated installed-stage failure')
        raise AssertionError('Dry-run installed group must use synthetic regression receipt')

class FakeReadiness(Rig):
    def __init__(self,runtime,role,since):
        super().__init__();self.runtime=runtime;self.role=role;self.restart_count=0
        count=runtime.readiness_calls.get(role,0);runtime.readiness_calls[role]=count+1
        if role=='AI' and runtime.scenario in ('AI_readiness_failure','rollback_failure') and count==0:self.full_failure=True
        if role=='AI' and runtime.scenario=='rollback_failure' and count==1:self.dependency_failure=True
    def status(self,remaining):
        if self.role=='Business':return {'signal':{'HTTP':200,'body':{'status':'healthy','database':'connected'}},'healthy':True,'catalog':G}
        return super().status(remaining)
    def close(self):self.runtime.calls.append({'observer_closed':self.role,'fixture_only':True})

def scenario(name):
    with tempfile.TemporaryDirectory(dir=ROOT/'.local-tmp/atelier-prompt11/tooling-final') as directory:
        output=Path(directory);runtime=FakeRuntime(output,name);clock=[0]
        fake_time=SimpleNamespace(monotonic=lambda:clock[0],sleep=lambda n:clock.__setitem__(0,clock[0]+n))
        proposal=copy.deepcopy(old.old.read(old.PROPOSAL));proposal['effective_baseline']={'path':'.local-tmp/atelier-prompt11/retry-deployment/post-failure-readonly.json'};proposal['tooling']={'fixture_only':True}
        protected={k:LIVE['protection'][k] for k in ('data','assets','containment','loaded')}
        def verify(changed=()):
            expected=old.old.expectations(changed)
            for row in old.old.read(old.old.PROPOSAL)['files']:assert runtime.active[row['role']]==(row['sha256'] if row['role'] in changed else row['pre_sha256'])
            return expected
        def actual(role,path):
            row=next(v for v in old.old.read(old.old.PROPOSAL)['files'] if v['role']==role)
            return {'sha256':runtime.active[role],'metadata':row['metadata']}
        def regressions():
            runtime.test_runs+=1
            if name=='installed_failure':raise AssertionError('Fixture installed failure')
            old.old.save('installed-tests-summary.json',{'status':'PASS','executions':61,'fixture_only':True})
        def virtual_readiness(role,adapter,**kwargs):return REAL_READINESS(role,adapter,clock=adapter.clock,sleep=adapter.sleep,emit=kwargs.get('emit',lambda row:None))
        capture=io.StringIO();failure=None
        # The outer deny guards make accidental delegation to a real Docker,
        # provider or recommendation path a hard dry-run failure.
        with contextlib.redirect_stdout(capture),ExitStack() as stack:
            replacements=[(final,'OUT',output),(m,'ReadinessAdapter',FakeReadiness),(m,'readiness',virtual_readiness),
                (old,'ORIGINAL_STATES',lambda *args,**kwargs:copy.deepcopy(LIVE['states'])),
                (old.old,'verify_sources',verify),(old.old,'safety',lambda *args,**kwargs:copy.deepcopy(protected)),
                (old.old,'index_reads',lambda:copy.deepcopy(BASE['indexes'])),(old.old.previous,'networks',lambda:copy.deepcopy(BASE['networks'])),
                (old.old.previous,'actual',actual),(old.old.d,'contained',lambda:copy.deepcopy(BASE['containment'])),
                (old.acceptance,'regressions',regressions),(old.acceptance,'metrics',lambda:{k:{'samples':[],'forbidden_id_labels':[]} for k in ('AI','Business')}),
                (old.acceptance,'time',fake_time),
                (old,'reference',lambda path:{'path':'isolated-fixture-proposal','sha256':'fixture-only','bytes':0})]
            for module,key,value in replacements:stack.enter_context(patch.object(module,key,value))
            stack.enter_context(patch.object(socket.socket,'connect',side_effect=AssertionError('Dry-run network denied')))
            stack.enter_context(patch.object(subprocess,'Popen',side_effect=AssertionError('Dry-run external process denied')))
            # hooks retain BOTH initial/rollback observer bindings; only states
            # and preflight health are replaced after entry for fixture shape.
            original_hooks=final.hooks
            @contextlib.contextmanager
            def fixture_hooks(io,out=output):
                with original_hooks(io,out),patch.object(old.old,'states',lambda *args,**kwargs:copy.deepcopy(LIVE['states'])),patch.object(old,'health',lambda *args,**kwargs:{'restart_count':0,'health':'healthy'}):yield
            stack.enter_context(patch.object(final,'hooks',fixture_hooks))
            try:final.run(proposal,{'fixture_only':True},runtime)
            except Exception as error:failure={'class':type(error).__name__,'message':str(error)}
        operations=[json.loads(line) for line in (output/'operations.jsonl').read_text().splitlines()] if (output/'operations.jsonl').exists() else []
        stops=sum(v['action']=='stop' for v in operations);starts=sum(v['action']=='start' for v in operations)
        workload=old.old.read(output/'serving-workload.json') if (output/'serving-workload.json').exists() else None
        expected_success=name=='success'
        if expected_success:
            assert failure is None,failure
            assert (output/'episode-result.json').exists()
            assert runtime.attempts==32 and workload['peak_in_flight']<=2
            assert stops==starts==2
        else:
            assert failure is not None
            assert stops==starts==4,(name,stops,starts,failure,capture.getvalue()[-2000:])
            assert all(runtime.active[v['role']]==v['pre_sha256'] for v in old.old.read(old.old.PROPOSAL)['files'])
            assert runtime.attempts==(1 if name=='serving_failure' else 0)
            assert not (output/'episode-result.json').exists()
        assert all(v['role'] in ('Business','AI') for v in operations)
        assert runtime.test_runs==(0 if name in ('AI_readiness_failure','rollback_failure') else 1)
        return {'scenario':name,'status':'PASS','fixture_only':True,'initial_and_rollback_revised_binding':True,'stops_simulated':stops,'starts_simulated':starts,
            'recommendation_calls_simulated':runtime.attempts,'actual_HTTP_calls':0,'actual_tests_executed':0,'installed_stage_simulated':runtime.test_runs,
            'cancelled_simulated':len(workload['cancelled']) if workload else 32,'peak_in_flight_simulated':workload.get('peak_in_flight',0) if workload else 0,
            'original_failure_retained':failure,'rollback_verification':old.old.read(output/'post-failure-readonly.json')['status'] if (output/'post-failure-readonly.json').exists() else None,
            'actual_lifecycle_mutations':0,'external_processes_and_sockets_denied':True}

if __name__=='__main__':
    cases=[scenario(name) for name in ('success','AI_readiness_failure','installed_failure','serving_failure','rollback_failure')]
    value={'at':old.old.d.stamp(),'status':'PASS','scenarios':cases,'scope':'Exact orchestration with synthetic adapters, actual source archive validators and revised readiness state machine. No application tests, runtime requests or Docker operations.'}
    path=ROOT/'.local-tmp/atelier-prompt11/tooling-final/orchestration-dry-run.json';path.write_text(json.dumps(value,indent=2),encoding='utf-8')
    print(json.dumps(value))
