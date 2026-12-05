"""No-service numeric replay, 15 ablations, allocation audit and UNLABELED pool draft."""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path

from evaluation.atelier32c1.dataset import digest,load,save,verify_bundle
from evaluation.atelier32c1.runner import replay
from .core import cosine,graph_snapshot_check,replay_signal,validate_capture

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
BUNDLE=ROOT/'evaluation/atelier32c1/data/benchmark-v1'
RELATION={'category':'BELONGS_TO','material':'MADE_OF','gemstone':'HAS_GEMSTONE','collection':'IN_COLLECTION','brand':'HAS_BRAND'}


def file_hash(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify_run(run):
    manifest=load(run/'capture-manifest.json')
    for name,expected in manifest['files'].items():
        if Path(name).name!=name or file_hash(run/name)!=expected:
            raise ValueError('Capture artifact fingerprint differs: '+name)
    for name,expected in manifest['adapter_code_sha256'].items():
        if Path(name).name!=name or file_hash(run/'adapter-source'/name)!=expected:
            raise ValueError('Archived capture adapter fingerprint differs')
    if manifest['dataset_id']!=verify_bundle(BUNDLE)['dataset_id']:
        raise ValueError('Capture dataset mismatch')
    return manifest


def verify_graph_paths(row,scenario,graph):
    if not row['kg']: return 0
    expected=sorted([{'product_id':e['product_id'],'evidence_key':e['key'],'source':e['source'],
                     'quantity':e['quantity'],'relationship':'PURCHASED' if e['source']=='delivered_paid' else 'FAVORITED',
                     'product_owner':'lumiere-products-v1'} for e in scenario['evidence'] if 'product_id' in e],key=digest)
    history=[r for q in row['graph_trace'] for r in q['rows'] if 'quantity' in r and 'product_owner' in r]
    if sorted(history,key=digest)!=expected:
        raise ValueError('Frozen history type/source/quantity proof differs')
    snapshots={p['id']:p for p in graph}
    degree={}
    for p in graph:
        for f in p['facts']:
            if f['provenance'].get('projection_owner')!='lumiere-products-v1': continue
            degree.setdefault((f['attribute_id'],f['relationship']),set()).add(p['id'])
    count=0
    for value in row['kg'].values():
        for path in value['full_paths']:
            relation=RELATION[path['dimension']]
            if path['degree']!=len(degree[(path['attribute_id'],relation)]):
                raise ValueError('Degree differs from frozen graph topology')
            for pid,side in [(path['source_product_id'],'left'),(path['candidate_product_id'],'right')]:
                matches=[f for f in snapshots[pid]['facts'] if f['attribute_id']==path['attribute_id'] and f['relationship']==relation
                         and f['provenance']==path['provenance'][side]]
                if len(matches)!=1:
                    raise ValueError('Path edge provenance differs from frozen graph')
            count+=1
    return count


def audit(run,output):
    run=Path(run);output=Path(output)
    manifest=verify_run(run)
    output.mkdir(parents=True,exist_ok=False)
    scenarios=load(BUNDLE/'scenarios.json');catalog=load(BUNDLE/'catalog.json')
    config=load(BUNDLE/'protocol.json');captures=load(run/'captures.json')
    by_sid={r['scenario_id']:r for r in captures}
    if len(captures)!=100 or set(by_sid)!={s['scenario_id'] for s in scenarios}:
        raise ValueError('Incomplete capture scope')
    identities=load(run/'source-identities.json')
    index=identities['sources']['index']['snapshot']
    points={p['id']:p for p in index['points']}
    vectors={v['query']:v for v in load(run/'query-vectors.json')}
    graph=identities['sources']['graph']['snapshot']
    if not graph_snapshot_check(catalog,graph)['compatible']:
        if any(r['kg'] for r in captures): raise ValueError('Scored mismatched graph snapshot')
    semantic_count=0;max_error=0.;path_count=0
    pool={s['scenario_id']:{} for s in scenarios}
    replay_count=0;four_scenarios=0;four_candidates=0;returned_to_behavior=0;repeat_match=True
    full_name='content+semantic+kg+behavior';without_kg='content+semantic+behavior'
    with (output/'replay-predictions.jsonl').open('x',encoding='utf-8',newline='\n') as predictions, \
         (output/'allocation-ablation.jsonl').open('x',encoding='utf-8',newline='\n') as allocations:
        for s in scenarios:
            row=by_sid[s['scenario_id']]
            validate_capture(row,s,catalog)
            if row['semantic']:
                query=vectors[s['query_text']]
                if digest(query['vector'])!=query['sha256']:
                    raise ValueError('Query vector fingerprint differs')
                for pid,score in row['semantic'].items():
                    point=points[int(pid)]
                    if point['payload']['ProductID']!=int(pid): raise ValueError('Qdrant point identity differs')
                    expected=max(0.,min(1.,(cosine(query['vector'],point['vector'])+1)/2))
                    error=abs(score-expected);max_error=max(max_error,error)
                    if error>1e-5: raise ValueError('Semantic vector replay differs')
                    semantic_count+=1
            path_count+=verify_graph_paths(row,s,graph)
            results={}
            for variant in config['variants']:
                result=replay(s,catalog,variant,replay_signal(row))
                results[variant['variant_id']]=result
                if any(set(a['kg_consumed_tokens']) & set(a['behavior_used_tokens']) for a in result['allocation']):
                    raise ValueError('Double-counted KG/Behavior evidence')
                for pid in result['product_ids']:
                    pool[s['scenario_id']].setdefault(pid,[]).append(variant['variant_id'])
                archived={k:v for k,v in result.items() if k!='allocation'}
                archived['allocation_sha256']=digest(result['allocation'])
                archived['topk_allocation']=[a for a in result['allocation'] if a['product_id'] in result['product_ids']]
                predictions.write(json.dumps(archived,ensure_ascii=False,sort_keys=True,allow_nan=False)+'\n')
                replay_count+=1
            full=results[full_name];ablated=results[without_kg]
            available=[a for a in full['allocation'] if all(v is not None for v in a['component_scores'].values())]
            four_scenarios+=bool(available);four_candidates+=len(available)
            no_kg={a['product_id']:a for a in ablated['allocation']}
            for a in full['allocation']:
                b=no_kg[a['product_id']]
                if set(b['behavior_used_tokens'])!=set(a['behavior_available_tokens_without_kg']):
                    raise ValueError('Without-KG ablation did not recompute Behavior denominator')
                returned_to_behavior+=len(set(b['behavior_used_tokens'])-set(a['behavior_used_tokens']))
            repeated=replay(s,catalog,config['variants'][-1],replay_signal(row))
            for key in ('product_ids','scores','allocation'):
                repeat_match=repeat_match and repeated[key]==full[key]
            allocations.write(json.dumps({'scenario_id':s['scenario_id'],'split':s['split'],
                'full':full['allocation'],'without_kg':ablated['allocation']},ensure_ascii=False,sort_keys=True)+'\n')
            # Pool proposal: rank union + five eligible holdouts + two other catalog items.
            eligible=sorted(full['allocation'],key=lambda a:digest([3202,s['scenario_id'],a['product_id']]))
            holdouts=[a['product_id'] for a in eligible if a['product_id'] not in pool[s['scenario_id']]][:5]
            for pid in holdouts: pool[s['scenario_id']][pid]=['deterministic_eligible_holdout']
            controls=[p for p in sorted(catalog,key=lambda p:digest([3202,s['scenario_id'],'control',p['id']]))
                      if p['id'] not in pool[s['scenario_id']]][:2]
            for p in controls: pool[s['scenario_id']][p['id']]=['deterministic_catalog_control_UNLABELED']
    if not repeat_match: raise ValueError('Offline replay is not deterministic')
    with (output/'pool-review.DRAFT.csv').open('x',encoding='utf-8',newline='') as handle:
        fields=['scenario_id','split','dataset_id','product_id','relevance','status','reviewer_id','rationale','evidence_refs']
        writer=csv.DictWriter(handle,fieldnames=fields,lineterminator='\n');writer.writeheader()
        for s in scenarios:
            for pid in sorted(pool[s['scenario_id']],key=lambda pid:digest([3202,s['scenario_id'],pid])):
                writer.writerow({'scenario_id':s['scenario_id'],'split':s['split'],'dataset_id':s['dataset_id'],
                                 'product_id':pid,'relevance':'','status':'awaiting_human_review','reviewer_id':'','rationale':'','evidence_refs':''})
    save(output/'pool-membership.INTERNAL.json',pool)
    summary={'dataset_id':manifest['dataset_id'],'capture_manifest_sha256':file_hash(run/'capture-manifest.json'),
             'semantic_scores_recomputed':semantic_count,'semantic_max_abs_error':max_error,
             'kg_full_paths_reverified':path_count,'replays':replay_count,'variants':15,'scenarios':100,
             'scenarios_with_four_components_in_a_candidate':four_scenarios,
             'candidate_rows_with_four_components':four_candidates,
             'tokens_restored_to_behavior_when_kg_disabled':returned_to_behavior,
             'kg_behavior_token_overlap':0,'deterministic_repeat':repeat_match,
             'pool_rows':sum(map(len,pool.values())),'pool_scenarios':len(pool),
             'pool_policy':'DRAFT next phase: top5 union of 15 fixed variants + up to5 eligible holdouts +2 catalog controls; seed3202',
             'human_judgments':0,'weights_tuned':False,'quality_evaluated':False,
             'limitation':'Pooled Recall is not catalog Recall; human approval and a next-phase protocol are required',
             'benchmark_v1_unchanged':verify_bundle(BUNDLE)['dataset_id']==manifest['dataset_id']}
    save(output/'audit-manifest.json',{**summary,'files':{p.name:file_hash(p) for p in sorted(output.iterdir())},
                                      'audit_code_sha256':{p.name:file_hash(p) for p in sorted(HERE.glob('*.py'))}})
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();print(json.dumps(audit(args.run,args.output)))


if __name__=='__main__': main()
