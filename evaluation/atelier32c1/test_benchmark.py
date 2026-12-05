"""Focused offline tooling tests. Synthetic approvals exist ONLY in temporary fixtures."""
import copy
from collections import Counter
import csv
import json
from pathlib import Path
import tempfile
import unittest

from .dataset import build, digest, eligibility, load, protocol, save, validate_splits, verify_bundle
from .metrics import approved_labels, evaluate, file_hash, quantile, ranking_metrics
from .runner import replay
from .freeze import freeze

HERE = Path(__file__).resolve().parent
BUNDLE = HERE / 'data/benchmark-v1'
SOURCE = HERE / 'data/source_snapshot.json'


class DatasetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenarios = load(BUNDLE/'scenarios.json')
        cls.catalog = load(BUNDLE/'catalog.json')

    def test_distribution_and_real_source_limits(self):
        self.assertEqual(Counter(s['category_id'] for s in self.scenarios), {1:25,2:25,3:25,4:25})
        self.assertEqual(Counter(s['split'] for s in self.scenarios), {'calibration':40,'final':60})
        self.assertEqual(len(self.catalog), 500)
        self.assertEqual(sum(1 for p in self.catalog if p['attributes']['category'] in (1,2,3,4)),347)
        self.assertTrue(all(s['scenario_origin']=='simulated_design_request' for s in self.scenarios))
        self.assertEqual(sum(len(p['evidence']) for p in load(BUNDLE/'evidence.json')),18)

    def test_no_pii_or_cost_fields_exported(self):
        prohibited = {'user_id','graph_key','email','phone','address','cost_price','wholesale_price','notes','password'}
        def check(value):
            if isinstance(value,dict):
                self.assertFalse(prohibited & set(value))
                for child in value.values(): check(child)
            if isinstance(value,list):
                for child in value: check(child)
        check(load(SOURCE))

    def test_split_leakage_guards_profile_family_context(self):
        validate_splits(self.scenarios)
        for field in ('profile_id','leakage_group','context_sha256'):
            rows=copy.deepcopy(self.scenarios)
            first=next(s for s in rows if s['split']=='calibration' and s[field] is not None)
            final=next(s for s in rows if s['split']=='final')
            final[field]=first[field]
            with self.assertRaisesRegex(ValueError,'leakage'):
                validate_splits(rows)

    def test_annotations_are_blank_and_exhaustive(self):
        with (BUNDLE/'relevance.csv').open(encoding='utf-8',newline='') as handle:
            rows=list(csv.DictReader(handle))
        self.assertEqual(len(rows),50000)
        self.assertEqual(len({(r['scenario_id'],r['product_id']) for r in rows}),50000)
        self.assertTrue(all(r['relevance']==r['reviewer_id']=='' and r['status']=='awaiting_human_review' for r in rows))

    def test_byte_reproducible_and_tamper_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            target=Path(tmp)/'bundle'
            build(SOURCE,target)
            for p in target.iterdir():
                self.assertEqual(p.read_bytes(),(BUNDLE/p.name).read_bytes(),p.name)
            verify_bundle(target)
            with (target/'catalog.json').open('a',encoding='utf-8') as handle: handle.write(' ')
            with self.assertRaisesRegex(ValueError,'fingerprint'):
                verify_bundle(target)

    def test_variants_complete_nonempty_subsets_and_loo(self):
        variants=protocol()['variants']
        self.assertEqual(len({tuple(v['components']) for v in variants}),15)
        self.assertEqual(sum(v['ablation_of_full'] for v in variants),4)

    def test_budget_boundary_zero_and_unknown_constraints(self):
        for family in ('budget_zero','budget_below_min','missing_style','missing_structure','stone_free','missing_audience'):
            for s in (r for r in self.scenarios if r['family_id']==family):
                self.assertFalse(any(eligibility(p,s)=='eligible' for p in self.catalog),family)
        for s in (r for r in self.scenarios if r['family_id']=='budget_exact_min'):
            self.assertTrue(any(eligibility(p,s)=='eligible' and p['price_vnd'].split('.')[0]==s['intent']['budget_vnd'] for p in self.catalog))


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.catalog=load(BUNDLE/'catalog.json')
        self.scenarios=load(BUNDLE/'scenarios.json')
        self.full=protocol()['variants'][-1]
        self.warm=next(s for s in self.scenarios if s['family_id']=='warm_open')

    def variant(self,name):
        return next(v for v in protocol()['variants'] if v['variant_id']==name)

    def signal(self):
        p=next(p for p in self.catalog if eligibility(p,self.warm)=='eligible')
        anchor=next(e for e in self.warm['evidence'] if e['source'] in ('wishlist','delivered_paid'))
        return {'scenario_id':self.warm['scenario_id'],'context_sha256':self.warm['context_sha256'],
                'dataset_id':self.warm['dataset_id'],'semantic':{str(p['id']):.8},
                'kg':{str(p['id']):{'score':.5,'consumed_tokens':[anchor['key']+':material'],
                      'provenance_verified':True,'capture_sha256':'synthetic-unit-test-capture'}},
                'status':{'kg':'available','semantic':'available'}},p['id']

    def test_component_baselines_never_enable_fallback(self):
        cold=next(s for s in self.scenarios if s['family_id']=='cold_category')
        for variant in ('semantic','kg','behavior'):
            row=replay(cold,self.catalog,self.variant(variant))
            self.assertEqual(row['product_ids'],[])
            self.assertEqual(row['status'],'scoring_unavailable')
        row=replay(cold,self.catalog,self.variant('content'))
        self.assertTrue(row['product_ids'])
        self.assertEqual(row['component_status']['kg'],'disabled')

    def test_missing_remote_weights_renormalize(self):
        row=replay(self.warm,self.catalog,self.full)
        self.assertTrue(row['degraded'])
        for audit in row['allocation']:
            self.assertEqual(audit['effective_weights']['kg'],0)
            self.assertAlmostEqual(sum(audit['effective_weights'].values()),1)
            self.assertEqual(audit['kg_consumed_tokens'],[])

    def test_kg_allocation_disjoint_and_timeout_returns_behavior_tokens(self):
        signal,pid=self.signal()
        full=replay(self.warm,self.catalog,self.full,signal)
        failed=replay(self.warm,self.catalog,self.full,signal,'kg_timeout')
        no_kg=replay(self.warm,self.catalog,self.variant('behavior'),signal)
        before=next(a for a in full['allocation'] if a['product_id']==pid)
        after=next(a for a in failed['allocation'] if a['product_id']==pid)
        token=before['kg_consumed_tokens'][0]
        self.assertNotIn(token,before['behavior_used_tokens'])
        self.assertIn(token,after['behavior_used_tokens'])
        self.assertIn(token,next(a for a in no_kg['allocation'] if a['product_id']==pid)['behavior_used_tokens'])
        self.assertNotEqual(len(before['behavior_used_tokens']),len(after['behavior_used_tokens']))

    def test_wrong_context_and_unknown_kg_tokens_rejected(self):
        signal,_=self.signal()
        signal['context_sha256']='other'
        with self.assertRaisesRegex(ValueError,'context'):
            replay(self.warm,self.catalog,self.full,signal)
        signal,_=self.signal()
        next(iter(signal['kg'].values()))['consumed_tokens']=['invented:material']
        with self.assertRaisesRegex(ValueError,'tokens'):
            replay(self.warm,self.catalog,self.full,signal)

    def test_hard_constraints_survive_degradation_and_conflicting_history(self):
        for s in self.scenarios:
            if 'conflicting_preferences' in s['tags'] or 'budget' in s['tags']:
                row=replay(s,self.catalog,self.full,fault='both_unavailable')
                by_id={p['id']:p for p in self.catalog}
                self.assertTrue(all(eligibility(by_id[pid],s)=='eligible' for pid in row['product_ids']))
                self.assertFalse(row['constraints_relaxed'])


