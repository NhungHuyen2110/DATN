"""Bounded, single-flight capture. No deployment, API request, or source writes.

All private identity bindings are pipe-only and are discarded before artifacts.
"""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess

from evaluation.atelier32c1.dataset import digest, load, save, verify_bundle
from .core import compare_snapshot, graph_snapshot_check, remap, request_for, scope, validate_capture

ROOT=Path(__file__).resolve().parents[2]
HERE=Path(__file__).resolve().parent
BUNDLE=ROOT/'evaluation/atelier32c1/data/benchmark-v1'
SOURCE=ROOT/'evaluation/atelier32c1/data/source_snapshot.json'
AI='lumiere-rebuild-test-ai-api-1'
API='lumiere-rebuild-test-business-api-1'
CODE_PATHS=('AI/atelier_retrieval.py','AI/jewelry_agents/retrieval.py','shared/atelier_contract.py','shared/atelier_ranking.py')


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def docker_python(container,source,payload=None,timeout=35):
    if payload is None:
        command=['python','-B','-'];data=source.encode()
    else:
        command=['python','-B','-c',"import json,sys; p=json.load(sys.stdin); exec(compile(p.pop('worker_source'),'atelier32c2_ephemeral_worker','exec'), {'PAYLOAD':p})"]
        data=json.dumps({**payload,'worker_source':source}).encode()
    result=subprocess.run(['docker','exec','-i','-e','PYTHONDONTWRITEBYTECODE=1','-e','PYTHONPATH=/srv:/srv/AI',container,*command],
                          input=data,capture_output=True,timeout=timeout)
    if result.returncode:
        # Never log private stderr, credentials, user IDs or raw key mappings.
        raise RuntimeError(f'Read-only worker failed: exit {result.returncode}; no private output logged')
    try:
        return json.loads(result.stdout)
    except (json.JSONDecodeError,UnicodeDecodeError):
        raise RuntimeError('Worker protocol invalid; private stdout suppressed') from None


@contextmanager
def single_flight():
    directory=HERE/'runs';directory.mkdir(exist_ok=True)
    with (directory/'.capture.lock').open('a+b') as handle:
        handle.seek(0);handle.write(b'1');handle.flush();handle.seek(0)
        if __import__('os').name=='nt':
            import msvcrt
            msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        try:
            yield
        finally:
            handle.seek(0)
            if __import__('os').name=='nt': msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)
            else: fcntl.flock(handle,fcntl.LOCK_UN)


def index_check(snapshot,catalog):
    expected={p['id'] for p in catalog}
    ids=[p['id'] for p in snapshot['points']]
    bad=[p['id'] for p in snapshot['points'] if type(p['id']) is not int or p['payload'].get('ProductID')!=p['id']]
    return {'compatible':not bad and len(ids)==len(set(ids)) and not(set(ids)-expected),
            'invalid_identity_point_ids':bad,'missing_product_ids':sorted(expected-set(ids)),
            'extra_point_ids':sorted(set(ids)-expected,key=str),
            'benchmark_time_index_identity':'not_recorded_in_benchmark_v1'}


def finalize(raw,scenario,catalog,bindings,barriers,identities,barrier_failure_status=None):
    binding=bindings.get(scenario['profile_id'])
    reverse={value:key for key,value in binding['keys'].items()} if binding else {}
    raw=remap(raw,reverse)
    row={k:scenario[k] for k in ('scenario_id','dataset_id','context_sha256','split')}
    row.update({k:raw[k] for k in ('semantic','kg','status','errors','timings','serving_admission','graph_trace')})
    row.update({'scenario_origin':scenario['scenario_origin'],'evidence_origin':scenario['evidence_origin'],
                'cold_start':not scenario['evidence'], 'has_observed_history':bool(binding),
                'scope_sha256':digest(scope(scenario,catalog)),
                'candidate_ids':[p['id'] for p in scope(scenario,catalog)['candidates']],
                'source_identity':identities, 'capture_kind':'actual_phase32b_read_only',
                'captured_at_utc':datetime.now(timezone.utc).isoformat(), 'quality_evaluated':False})
    for component in ('semantic','kg'):
        if not barriers[component]:
            row[component]={}
            # An unavailable source is not proof that its data changed. Preserve
            # the original failure; invalidate usable scores with the barrier reason.
            if row['status'][component] in ('available','partial_evidence','missing_index_evidence'):
                state=(barrier_failure_status or {}).get(component,'snapshot_mismatch')
                row['status'][component]=state
                row['errors'][component]='SourceChangedDuringCapture' if state=='snapshot_mismatch' else 'SourceStabilityUnverified'
    for value in row['kg'].values():
        value['provenance_verified']=True
        value['capture_sha256']=digest({'paths':value['full_paths'],'score':value['score'],'tokens':sorted(value['consumed_tokens'])})
    row['candidate_states']={component:{str(pid):('valid_zero' if (values[str(pid)] if component=='semantic' else values[str(pid)]['score'])==0 else 'valid_nonzero')
        if str(pid) in values else ('missing_point' if component=='semantic' else 'missing_graph_evidence')
        if row['status'][component] in ('available','partial_evidence','missing_index_evidence') else row['status'][component]
        for pid in row['candidate_ids']} for component,values in [('semantic',row['semantic']),('kg',row['kg'])]}
    row['capture_sha256']=digest(row)
    validate_capture(row,scenario,catalog)
    return row


