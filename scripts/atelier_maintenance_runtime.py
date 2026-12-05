"""Shared deployment/rollback I/O and readiness policy; defaults READ ONLY."""
import ast
import base64
from contextlib import contextmanager
import copy
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import threading
import time
from unittest.mock import patch
import atelier_maintenance_process as process
import retry_atelier_prompt11 as inherited

ROOT=inherited.ROOT
LIMITS={'AI_startup':180,'Business_startup':60,'poll':5,'observer_boot':12,'semantic_HTTP':2,'semantic_child':4,'semantic_host':9,
    'full_HTTP':6,'full_child':8,'full_host':13,'dependency_child':25,'dependency_host':30,'docker_read':10,'archive':30,
    'lifecycle':50,'readonly_python':45,'installed_child':90,'telemetry_child':75,'workload_HTTP':15,'workload_host':18,
    'preflight':300,'installed_tests':480,'workload':900,'main_window':2400,'rollback_per_service':300,
    'observation_recoveries':3,'observer_replacements':2,'health_log_interval':15,'cleanup_host':3,'cleanup_remote':6}

def admitted(gate):return isinstance(gate,dict) and gate.get('available') is True and gate.get('busy') is False and gate.get('cooldown_seconds')==0
def semantic_ready(row):
    body=row.get('body',{})
    return row.get('HTTP')==200 and body.get('ready') is True and body.get('warming') is False and body.get('stage')=='ready' and admitted(body.get('dense_admission')) and admitted(body.get('graph_admission'))

def readiness(role,adapter,*,clock=time.monotonic,sleep=time.sleep,emit=lambda row:None):
    """Same state machine for deployment, rollback and read-only validation.

    Semantic observations may recover; a full probe or dependency failure never
    retries. No separate observation count or150s cutoff truncates180s coverage.
    """
    if role not in ('Business','AI'):raise ValueError('Unapproved role')
    start=clock();wall=LIMITS[role+'_startup'];deadline=start+wall;slot=0;recoveries=0;full=0;rows=[];dependencies=False
    def result(status,reason):return {'status':status,'reason':reason,'seconds':clock()-start,'rows':rows,'full_probes':full,'observation_recoveries':recoveries,'rollback_trigger':status!='PASS','classification':'ready' if status=='PASS' else ('observation_unavailable' if reason.startswith('observation_') else 'readiness_not_achieved'),'overall_deadline_seconds':wall}
    while clock()<deadline:
        target=start+slot*LIMITS['poll']
        if target>=deadline:
            sleep(max(0,deadline-clock()));break
        if target>clock():sleep(target-clock())
        if clock()>=deadline:break
        row={'slot':slot,'seconds':clock()-start,'phase':'semantic' if role=='AI' else 'business'}
        try:
            state=adapter.status(deadline-clock());row['observation']=state
            if state.get('fatal'):
                rows.append(row);emit(row);return result('FAIL',state['fatal'])
            sample=state.get('signal',{})
            if sample.get('observation')=='temporarily_unavailable':raise ObservationUnavailable(sample)
            if sample.get('body',{}).get('stage')=='failed':
                rows.append(row);emit(row);return result('FAIL','explicit_warmup_failure')
            if role=='Business':
                full+=1
                if sample.get('HTTP')==200 and sample.get('body')=={'status':'healthy','database':'connected'} and state.get('healthy') is True:
                    rows.append(row);emit(row);return result('PASS','required_readiness_and_health')
            elif semantic_ready(sample) and admitted(state.get('catalog',{})):
                row['phase']='full_validation'
                row['dependencies']=adapter.dependencies(max(.001,deadline-clock()))
                if row['dependencies'].get('PASS') is not True:
                    rows.append(row);emit(row);return result('FAIL','dependency_failure')
                dependencies=True
                if clock()>=deadline:
                    rows.append(row);emit(row);break
                full+=1;row['full']=adapter.full(max(.001,deadline-clock()))
                if row['full'].get('HTTP')!=200 or row['full'].get('body',{}).get('status')!='ready' or row['full'].get('body',{}).get('semantic_intent_ready') is not True:
                    rows.append(row);emit(row);return result('FAIL','full_readiness_failure')
                row['semantic_final']=adapter.semantic(max(.001,deadline-clock()))
                if not semantic_ready(row['semantic_final']):
                    rows.append(row);emit(row);return result('FAIL','final_semantic_failure')
                final_state=adapter.health(max(.001,deadline-clock()));row['final_health']=final_state
                if final_state.get('fatal'):
                    rows.append(row);emit(row);return result('FAIL',final_state['fatal'])
                if final_state.get('healthy') is True and clock()<deadline:
                    rows.append(row);emit(row);return result('PASS','semantic_catalog_graph_vector_and_health')
                # Full probe was already spent; no second catalog invocation.
                while clock()<deadline:
                    sleep(min(5,deadline-clock()));h=adapter.health(max(.001,deadline-clock()))
                    if h.get('fatal'):
                        rows.append(row);emit(row);return result('FAIL',h['fatal'])
                    if h.get('healthy') and clock()<deadline:
                        rows.append(row);emit(row);return result('PASS','semantic_catalog_graph_vector_and_health')
                rows.append(row);emit(row);break
        except (process.Failure,ObservationUnavailable,TimeoutError,OSError,ValueError) as error:
            row['tool_error']={'exception_class':type(error).__name__,'receipt':getattr(error,'receipt',None)}
            if dependencies or row['phase']=='full_validation':
                rows.append(row);emit(row);return result('FAIL','full_validation_tool_failure')
            recoveries+=1;row['observation_recovery']=recoveries
            if recoveries>LIMITS['observation_recoveries']:
                rows.append(row);emit(row);return result('FAIL','observation_recovery_budget_exhausted')
            # Recovery closes/verifies the old worker before replacing it. HTTP
            # timeout results can reuse the still-responsive serial worker.
            adapter.recover(error,max(.001,deadline-clock()))
        rows.append(row);emit(row)
        slot=max(slot+1,math.floor((clock()-start)/5)+1)
    return result('FAIL','overall_startup_deadline')

