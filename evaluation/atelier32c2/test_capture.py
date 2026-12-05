"""Focused tests use synthetic SIGNAL fixtures; no labels, live services or models."""
import ast
import copy
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest

from evaluation.atelier32c1.dataset import digest,load,save,verify_bundle
from shared.atelier_ranking import deduplicate_evidence,kg_score
from .capture import BUNDLE,HERE,SOURCE,finalize,index_check
from .core import compare_snapshot,cosine,graph_snapshot_check,remap,replay_signal,request_for,scope,validate_capture
from .audit import verify_graph_paths,verify_run,file_hash
from evaluation.atelier32c1.runner import replay


class CaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshot=load(SOURCE);cls.catalog=cls.snapshot['catalog']
        cls.scenario=next(s for s in load(BUNDLE/'scenarios.json') if s['family_id']=='warm_open')

    def fixture(self):
        s=self.scenario
        scoped=scope(s,self.catalog)
        allowed=scoped['candidates']
        history=[e for e in deduplicate_evidence(s['evidence']) if 'product_id' in e]
        by_id={p['id']:p for p in self.catalog}
        e=history[0];seed=by_id[e['product_id']]
        p=next(p for p in allowed if p['id']!=seed['id'] and p['attributes']['material']==seed['attributes']['material'])
        path={'evidence_key':e['key'],'source':e['source'],'candidate_product_id':p['id'],
              'source_product_id':e['product_id'],'dimension':'material','value':p['attributes']['material'],
              'degree':2,'token':e['key']+':material','attribute_id':'SYNTHETIC_TEST',
              'provenance':{'left':{'projection_owner':'lumiere-products-v1'},'right':{'projection_owner':'lumiere-products-v1'}}}
        value={'score':kg_score([path],len(history)),'consumed_tokens':[path['token']],
               'full_paths':[path],'paths':[path],'provenance_verified':True}
        value['capture_sha256']=digest({'paths':value['full_paths'],'score':value['score'],'tokens':value['consumed_tokens']})
        row={k:s[k] for k in ('scenario_id','dataset_id','context_sha256','split')}
        row.update({'semantic':{str(p['id']):0.},'kg':{str(p['id']):value},
                    'status':{'semantic':'partial_evidence','kg':'partial_evidence'},
                    'scope_sha256':digest(scoped),'capture_kind':'SYNTHETIC_TEST_ONLY'})
        row['capture_sha256']=digest(row)
        return row

    def test_snapshot_mismatch_not_coerced(self):
        self.assertTrue(compare_snapshot(self.snapshot,self.snapshot)['matches'])
        for field in ('catalog','profiles','reviews_enabled','alembic_revision'):
            live=copy.deepcopy(self.snapshot)
            live[field]=[] if isinstance(live[field],list) else 'changed'
            self.assertFalse(compare_snapshot(self.snapshot,live)['matches'])

    def test_scope_and_suppression_exact(self):
        s=self.scenario
        request=scope(s,self.catalog)
        self.assertEqual(request['query'],s['query_text'])
        self.assertEqual(request['suppressed_dimensions'],['category'])
        self.assertTrue(all(p['attributes']['category']==s['category_id'] for p in request['candidates']))
        for s in load(BUNDLE/'scenarios.json'):
            if s['family_id'] in ('budget_zero','stone_free','missing_structure'):
                self.assertEqual(scope(s,self.catalog)['candidates'],[])

    def test_namespace_and_request_roundtrip_no_fake_anchors(self):
        s=self.scenario
        binding={'graph_key':'00000000-0000-0000-0000-000000000001','fingerprint':digest('test'),
                 'keys':{e['key']:digest(['original',e['key']]) for e in s['evidence']}}
        request=request_for(s,self.catalog,binding)
        reverse={v:k for k,v in binding['keys'].items()}
        self.assertEqual({a['evidence_key'] for a in remap(request['anchors'],reverse)},
                         {e['key'] for e in deduplicate_evidence(s['evidence']) if 'product_id' in e})
        token=next(iter(binding['keys']))
        self.assertEqual(remap(binding['keys'][token]+':material',reverse),token+':material')
        cold=next(s for s in load(BUNDLE/'scenarios.json') if s['family_id']=='cold_category')
        self.assertEqual(request_for(cold,self.catalog,None)['anchors'],[])
        with self.assertRaisesRegex(ValueError,'binding'): request_for(self.scenario,self.catalog,None)

    def test_graph_missing_is_not_mismatch_or_valid_zero(self):
        rows=[{'id':p['id'],'attributes':{d:[v] for d,v in p['attributes'].items()}} for p in self.catalog]
        self.assertTrue(graph_snapshot_check(self.catalog,rows)['compatible'])
        missing=graph_snapshot_check(self.catalog,rows[:-1])
        self.assertTrue(missing['compatible']);self.assertEqual(len(missing['missing_product_ids']),1)
        wrong=copy.deepcopy(rows);wrong[0]['attributes']['material']=[-1]
        self.assertFalse(graph_snapshot_check(self.catalog,wrong)['compatible'])
        self.assertFalse(graph_snapshot_check(self.catalog,rows+[rows[0]])['compatible'])

    def test_index_identity_mismatch_and_missing_points(self):
        good={'points':[{'id':p['id'],'payload':{'ProductID':p['id']}} for p in self.catalog]}
        self.assertTrue(index_check(good,self.catalog)['compatible'])
        missing=copy.deepcopy(good);missing['points'].pop()
        self.assertEqual(len(index_check(missing,self.catalog)['missing_product_ids']),1)
        wrong=copy.deepcopy(good);wrong['points'][0]['payload']['ProductID']=-1
        self.assertFalse(index_check(wrong,self.catalog)['compatible'])

    def test_capture_hash_context_and_scope_guards(self):
        row=self.fixture();self.assertTrue(validate_capture(row,self.scenario,self.catalog))
        for field in ('capture_sha256','context_sha256','scope_sha256'):
            wrong=copy.deepcopy(row);wrong[field]='bad'
            with self.assertRaises(ValueError): validate_capture(wrong,self.scenario,self.catalog)
        wrong=copy.deepcopy(row);wrong['semantic']['-1']=.5
        with self.assertRaisesRegex(ValueError,'scope'): validate_capture(wrong,self.scenario,self.catalog)

    def test_partial_keeps_zero_score_and_finite_scores_only(self):
        row=self.fixture();pid=next(iter(row['semantic']))
        self.assertEqual(row['semantic'][pid],0.)
        adapted=replay_signal(row)
        self.assertEqual(adapted['status']['semantic'],'available')
        self.assertEqual(adapted['capture_status']['semantic'],'partial_evidence')
        self.assertEqual(adapted['origin_capture_sha256'],row['capture_sha256'])
        self.assertNotIn('capture_sha256',adapted)
        for value in (float('nan'),float('inf'),-.1,1.1,True):
            wrong=copy.deepcopy(row);wrong['semantic'][pid]=value
            with self.assertRaises(ValueError): validate_capture(wrong,self.scenario,self.catalog)

    def test_missing_source_does_not_emit_zero(self):
        row=self.fixture()
        row['semantic']={};row['status']['semantic']='timeout'
        row['capture_sha256']=digest({k:v for k,v in row.items() if k!='capture_sha256'})
        self.assertTrue(validate_capture(row,self.scenario,self.catalog))
        wrong=copy.deepcopy(row);wrong['semantic']={'1':0}
        with self.assertRaises(ValueError): validate_capture(wrong,self.scenario,self.catalog)

    def test_full_path_score_and_anchor_taxonomy_provenance_guards(self):
        row=self.fixture()
        for field,value in [('score',.999),('provenance_verified',False),('consumed_tokens',['invented:material'])]:
            wrong=copy.deepcopy(row);next(iter(wrong['kg'].values()))[field]=value
            with self.assertRaises(ValueError): validate_capture(wrong,self.scenario,self.catalog)
        wrong=copy.deepcopy(row);path=next(iter(wrong['kg'].values()))['full_paths'][0]
        path['source_product_id']=-1
        with self.assertRaises(ValueError): validate_capture(wrong,self.scenario,self.catalog)

    def test_ablation_returns_kg_tokens_and_partial_scores_survive(self):
        row=self.fixture();variants=load(BUNDLE/'protocol.json')['variants']
        full=replay(self.scenario,self.catalog,variants[-1],replay_signal(row))
        without=next(v for v in variants if v['variant_id']=='content+semantic+behavior')
        ablated=replay(self.scenario,self.catalog,without,replay_signal(row))
        pid=int(next(iter(row['kg'])))
        a=next(a for a in full['allocation'] if a['product_id']==pid)
        b=next(a for a in ablated['allocation'] if a['product_id']==pid)
        self.assertEqual(a['component_scores']['semantic'],0.)
        self.assertTrue(a['kg_consumed_tokens'])
        self.assertFalse(set(a['kg_consumed_tokens']) & set(a['behavior_used_tokens']))
        self.assertTrue(set(a['kg_consumed_tokens'])<=set(b['behavior_used_tokens']))

    def test_cosine_numeric_replay(self):
        self.assertEqual(cosine([1,0],[1,0]),1)
        self.assertEqual(cosine([1,0],[0,1]),0)
        self.assertEqual(cosine([1,0],[-1,0]),-1)
        for a,b in [([0,0],[1,0]),([1],[1,0]),([float('nan')],[1])]:
            with self.assertRaises(ValueError): cosine(a,b)

    def test_source_drift_discards_valid_signals(self):
        raw=self.fixture();raw.update({'errors':{},'timings':{},'serving_admission':{},'graph_trace':[]})
        converted=finalize(raw,self.scenario,self.catalog,{}, {'semantic':False,'kg':False},{})
        self.assertEqual(converted['semantic'],{});self.assertEqual(converted['kg'],{})
        self.assertEqual(set(converted['status'].values()),{'snapshot_mismatch'})
        raw['semantic']={};raw['kg']={};raw['status']={'semantic':'timeout','kg':'unavailable'}
        failed=finalize(raw,self.scenario,self.catalog,{}, {'semantic':False,'kg':False},{})
        self.assertEqual(failed['status'],{'semantic':'timeout','kg':'unavailable'})
        raw=self.fixture();raw.update({'errors':{},'timings':{},'serving_admission':{},'graph_trace':[]})
        unverified=finalize(raw,self.scenario,self.catalog,{}, {'semantic':False,'kg':False},{},
                            {'semantic':'timeout','kg':'unavailable'})
        self.assertEqual(unverified['status'],{'semantic':'timeout','kg':'unavailable'})

    def test_worker_syntax_resource_limits_and_state_classification(self):
        source=(HERE/'ai_worker.py').read_text(encoding='utf-8');tree=ast.parse(source)
        function=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='exception_status')
        class Stale(RuntimeError): pass
        namespace={'engine':SimpleNamespace(GraphStale=Stale),'CaptureTimeout':TimeoutError}
        exec(compile(ast.Module(body=[function],type_ignores=[]),'test_status','exec'),namespace)
        self.assertEqual(namespace['exception_status'](Stale()),'stale')
        self.assertEqual(namespace['exception_status'](TimeoutError()),'timeout')
        self.assertEqual(namespace['exception_status'](RuntimeError()),'unavailable')
        self.assertIn('HF_HUB_OFFLINE',source);self.assertIn('os.nice(19)',source)
        self.assertIn('default_access_mode=READ_ACCESS',source);self.assertIn('self.tx.rollback()',source)
        self.assertIn('local_files_only=True',(ROOT_PATH/'AI/jewelry_agents/retrieval.py').read_text(encoding='utf-8'))

    def test_history_quantity_type_degree_and_edge_provenance_proofs(self):
        row=self.fixture();path=next(iter(row['kg'].values()))['full_paths'][0]
        expected=[{'product_id':e['product_id'],'evidence_key':e['key'],'source':e['source'],
                   'quantity':e['quantity'],'relationship':'PURCHASED' if e['source']=='delivered_paid' else 'FAVORITED',
                   'product_owner':'lumiere-products-v1'} for e in self.scenario['evidence'] if 'product_id' in e]
        row['graph_trace']=[{'rows':expected}]
        graph=[{'id':pid,'facts':[{'attribute_id':path['attribute_id'],'relationship':'MADE_OF',
                                  'provenance':path['provenance'][side]}]}
               for pid,side in [(path['source_product_id'],'left'),(path['candidate_product_id'],'right')]]
        self.assertEqual(verify_graph_paths(row,self.scenario,graph),1)
        for field in ('quantity','relationship','source'):
            wrong=copy.deepcopy(row);wrong['graph_trace'][0]['rows'][0][field]='wrong'
            with self.assertRaisesRegex(ValueError,'history'): verify_graph_paths(wrong,self.scenario,graph)
        wrong=copy.deepcopy(graph);wrong[0]['facts'][0]['provenance']={'projection_owner':'wrong'}
        with self.assertRaises(ValueError): verify_graph_paths(row,self.scenario,wrong)

    def test_artifact_and_archived_adapter_fingerprints(self):
        with tempfile.TemporaryDirectory() as tmp:
            run=Path(tmp);(run/'adapter-source').mkdir()
            (run/'captures.json').write_text('[]',encoding='utf-8')
            (run/'adapter-source/fixture.py').write_text('pass\n',encoding='utf-8')
            save(run/'capture-manifest.json',{'dataset_id':self.scenario['dataset_id'],
                 'files':{'captures.json':file_hash(run/'captures.json')},
                 'adapter_code_sha256':{'fixture.py':file_hash(run/'adapter-source/fixture.py')}})
            self.assertEqual(verify_run(run)['dataset_id'],self.scenario['dataset_id'])
            (run/'captures.json').write_text('[0]',encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'artifact'): verify_run(run)

    def test_original_bundle_is_unchanged(self):
        self.assertEqual(verify_bundle(BUNDLE)['dataset_id'],'3e2d6018a941d1e419096f6026b7cc42acaf15919af003e41a38f157a7b2fc04')
        for p in HERE.glob('*.py'): ast.parse(p.read_text(encoding='utf-8'))


ROOT_PATH=HERE.parents[1]
if __name__=='__main__': unittest.main()
