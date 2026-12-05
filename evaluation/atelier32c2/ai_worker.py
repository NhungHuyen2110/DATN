"""Ephemeral low-priority read-only worker, sent over stdin; never installed.

PAYLOAD is supplied by capture.py. All retrieval/scoring functions come from the
unchanged serving source. Only this separate process owns the model and drivers.
"""
import os
os.environ.update({'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','HF_HUB_DISABLE_TELEMETRY':'1',
                   'TOKENIZERS_PARALLELISM':'false','OMP_NUM_THREADS':'1','MKL_NUM_THREADS':'1',
                   'OPENBLAS_NUM_THREADS':'1','CUDA_VISIBLE_DEVICES':'','PYTHONDONTWRITEBYTECODE':'1'})
import hashlib
import importlib.metadata
import json
import math
from pathlib import Path
import resource
import signal
import time
import threading
import urllib.request

os.nice(19)
affinity = sorted(os.sched_getaffinity(0))
os.sched_setaffinity(0,{affinity[-1]})
resource.setrlimit(resource.RLIMIT_CPU,(100,105))

from neo4j import READ_ACCESS, Query
from jewelry_agents import retrieval
import atelier_retrieval as engine
from shared.atelier_contract import SignalsRequest


class CaptureTimeout(TimeoutError):
    pass


def timeout_handler(signum, frame):
    raise CaptureTimeout('Read-only source time budget exceeded')


signal.signal(signal.SIGALRM,timeout_handler)
watchdog=threading.Timer(235,lambda:os._exit(124))
watchdog.daemon=True
watchdog.start()


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def read_hash(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda:handle.read(1024*1024),b''):
            h.update(chunk)
    return h.hexdigest()


def health():
    try:
        with urllib.request.urlopen('http://127.0.0.1:8000/health/semantic',timeout=.5) as response:
            state=json.load(response)
        return {'reachable':True,'ready':bool(state.get('ready')),
                'busy':any(state.get(k,{}).get('busy',False) for k in ('dense_admission','graph_admission'))}
    except Exception:
        return {'reachable':False,'ready':False,'busy':False}


def graph_snapshot():
    with retrieval.get_graph_driver().session(default_access_mode=READ_ACCESS) as session:
        rows=session.run(Query('''MATCH (p:Product) WHERE p.projection_owner=$owner AND coalesce(p.is_deleted,false)=false
          OPTIONAL MATCH (p)-[r]->(a) WHERE r.projection_owner IN $owners
          RETURN p.product_id AS id,elementId(p) AS element_id,
          {name:p.name,stock:p.stock,is_visible:p.is_visible,sale_price:p.sale_price_decimal} AS properties,
          collect({relationship:type(r),attribute_id:elementId(a),attribute:properties(a),provenance:properties(r)}) AS facts
          ORDER BY id,element_id''',timeout=3),owner=engine.CATALOG_OWNER,
          owners=[engine.CATALOG_OWNER,engine.REVIEW_OWNER]).data()
    for row in rows:
        values={}
        row['facts']=sorted(row['facts'],key=digest)
        for fact in row['facts']:
            relation=engine.ATTRS.get(fact['relationship'])
            if relation and relation[0] not in ('Style','Audience') and fact['provenance'].get('projection_owner')==engine.CATALOG_OWNER:
                values.setdefault(relation[0],[]).append(fact['attribute'].get(relation[1]))
        row['attributes']={k:sorted(v) for k,v in values.items()}
    return rows


