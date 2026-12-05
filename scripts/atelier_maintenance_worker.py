"""Ephemeral stdin-loaded maintenance worker. Stdlib until dependency checks.

Never installed into the container. No application lifespan, model or catalog
operation is imported by semantic observation. One command at a time.
"""
import contextlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import signal
import sys
import threading
import time
import traceback
from urllib.parse import urlsplit

WIRE=sys.stdout
LOCK=threading.Lock()
START=time.monotonic()
SECRETS=[v for k,v in os.environ.items() if len(v)>=8 and any(x in k.upper() for x in ('SECRET','TOKEN','PASSWORD','API_KEY'))]

def redact(value):
    text=str(value)
    for secret in SECRETS:text=text.replace(secret,'<redacted>')
    text=re.sub(r'(?i)(bearer\s+)[^\s\"\x27,}]+',r'\1<redacted>',text)
    text=re.sub(r'(?i)((?:password|secret|api[_-]?key|token)\s*[\"\x27]?\s*[:=]\s*[\"\x27]?)[^\s\"\x27,;}]+',r'\1<redacted>',text)
    text=re.sub(r'([a-z][a-z0-9+.-]*://)[^/@\s]+:[^/@\s]+@',r'\1<redacted>@',text)
    return text

def safe(value):
    if isinstance(value,str):return redact(value)
    if isinstance(value,list):return [safe(x) for x in value]
    if isinstance(value,dict):return {k:safe(v) for k,v in value.items()}
    return value

def emit(event,**value):
    with LOCK:
        WIRE.write(json.dumps(safe({'event':event,'monotonic':time.monotonic(),'wall_time':time.time(),**value}),ensure_ascii=False)+'\n');WIRE.flush()

class LimitedText(io.StringIO):
    def write(self,text):
        if self.tell()+len(text)>1048576:raise OverflowError('Bounded child output exceeded1MiB')
        return super().write(text)

def resources():
    fields={'cpu':'/sys/fs/cgroup/cpu.stat','memory':'/sys/fs/cgroup/memory.current','memory_max':'/sys/fs/cgroup/memory.max',
        'memory_events':'/sys/fs/cgroup/memory.events','pids':'/sys/fs/cgroup/pids.current','pids_max':'/sys/fs/cgroup/pids.max',
        'pid1_status':'/proc/1/status','pid1_sched':'/proc/1/schedstat','network':'/proc/1/net/dev','cpu_pressure':'/proc/pressure/cpu'}
    return {k:Path(p).read_text()[:8192] if Path(p).exists() else None for k,p in fields.items()}

def http_status(role,path,request_id,timeout):
    port=8000 if role=='AI' else 8001
    start=time.monotonic();connection=http.client.HTTPConnection('127.0.0.1',port,timeout=timeout)
    try:
        connection.request('GET',path,headers={'X-Request-ID':request_id,'Connection':'close'})
        response=connection.getresponse();raw=response.read(65537)
        if len(raw)>65536:raise ValueError('Health body exceeds64KiB')
        return {'HTTP':response.status,'body':json.loads(raw),'request_id':response.getheader('x-request-id'),
            'sent_request_id':request_id,'seconds':time.monotonic()-start,'resources':resources()}
    finally:connection.close()

def dependencies(stage):
    # Imports happen ONCE after PID1 semantic readiness, never per poll.
    stage('dependency_import')
    from neo4j import GraphDatabase,Query,READ_ACCESS
    from qdrant_client import QdrantClient
    from jewelry_agents import retrieval as r
    from shared.verified_attributes import CATALOG_OWNER
    stage('vector')
    client=QdrantClient(url=r.QDRANT_URL,timeout=3)
    try:
        info=client.get_collection(r.QDRANT_COLLECTION)
        vector={'points':info.points_count,'dimension':info.config.params.vectors.size,'distance':info.config.params.vectors.distance.value}
        if vector!={'points':500,'dimension':384,'distance':'Cosine'}:raise ValueError('Vector identity mismatch')
    finally:client.close()
    stage('vector_complete',result=vector)
    stage('graph')
    driver=GraphDatabase.driver(r.NEO4J_URI,auth=(r.NEO4J_USERNAME,r.NEO4J_PASSWORD),connection_timeout=3,
        connection_acquisition_timeout=4,max_transaction_retry_time=0)
    try:
        with driver.session(default_access_mode=READ_ACCESS) as session:
            products=session.run(Query('MATCH(p:Product) WHERE p.projection_owner=$owner RETURN count(p) AS n',timeout=3),owner=CATALOG_OWNER).single()['n']
            edges=session.run(Query('MATCH(p:Product)-[r]->() WHERE p.projection_owner=$owner AND r.projection_owner=$owner RETURN count(r) AS n',timeout=3),owner=CATALOG_OWNER).single()['n']
        if products!=500 or edges!=2500:raise ValueError('Graph identity mismatch')
    finally:driver.close()
    stage('graph_complete',result={'products':products,'relationships':edges})
    return {'PASS':True,'vector':vector,'graph':{'products':products,'relationships':edges},'model_load':False,'provider_calls':0,'read_only':True}