class MetricsTests(unittest.TestCase):
    def test_approved_fixture_evaluation_freeze_final_and_failures(self):
        # These are SYNTHETIC CONTRACT FIXTURES, never real human judgments.
        # They are generated in an OS temporary directory and never committed/exported.
        with tempfile.TemporaryDirectory() as tmp:
            tmp=Path(tmp)
            scenarios=load(BUNDLE/'scenarios.json')
            catalog=load(BUNDLE/'catalog.json')
            by_sid={s['scenario_id']:s for s in scenarios}
            by_pid={p['id']:p for p in catalog}
            metadata={'reviewer_id':'SYNTHETIC_TEST_A','adjudicator_id':'SYNTHETIC_TEST_B',
                      'reviewed_at_utc':'2026-12-01T00:00:00Z','adjudicated_at_utc':'2026-12-01T00:01:00Z',
                      'status':'human_approved','rationale':'Synthetic contract test ONLY',
                      'evidence_refs':'Temporary fixture, not real human ground truth'}
            for filename in ('query_review.csv','relevance.csv'):
                with (BUNDLE/filename).open(encoding='utf-8',newline='') as handle:
                    reader=csv.DictReader(handle)
                    fields=reader.fieldnames
                    rows=list(reader)
                for row in rows:
                    row.update(metadata)
                    s=by_sid[row['scenario_id']]
                    if filename=='query_review.csv':
                        row['answerability']='answerable' if any(eligibility(p,s)=='eligible' for p in catalog) else (
                            'insufficient_evidence' if 'insufficient_evidence' in s['tags'] else 'no_catalog_match')
                    else:
                        row['relevance']='2' if eligibility(by_pid[int(row['product_id'])],s)=='eligible' else '0'
                with (tmp/filename).open('w',encoding='utf-8',newline='') as handle:
                    writer=csv.DictWriter(handle,fields)
                    writer.writeheader();writer.writerows(rows)
            signoff={'origin':'human_review','dataset_id':scenarios[0]['dataset_id'], 'split':'calibration',
                     'reviewers':['SYNTHETIC_TEST_A','SYNTHETIC_TEST_B'],'approved_by':'SYNTHETIC_TEST_A',
                     'approved_at_utc':'2026-12-01T00:02:00Z',
                     'query_review_sha256':file_hash(tmp/'query_review.csv'),'relevance_sha256':file_hash(tmp/'relevance.csv')}
            save(tmp/'signoff.json',signoff)
            full=protocol()['variants'][-1]
            predictions=[replay(s,catalog,full) for s in scenarios if s['split']=='calibration']
            path=tmp/'predictions.jsonl'
            def write_predictions(rows):
                path.write_text(''.join(json.dumps(row)+'\n' for row in rows),encoding='utf-8')
            def score(split='calibration',lock=None):
                return evaluate(BUNDLE,tmp/'query_review.csv',tmp/'relevance.csv',tmp/'signoff.json',path,split,5,lock)
            write_predictions(predictions)
            report=score()
            metrics=report['variants'][full['variant_id']]['metrics']
            self.assertEqual(metrics['queries'],40)
            self.assertEqual(metrics['correct_abstention_rate'],1)
            self.assertEqual(metrics['constraint_violations'],0)
            self.assertEqual(metrics['retrieval_error_rate'],0)
            save(tmp/'report.json',report)
            freeze(BUNDLE,[tmp/'report.json'],tmp/'lock.json','SYNTHETIC_TEST_A')
            self.assertEqual(load(tmp/'lock.json')['selection_split'],'calibration')
            # Keep failed queries; they reduce coverage/quality and are not correct abstentions.
            changed=copy.deepcopy(predictions)
            nonempty=next(r for r in changed if r['product_ids'])
            nonempty.update(product_ids=[],status='timeout')
            empty=next(r for r in changed if r['status']=='no_eligible_candidates')
            empty['status']='retrieval_error'
            write_predictions(changed)
            error_report=score()['variants'][full['variant_id']]['metrics']
            self.assertEqual(error_report['retrieval_error_rate'],2/40)
            self.assertLess(error_report['correct_abstention_rate'],1)
            for mutation,pattern in [('omit','coverage'),('duplicate','Duplicate'),('context','context')]:
                rows=copy.deepcopy(predictions)
                if mutation=='omit': rows.pop()
                if mutation=='duplicate': rows.append(rows[0])
                if mutation=='context': rows[0]['context_sha256']='stale'
                write_predictions(rows)
                with self.assertRaisesRegex(ValueError,pattern): score()
            signoff['split']='final'
            (tmp/'signoff.json').write_text(json.dumps(signoff),encoding='utf-8')
            write_predictions([replay(s,catalog,full) for s in scenarios if s['split']=='final'])
            with self.assertRaisesRegex(ValueError,'configuration lock'): score('final')
            self.assertEqual(score('final',tmp/'lock.json')['split'],'final')
            with (tmp/'relevance.csv').open('a',encoding='utf-8') as handle: handle.write('\n')
            with self.assertRaisesRegex(ValueError,'hashes'): score('final',tmp/'lock.json')

    def test_hand_computed_metrics_threshold_short_result_and_ndcg(self):
        row=ranking_metrics([3,2,1],{1:3,2:2,3:1,4:0},3)
        self.assertEqual(row['precision_at_k'],2/3)
        self.assertEqual(row['recall_at_k'],1)
        self.assertAlmostEqual(row['ndcg_at_k'],(1+3/1.584962500721156+7/2)/(7+3/1.584962500721156+1/2))
        self.assertEqual(ranking_metrics([1],{1:3,2:2},5)['precision_at_k'],.2)
        self.assertEqual(ranking_metrics([1,2],{1:3,2:2},5)['ndcg_at_k'],1)

    def test_no_answer_not_zero_quality_and_invalid_judgments(self):
        self.assertIsNone(ranking_metrics([],{1:0,2:1},5)['ndcg_at_k'])
        for ids,grades in [([1,1],{1:3}),([2],{1:3}),([],{1:4}),([],{1:True})]:
            with self.assertRaises(ValueError): ranking_metrics(ids,grades,3)
        self.assertEqual(quantile([1,2,3,4,5],.95),5)

    def test_draft_labels_cannot_be_scored_even_with_signoff_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            signoff=Path(tmp)/'signoff.json'
            save(signoff,{'origin':'human_review','dataset_id':load(BUNDLE/'manifest.json')['dataset_id'],
                          'split':'calibration','reviewers':['SYNTHETIC_TEST_A','SYNTHETIC_TEST_B'],
                          'approved_by':'SYNTHETIC_TEST_A','approved_at_utc':'2026-12-01T00:00:00Z',
                          'query_review_sha256':file_hash(BUNDLE/'query_review.csv'),
                          'relevance_sha256':file_hash(BUNDLE/'relevance.csv')})
            with self.assertRaisesRegex(ValueError,'Human-approved'):
                approved_labels(BUNDLE,BUNDLE/'query_review.csv',BUNDLE/'relevance.csv',signoff,'calibration')

    def test_freeze_rejects_final_or_unapproved_reports(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'bad.json'
            save(path,{'split':'final','quality_evaluated':True})
            with self.assertRaisesRegex(ValueError,'calibration'):
                freeze(BUNDLE,[path],Path(tmp)/'lock.json','SYNTHETIC_TEST')


if __name__=='__main__':
    unittest.main()