def index_snapshot():
    from qdrant_client import QdrantClient
    client=QdrantClient(url=retrieval.QDRANT_URL,timeout=3)
    info=client.get_collection(retrieval.QDRANT_COLLECTION)
    config=info.config.model_dump(mode='json')
    if info.points_count>1000:
        raise ValueError('Index exceeds bounded capture budget')
    points=[];offset=None
    while True:
        batch,offset=client.scroll(retrieval.QDRANT_COLLECTION,limit=100,offset=offset,with_payload=True,with_vectors=True)
        for p in batch:
            payload=p.payload or {}
            points.append({'id':p.id,'vector':p.vector,'payload':{k:payload[k] for k in ('ProductID','ProductName') if k in payload},
                           'payload_sha256':digest(payload)})
        if offset is None:
            break
        time.sleep(.05)
    client.close()
    return {'collection':retrieval.QDRANT_COLLECTION,'config':config,'points':sorted(points,key=lambda p:str(p['id'])),
            'points_count':len(points),'configured_model':retrieval.EMBEDDING_MODEL,
            'configured_revision':os.getenv('EMBEDDING_REVISION') or None}


class BufferedResult:
    def __init__(self,rows): self.rows=rows
    def data(self): return self.rows
    def single(self):
        if len(self.rows)>1: raise engine.GraphStale('Ambiguous graph customer identity')
        return self.rows[0] if self.rows else None


class ReadSession:
    def __init__(self,driver,trace,expected): self.driver,self.trace,self.expected=driver,trace,expected
    def __enter__(self):
        self.session=self.driver.session(default_access_mode=READ_ACCESS,fetch_size=500)
        self.tx=self.session.begin_transaction(timeout=5)
        return self
    def __exit__(self,*args):
        self.tx.rollback();self.tx.close();self.session.close()
    def run(self,query,**params):
        text=query.text if isinstance(query,Query) else query
        # No arbitrary statements: the unchanged B graph() supplies MATCH reads only.
        if not text.lstrip().startswith(('MATCH ','UNWIND ')) or any(word in text.upper().split() for word in ('CREATE','DELETE','MERGE','SET','REMOVE','CALL','LOAD')):
            raise ValueError('Only fixed read queries are admitted')
        if 'RETURN p.product_id AS id,r.evidence_key AS key,r.source AS source' in text:
            proof_query='''MATCH (c:AtelierCustomer {graph_key:$key})-[r:FAVORITED|PURCHASED]->(p:Product)
              WHERE r.projection_owner=$owner RETURN p.product_id AS product_id,r.evidence_key AS evidence_key,
              r.source AS source,type(r) AS relationship,r.quantity AS quantity,p.projection_owner AS product_owner'''
            proof=self.tx.run(proof_query,key=params['key'],owner='atelier-phase31').data()
            self.trace.append({'query_sha256':hashlib.sha256(proof_query.encode()).hexdigest(),'rows':proof})
            if sorted(proof,key=digest)!=sorted(self.expected,key=digest):
                raise engine.GraphStale('History source/type/quantity differs from frozen snapshot')
        rows=self.tx.run(text,**params).data()
        self.trace.append({'query_sha256':hashlib.sha256(text.encode()).hexdigest(),'rows':rows})
        return BufferedResult(rows)


class ReadDriver:
    def __init__(self,driver,trace,expected): self.driver,self.trace,self.expected=driver,trace,expected
    def session(self): return ReadSession(self.driver,self.trace,self.expected)


def model_identity(model):
    from huggingface_hub import try_to_load_from_cache
    name=retrieval.EMBEDDING_MODEL
    repo=name if '/' in name else 'sentence-transformers/'+name
    cached=try_to_load_from_cache(repo,'modules.json',revision=os.getenv('EMBEDDING_REVISION') or 'main')
    if not isinstance(cached,str):
        raise RuntimeError('Cannot establish cached model identity without downloading')
    directory=Path(cached).parent
    files={}
    for p in sorted(directory.rglob('*')):
        if p.is_file():
            files[str(p.relative_to(directory))]={'sha256':read_hash(p),'bytes':p.stat().st_size}
    if not files or not any(name.endswith(('.safetensors','.bin')) for name in files):
        raise RuntimeError('Cached model weight identity missing')
    return {'model':name,'revision_requested':os.getenv('EMBEDDING_REVISION') or None,
            'revision_resolved':directory.name,'dimension':model.get_sentence_embedding_dimension(),
            'files':files,'files_sha256':digest(files),'local_files_only':True,'device':str(model.device)}