def main():
    sys.path[:0]=['/srv','/srv/backend','/srv/AI']
    token=sys.argv[2];lifetime=float(sys.argv[3])
    def expire():
        emit('worker_deadline',exception_class='TimeoutError',timeout_layer='worker_lifetime');os._exit(124)
    watchdog=threading.Timer(lifetime,expire);watchdog.daemon=True;watchdog.start()
    if len(sys.argv)>4:time.sleep(float(sys.argv[4]))
    emit('hello',pid=os.getpid(),process_start=Path('/proc/self/stat').read_text().split()[21] if Path('/proc/self/stat').exists() else None,token=token,
        worker_setup_seconds=time.monotonic()-START,bootstrap_compile_import_ready_seconds=time.monotonic()-globals().get('_interpreter_boot_started',START),model_load=False)
    for line in sys.stdin:
        command=json.loads(line);name=command['operation'];request_id=command['request_id'];started=time.monotonic();current='command_received'
        def stage(label,**value):
            nonlocal current
            current=label;emit('stage',operation=name,request_id=request_id,stage=label,elapsed=time.monotonic()-started,**value)
        def timeout():
            emit('operation_timeout',operation=name,request_id=request_id,stage=current,exception_class='TimeoutError',timeout_layer='child_operation',elapsed=time.monotonic()-started)
            os._exit(124)
        hard=threading.Timer(command.get('hard_seconds',10),timeout);hard.daemon=True;hard.start()
        emit('begin',operation=name,request_id=request_id,stage=current)
        try:
            if name=='close':
                emit('result',operation=name,request_id=request_id,status='PASS',result={'closed':True});break
            elif name in ('semantic','full','business'):
                stage('HTTP_request_start')
                path='/health/semantic' if name=='semantic' else '/health/ready'
                try:result=http_status(command['role'],path,request_id,command['http_timeout'])
                except ConnectionRefusedError as error:result={'observation':'application_not_listening','exception_class':type(error).__name__,'resources':resources()}
                except (TimeoutError,OSError,http.client.HTTPException) as error:result={'observation':'temporarily_unavailable','exception_class':type(error).__name__,'error':redact(str(error)),'resources':resources()}
            elif name=='resources':result=resources()
            elif name=='dependencies':result=dependencies(stage)
            elif name=='python':
                stage('python_execution');output=LimitedText();errors=LimitedText();original=sys.stdin
                try:
                    sys.stdin=io.StringIO(command.get('stdin',''))
                    with contextlib.redirect_stdout(output),contextlib.redirect_stderr(errors):exec(compile(command['code'],'<approved-maintenance-child>','exec'),{'__name__':'__main__'})
                finally:
                    sys.stdin=original
                    if errors.getvalue():emit('python_stderr',operation=name,request_id=request_id,text=errors.getvalue()[-8192:])
                    if output.getvalue():emit('python_stdout',operation=name,request_id=request_id,text=output.getvalue())
                result={'stdout':output.getvalue(),'stderr':errors.getvalue()[-8192:]}
            elif name=='fixture_delay':
                stage('isolated_delay');time.sleep(command['delay']);result={'completed':True}
            elif name=='fixture_status':
                ready=command['elapsed']>=command.get('ready_after',35)
                gate={'available':True,'busy':False,'cooldown_seconds':0}
                result={'HTTP':200 if ready else 503,'body':{'ready':ready,'warming':not ready,'stage':'ready' if ready else 'load_encoder','dense_admission':gate,'graph_admission':gate},'fixture_only':True}
            elif name=='fixture_ready':result={'HTTP':200,'body':{'status':'ready','semantic_intent_ready':True},'fixture_only':True}
            elif name=='fixture_dependencies':result={'PASS':True,'fixture_only':True}
            elif name=='fixture_dependency_failure':
                dependency=command['dependency']
                if dependency not in ('graph','vector'):raise ValueError('Fixture dependency')
                stage(dependency);raise RuntimeError('Isolated '+dependency+' dependency failure')
            elif name=='fixture_nonzero':
                stage('isolated_nonzero');sys.stderr.write('FixtureDependencyError: password=SYNTHETIC_SECRET_CANARY token=SYNTHETIC_SECRET_CANARY\n');sys.stderr.flush();os._exit(23)
            elif name=='fixture_invalid':
                WIRE.write('fixture invalid JSON output\n');WIRE.flush();result={'completed':True}
            else:raise ValueError('Unsupported maintenance operation')
            stage('complete')
            emit('result',operation=name,request_id=request_id,status='PASS',result=result,elapsed=time.monotonic()-started)
        except Exception as error:
            emit('result',operation=name,request_id=request_id,status='FAIL',exception_class=type(error).__name__,error=redact(str(error)),
                stderr=redact(traceback.format_exc())[-8192:],stage=current,elapsed=time.monotonic()-started)
        finally:hard.cancel()
    watchdog.cancel()

if __name__=='__main__':main()