class ObservationUnavailable(Exception):pass

class Runtime:
    def __init__(self,output,*,approved_hash=None,global_seconds=2400):
        self.output=Path(output);self.output.mkdir(parents=True,exist_ok=True);self.approved_hash=approved_hash
        self.global_deadline=time.monotonic()+global_seconds;self.phase_deadline=self.global_deadline;self.phase_name='orchestration';self.lock=threading.Lock()
    def record(self,value):
        # Public status payloads stay in explicit results. Generic Python stdout
        # may contain protected rows: retain stage/class/streams, not raw rows.
        value=copy.deepcopy(value)
        child=value.get('child_result')
        if value.get('operation')=='python' and isinstance(child,dict) and isinstance(child.get('result'),dict):
            child['result']['stdout']='<structured output retained only by the specific protected verifier>'
        encoded=process.redact(json.dumps(value,ensure_ascii=False))
        with self.lock:
            with (self.output/'process-evidence.jsonl').open('a',encoding='utf-8') as stream:stream.write(encoded+'\n')
    def remaining(self):return min(self.global_deadline,self.phase_deadline)-time.monotonic()
    def cap(self,seconds):
        left=self.remaining()
        if left<=0:raise process.Failure({'operation':self.phase_name,'status':'FAIL','timeout_layer':'outer_orchestration','exception_class':'DeadlineExceeded'})
        return min(seconds,left)
    @contextmanager
    def phase(self,name,seconds,*,rollback=False):
        prior=(self.phase_name,self.phase_deadline,self.global_deadline)
        self.phase_name=name;self.phase_deadline=time.monotonic()+seconds
        if rollback:self.global_deadline=self.phase_deadline
        try:yield
        finally:self.phase_name,self.phase_deadline,self.global_deadline=prior
    def command(self,args,operation,limit,*,payload=None,retain=False,both=False):
        raw,receipt=process.run(args,operation,timeout=self.cap(limit),input_bytes=payload,retain_stdout=retain,with_stderr=both,retain_stderr=operation!='docker_logs');self.record(receipt)
        if receipt['status']!='PASS':raise process.Failure(receipt)
        return raw
    def docker(self,*args,payload=None):
        mutate=args[0] in ('stop','start')
        if mutate and not self.approved_hash:raise PermissionError('Preparation forbids lifecycle mutation')
        if args[0] not in ('inspect','logs','ps','stats','stop','start'):raise PermissionError('Unapproved Docker CLI operation')
        return self.command(['docker',*args],'docker_'+args[0],LIMITS['lifecycle'] if mutate else LIMITS['docker_read'],payload=payload)
    def inspect(self,ident):
        value=json.loads(self.docker('inspect',ident))[0]
        for item in value.get('Config',{}).get('Env',[]):
            key,_,secret=item.partition('=')
            if any(part in key.upper() for part in ('TOKEN','SECRET','PASSWORD','API_KEY')) and len(secret)>=8:process.REGISTRY.add(secret)
        return value
    def raw_get(self,path):
        match=re.fullmatch(r'/containers/([^/]+)/archive\?path=(/.+)',path)
        if not match:raise ValueError('Archive route')
        role=next(k for k,v in inherited.old.d.audit.IDENTITIES.items() if match[1].startswith(v))
        value=self.host_task({'operation':'archive_get','role':role,'destination':match[2]},LIMITS['archive'])
        return base64.b64decode(value['raw_base64'])
    def host_task(self,command,limit):
        raw=self.command([sys.executable,'-B',str(ROOT/'scripts/atelier_maintenance_host_task.py')],command['operation'],limit,payload=json.dumps(command).encode())
        try:value=json.loads(raw)
        except (ValueError,UnicodeError) as error:raise process.Failure({'operation':command['operation'],'exception_class':type(error).__name__,'timeout_layer':None,'stage':'output_parse','status':'FAIL'})
        if value.get('status')!='PASS':raise process.Failure(value)
        return value['result']
    def transport(self,role,kind,route=None):
        if not self.approved_hash:raise PermissionError('Preparation forbids archive PUT')
        expected=inherited.old.read(inherited.old.PROPOSAL)['transport']['paths'][role]
        if route is not None and route!=expected:raise ValueError('Archive route mismatch')
        return self.host_task({'operation':'archive_put','role':role,'kind':kind,'approved_final_proposal_sha256':self.approved_hash},30)
    def python(self,role,code,*,stdin='',seconds=45,exclusive=False):
        started=time.monotonic();budget=self.cap(seconds+22)
        with process.Observer(inherited.old.d.audit.IDENTITIES[role],role,lifetime=budget,boot_timeout=min(12,budget),exclusive=exclusive,record=self.record) as worker:
            remaining=budget-(time.monotonic()-started)
            value=worker.request('python',hard_seconds=min(seconds,max(.001,remaining-5)),host_seconds=max(.001,remaining),code=code,stdin=stdin)
            try:return json.loads(value['stdout'].splitlines()[-1])
            except (ValueError,IndexError,TypeError) as error:
                receipt={'operation':'python','status':'FAIL','exception_class':type(error).__name__,'stage':'output_parse','stdout':process.redact(value.get('stdout','')[-8192:]),'stderr':value.get('stderr',''),'timeout_layer':None};self.record(receipt);raise process.Failure(receipt)
    def probe(self,container,code):
        role=next(k for k,v in inherited.old.d.audit.IDENTITIES.items() if container.startswith(v))
        seconds=75 if 'range(120)' in code else 45
        return self.python(role,code,seconds=seconds)
    def installed_child(self,role,sources,tests,extra=None):
        tree=ast.parse((ROOT/'scripts/investigate_atelier_prompt11.py').read_text(encoding='utf-8'))
        f=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='child')
        code=next(n.value for n in ast.walk(f) if isinstance(n,ast.Constant) and isinstance(n.value,str) and 'class Loader(' in n.value)
        payload={'sources':sources,'tests':tests,'extra':extra}
        result=self.python(role,code,stdin=json.dumps(payload),seconds=90)
        result.update(at=inherited.old.d.stamp(),role=role,source_hashes={k:hashlib.sha256(v['text'].encode()).hexdigest() for k,v in sources.items()},
            execution_scope='Installed application modules in separate managed child; exact tests/fixtures only, no application overrides, no PID1 memory claim')
        return result
    def recommendation(self,anchor):return self.host_task({'operation':'recommendation','anchor':anchor},18)
    def logs(self,since):
        output={};allowed=inherited.acceptance.old_accept.TRACE_FIELDS
        for role in ('AI','Business'):
            streams=self.command(['docker','logs','--timestamps','--since',since,'--tail','10000',inherited.old.d.audit.IDENTITIES[role]],'docker_logs',10,both=True)
            events=[];failures=[];milestones=[];unknown=[];max_bytes=0
            for line in (streams[0]+streams[1]).decode(errors='replace').splitlines():
                match=re.search(r'^(\S+) .*?(Semantic startup stage=[a-z_]+ elapsed=[0-9.]+|Optional model warmup: [A-Za-z]+|Optional graph startup: [A-Za-z]+)',line)
                if match:milestones.append({'at':match[1],'message':match[2]})
                try:value=json.loads(line[line.index('{'):])
                except (ValueError,TypeError):continue
                if value.get('event') in inherited.acceptance.old_accept.TRACE_EVENTS:
                    size=len(line[line.index('{'):].encode());max_bytes=max(size,max_bytes)
                    if set(value)-allowed:unknown.append(sorted(set(value)-allowed))
                    events.append({'at':line.split()[0],'message_bytes':size,**{k:v for k,v in value.items() if k in allowed}})
                elif value.get('event')=='retrieval_source_failure':failures.append({'at':line.split()[0],**{k:v for k,v in value.items() if k in ('event','request_id','source','error_type','reason','duration_seconds')}})
            output[role]={'events':events,'source_failures':failures,'milestones':milestones,'unknown_trace_keys':unknown,'max_message_bytes':max_bytes,'both_streams':True,'raw_retained':False}
        return output