def exception_status(exc):
    if isinstance(exc,engine.GraphStale): return 'stale'
    if isinstance(exc,(CaptureTimeout,TimeoutError)) or 'timed out' in str(exc).lower(): return 'timeout'
    return 'unavailable'


def run(payload):
    started=time.monotonic()
    result={'sources':{},'records':[],'worker':{'nice':os.nice(0),'cpu_affinity':list(os.sched_getaffinity(0)),
            'concurrency':1,'threads':1,'cpu_seconds_limit':100,'wall_budget_seconds':210,
            'serving_health_before':health(),'packages':{name:importlib.metadata.version(name) for name in
               ('neo4j','qdrant-client','sentence-transformers','torch','transformers')},
            'source_hashes':{name:read_hash(path) for name,path in {
               'AI/atelier_retrieval.py':engine.__file__,'AI/jewelry_agents/retrieval.py':retrieval.__file__,
               'shared/atelier_contract.py':'/srv/shared/atelier_contract.py',
               'shared/atelier_ranking.py':'/srv/shared/atelier_ranking.py'}.items()}}}
    for name,operation in [('graph',graph_snapshot),('index',index_snapshot)]:
        try:
            signal.alarm(12)
            snapshot=operation()
            result['sources'][name]={'status':'available','snapshot':snapshot,'sha256':digest(snapshot)}
        except Exception as exc:
            result['sources'][name]={'status':exception_status(exc),'error_type':type(exc).__name__,
                                     'error_code':getattr(exc,'code',None)}
        finally:
            signal.alarm(0)
    if payload['mode']=='inspect':
        return result
    # Compare code bytes before loading a model or issuing actual retrieval.
    code_match=result['worker']['source_hashes']==payload['expected_source_hashes']
    model_status='unavailable';query_vectors={};model_error=None
    index_good=(result['sources']['index']['status']=='available' and payload['index_compatible'] and
                result['sources']['index']['sha256']==payload['expected_index_sha256'])
    graph_stable=(result['sources']['graph'].get('sha256')==payload['expected_graph_sha256'])
    if code_match and index_good and payload['snapshot_matches']:
        try:
            signal.alarm(45)
            # One thread/CPU, cached files only. No call to serving API/gates.
            import torch
            torch.set_num_threads(1);torch.set_num_interop_threads(1)
            mem_total=int(Path('/sys/fs/cgroup/memory.max').read_text()) if Path('/sys/fs/cgroup/memory.max').read_text().strip()!='max' else None
            mem_used=int(Path('/sys/fs/cgroup/memory.current').read_text())
            if mem_total and mem_total-mem_used<1200*1024**2:
                raise RuntimeError('Insufficient cgroup memory headroom for isolated encoder')
            _,model=retrieval.get_dense_services()
            model.encode('trang sức')
            result['model_identity']=model_identity(model)
            # This readiness flag belongs solely to this ephemeral process after real initialization.
            retrieval._semantic_intent_ready.set()
            model_status='available'
            original_encode=model.encode
            def recording_encode(text,*args,**kwargs):
                vector=original_encode(text,*args,**kwargs)
                if isinstance(text,str): query_vectors[text]=vector.tolist()
                return vector
            model.encode=recording_encode
        except Exception as exc:
            model_error=type(exc).__name__;model_status=exception_status(exc)
        finally:
            signal.alarm(0)
    result['model_status']=model_status
    result['model_error_type']=model_error
    original_driver=retrieval.get_graph_driver
    for item in payload['items']:
        row={'scenario_id':item['scenario_id'],'semantic':{},'kg':{},'status':{},'errors':{},'graph_trace':[],'timings':{}}
        request=SignalsRequest.model_validate(item['request'])
        admission=health()
        row['serving_admission']=admission
        for name,operation in [('semantic',engine.dense),('kg',engine.graph)]:
            begin=time.perf_counter()
            if not request.candidates:
                state='no_candidates'
            elif not payload['snapshot_matches']:
                state='snapshot_mismatch'
            elif name=='kg' and not request.anchors:
                state='no_evidence'
            elif not code_match:
                state='source_code_mismatch'
            elif name=='kg' and not item['projection_fresh']:
                state='stale'
            elif name=='kg' and (not graph_stable or not item['graph_compatible'] or result['sources']['graph']['status']!='available'):
                state='stale' if result['sources']['graph']['status']=='available' else result['sources']['graph']['status']
            elif name=='semantic' and model_status!='available':
                state=model_status
            elif not admission['reachable'] or not admission['ready'] or admission['busy']:
                state='source_busy' if admission['busy'] else 'serving_not_ready'
            elif retrieval._dense_gate.availability()['busy']:
                # A late dense task may still own its one worker after timeout.
                # Do not overlap a new graph/index request with that task.
                state='source_busy'
            elif time.monotonic()-started>210:
                state='budget_exhausted'
            else:
                try:
                    signal.alarm(3 if name=='semantic' else 5)
                    if name=='kg':
                        raw_driver=original_driver()
                        retrieval.get_graph_driver=lambda:ReadDriver(raw_driver,row['graph_trace'],item['history_expected'])
                    values=operation(request)
                    row[name]=values
                    state=('available' if len(values)==len(request.candidates) else 'partial_evidence') if values else 'missing_index_evidence'
                except Exception as exc:
                    row[name]={};state=exception_status(exc);row['errors'][name]=type(exc).__name__
                finally:
                    signal.alarm(0)
                    retrieval.get_graph_driver=original_driver
            row['status'][name]=state
            row['timings'][name]=time.perf_counter()-begin
        # Full paths (not just the six display paths) are necessary for numeric replay.
        if row['kg']:
            path_rows=[r for entry in row['graph_trace'] for r in entry['rows'] if 'candidate_id' in r]
            degrees={(r['attribute_id'],r['relationship']):r['degree'] for entry in row['graph_trace'] for r in entry['rows'] if 'degree' in r and 'candidate_id' not in r}
            anchors={(a.id,a.evidence_key):a for a in request.anchors};candidates={p.id:p for p in request.candidates}
            for pid,value in row['kg'].items():
                full=[]
                for p in path_rows:
                    if p['candidate_id']!=int(pid): continue
                    p={**p,'degree':degrees[(p['attribute_id'],p['relationship'])]}
                    path=engine.valid_path(p,anchors,candidates,request.suppressed_dimensions)
                    if path: full.append({**path,'attribute_id':p['attribute_id']})
                value['full_paths']=full
        result['records'].append(row)
        time.sleep(.15)
    result['query_vectors']=[{'query':q,'vector':v,'sha256':digest(v)} for q,v in sorted(query_vectors.items())]
    # Before/after source identity is a conservative drift barrier, not a distributed transaction.
    for name,operation in [('graph',graph_snapshot),('index',index_snapshot)]:
        try:
            if retrieval._dense_gate.availability()['busy']:
                raise RuntimeError('Late source task still busy; final stability unverified')
            signal.alarm(12)
            result['sources'][name]['after_sha256']=digest(operation())
        except Exception as exc:
            result['sources'][name]['after_error_type']=type(exc).__name__
        finally:
            signal.alarm(0)
    result['worker']['serving_health_after']=health()
    result['worker']['max_rss_kib']=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    result['worker']['elapsed_seconds']=time.monotonic()-started
    retrieval.close_retrieval_limits();engine.close_atelier_sources()
    return result


if 'PAYLOAD' in globals():
    print(json.dumps(run(PAYLOAD),ensure_ascii=False,allow_nan=False))