def capture(destination,mode='capture'):
    manifest=verify_bundle(BUNDLE)
    frozen=load(SOURCE);scenarios=load(BUNDLE/'scenarios.json');catalog=frozen['catalog']
    destination=Path(destination).resolve()
    if not destination.is_relative_to((HERE/'runs').resolve()) or destination.exists():
        raise ValueError('Use a new output directory under evaluation/atelier32c2/runs')
    with single_flight():
        destination.mkdir(parents=True)
        adapter_hashes={p.name:file_hash(p) for p in sorted(HERE.glob('*.py'))}
        code_directory=destination/'adapter-source';code_directory.mkdir()
        for name in adapter_hashes:
            with (code_directory/name).open('xb') as handle: handle.write((HERE/name).read_bytes())
        start_manifest_hash=file_hash(BUNDLE/'manifest.json')
        print('Reading PostgreSQL snapshot in READ ONLY transaction...',flush=True)
        before=docker_python(API,(HERE/'pg_worker.py').read_text(encoding='utf-8'))
        comparison=compare_snapshot(frozen,before['snapshot'])
        save(destination/'postgres-check.before.json',comparison)
        print('Snapshot comparison: '+('match' if comparison['matches'] else 'MISMATCH'),flush=True)
        bindings={b['profile_id']:b for b in before['bindings']}
        expected_hashes={name:file_hash(ROOT/name) for name in CODE_PATHS}
        print('Reading bounded graph/index identities...',flush=True)
        inspection=docker_python(AI,(HERE/'ai_worker.py').read_text(encoding='utf-8'),{'mode':'inspect'},timeout=40)
        graph_source=inspection['sources']['graph'];index_source=inspection['sources']['index']
        graph_check=graph_snapshot_check(catalog,graph_source['snapshot']) if graph_source['status']=='available' else {'compatible':False,'source_status':graph_source['status']}
        vector_check=index_check(index_source['snapshot'],catalog) if index_source['status']=='available' else {'compatible':False,'source_status':index_source['status']}
        save(destination/'source-preflight.json',{'graph':graph_check,'index':vector_check,'worker':inspection['worker']})
        if mode=='inspect':
            save(destination/'inspection.json',inspection)
            return {'mode':mode,'snapshot_matches':comparison['matches'],'graph':graph_check,'index':vector_check}
        items=[]
        for s in scenarios:
            binding=bindings.get(s['profile_id'])
            # Never force a missing/changed live owner onto another snapshot profile.
            if s['profile_id'] and (not binding or not comparison['fields']['profiles']['matches']):
                request={**scope(s,catalog),'anchors':[],'graph_key':None,'profile_fingerprint':None,'components':['semantic','kg']}
            else:
                request=request_for(s,catalog,binding)
            items.append({'scenario_id':s['scenario_id'],'request':request,
                          'projection_fresh':bool(binding and binding['projection_fresh']),
                          'history_expected':[{'product_id':e['product_id'],'evidence_key':binding['keys'][e['key']],
                             'source':e['source'],'relationship':'PURCHASED' if e['source']=='delivered_paid' else 'FAVORITED',
                             'quantity':e['quantity'],'product_owner':'lumiere-products-v1'}
                             for e in s['evidence'] if binding and 'product_id' in e and e['key'] in binding['keys']],
                          'graph_compatible':graph_check['compatible']})
        print('Capturing serially with one CPU/thread and cached model only...',flush=True)
        raw=docker_python(AI,(HERE/'ai_worker.py').read_text(encoding='utf-8'),{
            'mode':'capture','items':items,'snapshot_matches':comparison['matches'],
            'expected_source_hashes':expected_hashes,
            'expected_graph_sha256':graph_source.get('sha256'),
            'expected_index_sha256':index_source.get('sha256'),
            'index_compatible':vector_check['compatible']},timeout=260)
        after=docker_python(API,(HERE/'pg_worker.py').read_text(encoding='utf-8'))
        after_check=compare_snapshot(frozen,after['snapshot'])
        save(destination/'postgres-check.after.json',after_check)
        stable_pg=comparison['matches'] and after_check['matches']
        barriers={component:stable_pg and raw['sources'][source]['status']=='available' and
                  raw['sources'][source].get('sha256')==raw['sources'][source].get('after_sha256')
                  for component,source in [('semantic','index'),('kg','graph')]}
        barrier_failure_status={}
        for component,source in [('semantic','index'),('kg','graph')]:
            state=raw['sources'][source]
            if not stable_pg: reason='snapshot_mismatch'
            elif state['status']!='available': reason=state['status']
            elif 'after_sha256' not in state: reason='timeout' if 'Timeout' in state.get('after_error_type','') else 'unavailable'
            else: reason='snapshot_mismatch'
            barrier_failure_status[component]=reason
        identities={'model_sha256':digest(raw.get('model_identity')),
                    'index_sha256':raw['sources']['index'].get('sha256'),
                    'graph_sha256':raw['sources']['graph'].get('sha256'),
                    'algorithm_sha256':digest(raw['worker']['source_hashes'])}
        by_sid={r['scenario_id']:r for r in raw['records']}
        if set(by_sid)!={s['scenario_id'] for s in scenarios}:
            raise ValueError('Incomplete capture; no successful manifest issued')
        records=[finalize(by_sid[s['scenario_id']],s,catalog,bindings,barriers,identities,barrier_failure_status) for s in scenarios]
        # Strip raw keys from ALL public trace records; no graph keys appear in returned rows.
        save(destination/'captures.json',records)
        save(destination/'source-identities.json',{'sources':raw['sources'],'model':raw.get('model_identity'),
             'model_status':raw.get('model_status'),'model_error_type':raw.get('model_error_type'),
             'worker':raw['worker'],'barriers':barriers,
             'model_identity_limitation':'Benchmark-v1 did not record a vector/model identity at its creation time'})
        save(destination/'query-vectors.json',raw.get('query_vectors',[]))
        from .core import replay_signal
        save(destination/'replay-signals.json',[replay_signal(r) for r in records])
        summary={'dataset_id':manifest['dataset_id'],'scenarios':len(records),
                 'capture_status_counts':{c:dict(Counter(r['status'][c] for r in records)) for c in ('semantic','kg')},
                 'semantic_scores':sum(len(r['semantic']) for r in records),
                 'kg_scores':sum(len(r['kg']) for r in records),
                 'kg_zero_scores':sum(v['score']==0 for r in records for v in r['kg'].values()),
                 'full_paths':sum(len(v['full_paths']) for r in records for v in r['kg'].values()),
                 'scenarios_with_both_remote_scores':sum(bool(r['semantic']) and bool(r['kg']) for r in records),
                 'snapshot_matches_before_after':stable_pg,'source_barriers':barriers,
                 'benchmark_manifest_unchanged':file_hash(BUNDLE/'manifest.json')==start_manifest_hash,
                 'human_approved_judgments':0,'weights_tuned':False,'quality_evaluated':False}
        verify_bundle(BUNDLE)
        if any(file_hash(HERE/name)!=expected for name,expected in adapter_hashes.items()):
            raise ValueError('Adapter source changed during capture')
        save(destination/'capture-manifest.json',{**summary,
             'files':{p.name:file_hash(p) for p in sorted(destination.iterdir()) if p.is_file()},
             'adapter_code_sha256':adapter_hashes})
        return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--mode',choices=['inspect','capture'],default='capture')
    args=parser.parse_args()
    print(json.dumps(capture(args.output,args.mode),ensure_ascii=False))


if __name__=='__main__':
    main()
