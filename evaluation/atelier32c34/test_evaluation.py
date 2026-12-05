"""Focused checks for the reference study; fixtures are not human labels."""
import copy
import inspect
import json
import math
import tempfile
import unittest
from pathlib import Path

from evaluation.atelier32c1.dataset import load
from .reference import judge, query_reference, ranking_metrics
from .report import (BUNDLE, CAPTURE, REPLAY, FULL, allocation_audit, fault_study,
                     metric_row, paired_ablation, personalization_study, read_jsonl,
                     svg_bars, validate_predictions, verified_inputs)
from evaluation.atelier32c2.core import replay_signal


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.p = {'id': 1, 'is_visible': True, 'stock': 3, 'price_vnd': '100.00',
                  'attributes': {'category': 1, 'material': 2, 'gemstone': 3}, 'reviews': {}}
        self.intent = {'form': {'category': '1'}, 'budget_vnd': None, 'stone_policy': 'unspecified_or_requested'}

    def test_rule_has_no_rank_or_score_inputs(self):
        self.assertEqual(list(inspect.signature(judge).parameters), ['product', 'intent', 'reviews_enabled'])
        a = judge(self.p, self.intent)
        changed = {**self.p, 'text': 'perfect style', 'name': 'stone free',
                   'content': 0, 'semantic': 1, 'kg': 1, 'behavior': 1, 'hybrid': 1, 'rank': 1}
        self.assertEqual(a, judge(changed, self.intent))
        self.assertEqual(a['hard_state'], 'known_match')
        self.assertEqual(a['subjective_relevance'], 'unjudged')

    def test_decimal_boundary_zero_and_mismatch(self):
        self.intent['budget_vnd'] = '100'
        self.assertEqual(judge(self.p, self.intent)['hard_state'], 'known_match')
        self.intent['budget_vnd'] = '99.99'
        self.assertEqual(judge(self.p, self.intent)['hard_state'], 'mismatch')
        self.intent['budget_vnd'] = '0'
        self.assertEqual(judge(self.p, self.intent)['hard_state'], 'mismatch')

    def test_taxonomy_absence_differs_from_conflict(self):
        self.intent['form']['material'] = '4'
        self.assertEqual(judge(self.p, self.intent)['hard_state'], 'mismatch')
        del self.p['attributes']['material']
        r = judge(self.p, self.intent)
        self.assertEqual(r['hard_state'], 'insufficient_evidence')
        self.assertIsNone(r['hard_gain'])

    def test_availability_and_unknown_both_retained(self):
        self.p['is_visible'] = False
        self.intent['form']['ring-size-1'] = '14'
        r = judge(self.p, self.intent)
        self.assertEqual(r['hard_state'], 'mismatch')
        self.assertEqual({c['state'] for c in r['checks']}, {'mismatch', 'known_match', 'insufficient_evidence'})

    def test_positive_nonexhaustive_review_and_feature_flag(self):
        self.intent['form']['style'] = 'minimalist'
        self.p['reviews']['Style:classic'] = {'source_ref': 'TEST'}
        self.assertEqual(judge(self.p, self.intent, True)['hard_state'], 'insufficient_evidence')
        self.p['reviews']['Style:minimalist'] = {'source_ref': 'TEST'}
        self.assertEqual(judge(self.p, self.intent, False)['hard_state'], 'insufficient_evidence')
        self.assertEqual(judge(self.p, self.intent, True)['hard_state'], 'known_match')

    def test_stone_free_requires_positive_structured_proof(self):
        self.intent['stone_policy'] = 'without_stones'
        self.p['attributes'].pop('gemstone')
        self.p['name'] = 'stone-free ring'
        self.assertEqual(judge(self.p, self.intent)['hard_state'], 'insufficient_evidence')
        self.p['verified_stone_free'] = False
        self.assertEqual(judge(self.p, self.intent)['hard_state'], 'mismatch')
        self.p['verified_stone_free'] = True
        self.assertEqual(judge(self.p, self.intent)['hard_state'], 'known_match')

    def test_structure_independent_of_scenario_family(self):
        for field in ('ring-size-1', 'necklace-length', 'wrist-size', 'earring-lock', 'unknown-future-field'):
            with self.subTest(field=field):
                intent = copy.deepcopy(self.intent)
                intent['form'][field] = 'TEST'
                self.assertEqual(judge(self.p, intent)['hard_state'], 'insufficient_evidence')

    def test_subjective_is_separate_and_unjudged(self):
        self.intent['form']['theme'] = 'nature'
        r = judge(self.p, self.intent)
        self.assertEqual(r['hard_state'], 'known_match')
        self.assertEqual(r['subjective_requested_fields'], ['theme'])
        self.assertEqual(r['subjective_relevance'], 'unjudged')

    def test_hand_computed_binary_metrics_and_short_list(self):
        labels = {1: {'hard_state': 'known_match'}, 2: {'hard_state': 'mismatch'},
                  3: {'hard_state': 'known_match'}, 4: {'hard_state': 'known_match'}}
        r = ranking_metrics([2, 1], labels, 3)
        self.assertAlmostEqual(r['precision_at_k'], 1 / 3)
        self.assertAlmostEqual(r['recall_at_k'], 1 / 3)
        self.assertAlmostEqual(r['ndcg_at_k'], (1 / math.log2(3)) / (1 + 1 / math.log2(3) + .5))
        self.assertEqual(ranking_metrics([], labels, 5), dict.fromkeys(r, 0.0))

    def test_unknown_never_becomes_negative_or_pool_recall(self):
        labels = {1: {'hard_state': 'known_match'}, 2: {'hard_state': 'insufficient_evidence'}}
        self.assertFalse(query_reference(labels)['catalog_labels_complete'])
        self.assertEqual(query_reference(labels)['reference_state'], 'known_match')
        self.assertTrue(all(v is None for v in ranking_metrics([1], labels, 1).values()))
        labels[2]['hard_state'] = 'known_match'
        self.assertEqual(ranking_metrics([1], labels, 1)['recall_at_k'], .5)
        labels = {1: {'hard_state': 'mismatch'}}
        self.assertEqual(query_reference(labels)['reference_state'], 'known_no_match')
        self.assertTrue(all(v is None for v in ranking_metrics([], labels, 1).values()))

    def test_scoring_error_is_not_correct_abstention(self):
        self.intent['form']['style'] = 'minimalist'
        labels = {1: judge(self.p, self.intent)}
        s = {'scenario_id': 'TEST', 'split': 'calibration', 'category_id': 1, 'family_id': 'TEST', 'evidence_origin': 'TEST'}
        p = {'product_ids': [], 'status': 'scoring_unavailable', 'variant_id': 'TEST', 'degraded': False, 'component_status': {}}
        self.assertFalse(metric_row(p, s, labels, 5)['correct_reference_abstention'])
        p['status'] = 'no_eligible_candidates'
        self.assertTrue(metric_row(p, s, labels, 5)['correct_reference_abstention'])


class FrozenStudyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenarios = load(BUNDLE / 'scenarios.json')
        cls.catalog = load(BUNDLE / 'catalog.json')
        cls.variants = load(BUNDLE / 'protocol.json')['variants']
        cls.predictions = read_jsonl(REPLAY / 'replay-predictions.jsonl')
        cls.signals = {r['scenario_id']: replay_signal(r) for r in load(CAPTURE / 'captures.json')}

    def test_verified_source_and_pool_hashes(self):
        benchmark, capture, audit = verified_inputs()
        self.assertEqual(benchmark['human_approved_judgments'], 0)
        self.assertEqual(audit['pool_rows'], 1308)
        self.assertEqual(capture['dataset_id'], benchmark['dataset_id'])

    def test_exhaustive_blind_reference_and_splits(self):
        counts = {}
        for s in self.scenarios:
            labels = {p['id']: judge(p, s['intent']) for p in self.catalog}
            self.assertEqual(len(labels), 500)
            state = query_reference(labels)['reference_state']
            counts[state] = counts.get(state, 0) + 1
        self.assertEqual(counts, {'known_match': 76, 'known_no_match': 8, 'insufficient_evidence': 16})
        self.assertEqual(sum(s['split'] == 'calibration' for s in self.scenarios), 40)
        self.assertEqual(sum(s['split'] == 'final' for s in self.scenarios), 60)

    def test_complete_predictions_and_missing_rejection(self):
        validate_predictions(self.predictions, self.scenarios, self.variants, self.catalog)
        for invalid in (self.predictions[:-1], self.predictions + self.predictions[:1]):
            with self.assertRaises(ValueError):
                validate_predictions(invalid, self.scenarios, self.variants, self.catalog)

    def test_prediction_context_weights_and_scope_tamper_rejected(self):
        for key, value in [('context_sha256', 'changed'), ('configured_weights', {}),
                           ('latency_scope', 'serving'), ('scores', [float('nan')] * 5)]:
            with self.subTest(key=key):
                invalid = [{**self.predictions[0], key: value}] + self.predictions[1:]
                with self.assertRaises(ValueError):
                    validate_predictions(invalid, self.scenarios, self.variants, self.catalog)

    def test_allocation_numerator_denominator_and_no_overlap(self):
        rows = allocation_audit(self.scenarios, self.catalog)
        self.assertEqual(sum(r['overlap'] for r in rows), 0)
        self.assertEqual(sum(r['restored_tokens'] for r in rows), 2562)
        self.assertEqual(sum(r['behavior_after_kg'] is None and r['behavior_without_kg'] is not None for r in rows), 5)
        self.assertTrue(all(r['denominator_without_kg'] >= r['denominator_after_kg'] for r in rows))

    def test_simulated_faults_preserve_constraints_and_restore_tokens(self):
        # One cold, one warm, one insufficient-evidence and one known-no-match.
        scenarios = [self.scenarios[i] for i in (0, 3, 8, 7)]
        labels = {s['scenario_id']: {p['id']: judge(p, s['intent']) for p in self.catalog} for s in scenarios}
        rows = fault_study(scenarios, self.catalog, self.signals, self.variants[-1], labels,
                           ['semantic_timeout', 'kg_timeout', 'both_unavailable', 'kg_stale', 'partial_semantic_coverage'])
        self.assertEqual(len(rows), 20)
        self.assertTrue(all(r['fault_is_simulated'] for r in rows))
        self.assertEqual(sum(r['known_violations'] + r['unverified_violations'] for r in rows), 0)
        self.assertTrue(all(not r['scoring_error'] for r in rows))
        semantic_timeout = [r for r in rows if r['fault'] == 'semantic_timeout']
        self.assertTrue(all(r['semantic_missing_candidates'] == r['eligible_count'] for r in semantic_timeout))

    def test_counterfactual_does_not_modify_frozen_intent_or_signals(self):
        s = self.scenarios[3]
        before = json.dumps([s, self.signals[s['scenario_id']]], sort_keys=True)
        rows = personalization_study([s], self.catalog, self.signals, self.variants[-1], self.predictions)
        self.assertEqual(before, json.dumps([s, self.signals[s['scenario_id']]], sort_keys=True))
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0]['personalization_quality_or_lift'])
        self.assertNotEqual(rows[0]['parent_context_sha256'], rows[0]['counterfactual_context_sha256'])

    def test_svg_is_standalone_escaped_vector_artifact(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'chart.svg'
            svg_bars(path, 'Test <reference>', ['A & B'], [('metric', [.5])])
            text = path.read_text(encoding='utf-8')
            self.assertIn('xmlns="http://www.w3.org/2000/svg"', text)
            self.assertIn('Test &lt;reference&gt;', text)
            self.assertIn('A &amp; B', text)
            self.assertNotIn('https://', text)


if __name__ == '__main__':
    unittest.main()