class ReadinessAdapter:
    def __init__(self,runtime,role,since,*,clock=time.monotonic):
        self.runtime=runtime;self.role=role;self.since=since;self.worker=None;self.replacements=0;self.last_health=-100;self.last_logs=-100;self.current_health={};self.logs={'AI':{'events':[]}};self.oom_initial=None;self.restart_count=None;self.clock=clock
    def ensure(self,remaining):
        if self.worker is None:self.worker=process.Observer(inherited.old.d.audit.IDENTITIES[self.role],self.role,lifetime=min(195,remaining+10),boot_timeout=min(12,remaining),record=self.runtime.record)
    def semantic(self,remaining):
        self.ensure(remaining)
        return self.worker.request('semantic',hard_seconds=min(4,remaining),host_seconds=min(9,remaining),http_timeout=min(2,remaining))
    def health(self,remaining):
        value=self.runtime.inspect(inherited.old.d.audit.IDENTITIES[self.role]);state=value['State']
        if self.restart_count is None:self.restart_count=value['RestartCount']
        fatal='application_crash' if not state['Running'] or state['Restarting'] or value['RestartCount']!=self.restart_count else None
        if state['OOMKilled']:fatal='OOM'
        if state.get('Health',{}).get('Status')=='unhealthy':fatal='docker_liveness_unhealthy'
        self.current_health={'healthy':state.get('Health',{}).get('Status')=='healthy','fatal':fatal,'restart_count':value['RestartCount'],'Docker_health':state.get('Health',{}).get('Status'),
            'checks':[{k:v for k,v in row.items() if k!='Output'} for row in state.get('Health',{}).get('Log',[])]};self.last_health=self.clock()
        return self.current_health
    def status(self,remaining):
        self.ensure(remaining)
        if self.role=='AI':signal=self.semantic(remaining)
        else:signal=self.worker.request('business',hard_seconds=min(4,remaining),host_seconds=min(9,remaining),http_timeout=min(2,remaining))
        if self.clock()-self.last_health>=15:self.health(remaining)
        if self.role=='AI' and self.clock()-self.last_logs>=15:
            # Reuse the existing bounded parser; Docker calls inside it are
            # supervised by Runtime.command through the runner's safe hooks.
            self.logs=self.runtime.logs(self.since);self.last_logs=self.clock()
        gate=inherited.catalog_admission(self.logs,time.time())
        resources=signal.get('resources',{});fatal=self.current_health.get('fatal')
        events=resources.get('memory_events') or '';oom=int(next((x.split()[1] for x in events.splitlines() if x.startswith('oom_kill ')),'0'))
        if self.oom_initial is None:self.oom_initial=oom
        if oom>self.oom_initial:fatal='OOM'
        if int((resources.get('pids') or '0').strip())>2048:fatal='process_thread_safety_bound'
        return {**self.current_health,'fatal':fatal,'signal':signal,'catalog':gate,'milestones':self.logs.get('AI',{}).get('milestones',[])}
    def dependencies(self,remaining):return self.worker.request('dependencies',hard_seconds=min(25,remaining),host_seconds=min(30,remaining))
    def full(self,remaining):return self.worker.request('full',hard_seconds=min(8,remaining),host_seconds=min(13,remaining),http_timeout=min(6,remaining))
    def recover(self,error,remaining):
        if isinstance(error,ObservationUnavailable):return
        if getattr(error,'receipt',{}).get('exception_class')=='ChildCleanupUnverified':raise error
        if self.worker:
            self.worker.close();self.worker=None
        self.replacements+=1
        if self.replacements>2:raise process.Failure({'status':'FAIL','exception_class':'ObserverReplacementBudgetExhausted','operation':'observer_recovery'})
    def close(self):
        if self.worker:self.worker.close();self.worker=None
