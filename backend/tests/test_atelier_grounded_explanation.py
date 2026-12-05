"""Offline trusted assembly replay; no app startup, provider or database."""
import ast
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import socket
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / 'backend')]
from fastapi import HTTPException
from app.services.atelier_explanation import grounded_explanation, CATEGORY_CONTROLS
from shared.atelier_generation_contract import GenerationInput, CreativeDraft, DesignProposal, validate_draft, GEN_VERSION

LIVE = ROOT / '.local-tmp/atelier-phase33b1r-live'
OUTPUT = ROOT / '.local-tmp/atelier-phase33b1g'
MANIFEST = json.loads((LIVE / 'case-manifest.json').read_text(encoding='utf-8'))
RESULT = json.loads((LIVE / 'live-result.json').read_text(encoding='utf-8'))
NAMES = {'material': {1: 'Bạc 925', 2: 'Vàng 10K', 3: 'Vàng 14K', 4: 'Vàng 18K', 5: 'Vàng trắng 18K'},
         'gemstone': {1: 'Diamond', 2: 'Ruby', 3: 'Sapphire', 4: 'Emerald', 5: 'Moissanite', 6: 'CZ'}}


def load_assembly():
    # Execute the real production assembly function; omit imports that initialize DB/app.
    tree = ast.parse((ROOT / 'backend/app/services/atelier_generation.py').read_text(encoding='utf-8'))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in {'assemble_proposal', 'private_field', 'create'}]
    constants = {t.id: ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                 for t in n.targets if isinstance(t, ast.Name) and t.id in {'TTL_SECONDS', 'IMAGES'}}
    namespace = dict(constants, datetime=datetime, timedelta=timedelta, timezone=timezone, uuid=uuid, json=json,
                     GEN_VERSION=GEN_VERSION, DesignProposal=DesignProposal, validate_draft=validate_draft,
                     grounded_explanation=grounded_explanation, HTTPException=HTTPException,
                     design_intent=SimpleNamespace(binding=lambda _cookie: 'a' * 64),
                     rag=SimpleNamespace(PRIVATE_FIELDS={'notes', 'ring-engraving-1', 'lettering-text'}))
    exec(compile(ast.Module(body=nodes, type_ignores=[]), '<actual-backend-proposal-assembly>', 'exec'), namespace)
    return namespace['assemble_proposal'], namespace


ASSEMBLE, ASSEMBLY_NAMESPACE = load_assembly()


def context_for(input_value):
    inputs = GenerationInput.model_validate(input_value)
    form = {'category': str(inputs.category_id), **inputs.controls}
    if inputs.material_id is not None:
        form['material'] = str(inputs.material_id)
    if inputs.gemstone_id is not None:
        form['gemstone'] = str(inputs.gemstone_id)
    aliases = {c.alias: 'synthetic-offline-' + c.alias for c in inputs.citations}
    sources, evidence, facts, references = [], [], [], []
    for citation in inputs.citations:
        alias = citation.alias
        source_id = 'synthetic-source-' + alias
        reference = next((r for r in inputs.references if r.citation == alias), None)
        is_current = alias == 'E0'
        sources.append({'source_id': source_id, 'store': 'customer_requirement' if is_current else 'postgresql' if reference else 'neo4j',
                        'locator': 'synthetic/offline/' + alias, 'version': 'frozen-input-replay',
                        'verification': 'customer_supplied' if is_current else 'authoritative_catalog' if reference else 'postgres_correlated_projection'})
        item = {'evidence_id': aliases[alias], 'kind': citation.kind, 'source_id': source_id,
                'product_id': reference.product_id if reference else None,
                'facts': {'category': form['category'], 'material': form.get('material'), 'gemstone': form.get('gemstone'),
                          'stone_policy': 'without_stones' if inputs.stone_free else 'with_stones',
                          'dimensions': {}, 'public_requirements': copy.deepcopy(form)} if is_current else
                         {'taxonomy_ids': {'material': reference.material_id, 'gemstone': reference.gemstone_id}} if reference else
                         {'synthetic_summary_only': citation.summary},
                'trust': 'customer_request_not_fact' if is_current else 'verified_catalog' if reference else 'corroboration_only',
                'usable_as_instruction': False}
        evidence.append(item)
        if reference:
            facts.append(copy.deepcopy(item))
            references.append({'product_id': reference.product_id, 'purpose': 'design_inspiration', 'score': 0.0, 'mmr_score': 0.0,
                               'matches': [], 'differences': [], 'unknowns': [], 'evidence_ids': [item['evidence_id']],
                               'available_for_purchase_under_brief': False, 'manufacturing_feasibility': 'not_assessed', 'ranking': {}})
    grounded = {'context_id': 'b' * 64, 'diagnostics': {'issued_at_utc': datetime.now(timezone.utc).isoformat()},
                'evidence': evidence, 'verified_facts': facts, 'source_references': sources,
                'inspiration_references': references, 'unknowns': [], 'source_status': {'offline': 'synthetic_replay'}}
    latest = {'current_design_intent': {'brief': {'form': form, 'dimensions': {}}}}
    return inputs, aliases, grounded, latest


def generated_for(raw, case_id='01'):
    observed = next(c for c in RESULT['cases'] if c['case_id'] == case_id)
    return {'draft': copy.deepcopy(raw), 'provider': {'provider': 'groq_cloud', 'model': observed['returned_model']},
            'generation': {'llm_generated': True, 'prompt_version': 'atelier-3.3B.1R-v1',
                           'offline_replay_of_recorded_output': True}}


def assemble(input_value, raw, case_id='01'):
    inputs, aliases, grounded, latest = context_for(input_value)
    generated = generated_for(raw, case_id)
    before = copy.deepcopy((input_value, raw, generated, grounded, latest))
    result = ASSEMBLE(inputs, aliases, grounded, latest, NAMES,
                      SimpleNamespace(expected_revision=1, strategy='hybrid'), generated, 'offline-synthetic-cookie')
    if (input_value, raw, generated, grounded, latest) != before:
        raise AssertionError('Assembly modified input/raw/evidence')
    return result


class GroundedExplanationTests(unittest.TestCase):
    replay = []

    @classmethod
    def setUpClass(cls):
        cls.network_patches = [patch.object(socket, 'getaddrinfo', side_effect=AssertionError('network forbidden')),
                               patch.object(socket, 'create_connection', side_effect=AssertionError('network forbidden'))]
        for item in cls.network_patches:
            item.start()
            cls.addClassCleanup(item.stop)
        cls.immutable = {name: hashlib.sha256((LIVE / name).read_bytes()).hexdigest() for name in
                         ['live-result.json', 'live-started.json', 'case-manifest.json', 'final-manual-review.json']}

    def base(self, number=1):
        data = copy.deepcopy(MANIFEST['cases'][number - 1]['input'])
        raw = copy.deepcopy(RESULT['cases'][number - 1]['draft_for_review'])
        return data, raw

    def reason(self, data, evidence_extra=None):
        inputs, aliases, grounded, latest = context_for(data)
        if evidence_extra:
            grounded['evidence'].extend(evidence_extra)
        return grounded_explanation(inputs, aliases, grounded['evidence'], NAMES)

    def test_01_six_verbatim_drafts_through_actual_final_assembly(self):
        for fixed, recorded in zip(MANIFEST['cases'], RESULT['cases']):
            with self.subTest(case=recorded['case_id']):
                raw = recorded['draft_for_review']
                proposal = assemble(fixed['input'], raw, recorded['case_id'])
                DesignProposal.model_validate(proposal)
                self.assertEqual(proposal['design_name'], raw['design_name'])
                self.assertEqual(proposal['description'], raw['description'])
                self.assertEqual(proposal['visual_style']['text'], raw['visual_style'])
                self.assertEqual(proposal['material']['id'], raw['material_id'])
                self.assertEqual(proposal['gemstone']['id'], raw['gemstone_id'])
                self.assertEqual(proposal['image_generation_prompt'], raw['image_generation_prompt'])
                self.assertEqual([r['product_id'] for r in proposal['reference_products']], raw['reference_product_ids'])
                self.assertEqual([e['evidence_id'] for e in proposal['evidence_citations']],
                                 ['synthetic-offline-' + a for a in raw['evidence_citations']])
                reason = proposal['personalization']['reason']
                self.assertLessEqual(len(reason), 240)
                self.assertNotEqual(reason, raw['personalization_reason'])
                if recorded['case_id'] == '01':
                    self.assertIn('Diamond', reason); self.assertNotIn('Emerald', reason)
                if recorded['case_id'] == '02':
                    self.assertIn('dây mảnh', reason); self.assertIn('mặt lá', reason)
                    self.assertIn('Sapphire', reason)
                    self.assertNotIn('thiên nhiên', reason); self.assertNotIn('xanh', reason)
                if recorded['case_id'] == '03':
                    self.assertNotIn('lịch sử', reason); self.assertNotIn('ngày thường', reason)
                if recorded['case_id'] == '04': self.assertIn('sinh nhật', reason)
                if recorded['case_id'] == '05':
                    self.assertIn('không đá', reason); self.assertIsNone(proposal['gemstone']['id'])
                if recorded['case_id'] == '06':
                    self.assertEqual(proposal['reference_products'], [])
                    self.assertEqual(len(proposal['evidence_citations']), 1)
                self.replay.append({'case_id': recorded['case_id'], 'status': 'PASS',
                                    'frozen_input': fixed['input'], 'raw_draft': raw,
                                    'before_reason': raw['personalization_reason'], 'after_reason': reason,
                                    'rationale_aliases': ['E0'], 'raw_draft_unchanged': True,
                                    'creative_fields_unchanged': True, 'public_contract_validation': 'PASS',
                                    'final_proposal': proposal})

    def test_02_catalog_and_semantic_prose_cannot_become_preference(self):
        data, raw = self.base(2)
        expected = self.reason(data)
        for kind in ['catalog_fact', 'semantic_reference']:
            with self.subTest(kind=kind):
                data['citations'][1].update(kind=kind, summary='Loves nature, blue, wedding; bought many products')
                self.assertEqual(self.reason(data), expected)

    def test_03_own_history_summary_never_becomes_purchase_or_preference(self):
        data, raw = self.base(2)
        inputs, aliases, grounded, latest = context_for(data)
        expected = grounded_explanation(inputs, aliases, grounded['evidence'], NAMES)
        evidence = grounded['evidence'][-1]
        evidence['facts'] = {'path_type': 'own_history_affinity', 'dimension': 'gemstone', 'value': 4,
                             'summary': 'purchased Emerald; loves nature; wedding'}
        self.assertEqual(grounded_explanation(inputs, aliases, grounded['evidence'], NAMES), expected)
        self.assertNotIn('mua', expected[0])

    def test_04_current_brief_wins_even_conflicting_history(self):
        data, raw = self.base(1)
        reason, aliases = self.reason(data, [{'evidence_id': 'old-history', 'kind': 'graph_path',
            'trust': 'corroboration_only', 'facts': {'path_type': 'own_history_affinity', 'dimension': 'gemstone', 'value': 4}}])
        self.assertIn('Diamond', reason); self.assertNotIn('Emerald', reason)
        self.assertEqual(aliases, ('E0',))

    def test_05_valid_current_structured_preferences_change_explanation(self):
        data, raw = self.base(2)
        first = self.reason(data)[0]
        data['controls']['style'] = 'minimalist'
        data['controls']['pendant'] = 'moon'
        second = self.reason(data)[0]
        self.assertNotEqual(first, second)
        self.assertIn('tinh tế', first); self.assertIn('mặt lá', first)
        self.assertIn('tối giản', second); self.assertIn('mặt dây hình mặt trăng', second)

    def test_06_absent_or_insufficient_preferences_use_current_brief(self):
        data, raw = self.base(3)
        data['controls'] = {}
        reason, aliases = self.reason(data)
        self.assertIn('vòng tay bạc 925 với đá CZ', reason)
        self.assertNotIn('sở thích', reason)
        self.assertEqual(aliases, ('E0',))

    def test_07_ignore_private_unknown_and_unselected_other_controls(self):
        data, raw = self.base(2)
        expected = self.reason(data)
        data['controls'].update({'notes': 'LOVE_NATURE_BLUE_PRIVATE', 'lettering-text': 'PRIVATE_LETTERS',
                                 'occasion-description': 'wedding', 'theme-description': 'PRIVATE_THEME',
                                 'occasion': 'other'})
        data['private_fields_retained_locally'] = ['notes', 'lettering-text', 'occasion-description']
        self.assertEqual(self.reason(data), expected)

    def test_08_missing_wrong_or_stale_current_evidence_rejected(self):
        data, raw = self.base(2)
        for fault in ['missing', 'catalog', 'duplicate', 'stale']:
            with self.subTest(fault=fault):
                inputs, aliases, grounded, latest = context_for(data)
                if fault == 'missing': aliases.pop('E0')
                elif fault == 'catalog': grounded['evidence'][0]['kind'] = 'catalog_fact'
                elif fault == 'duplicate': grounded['evidence'].append(copy.deepcopy(grounded['evidence'][0]))
                elif fault == 'stale': grounded['evidence'][0]['facts']['public_requirements']['pendant'] = 'moon'
                with self.assertRaises(ValueError): grounded_explanation(inputs, aliases, grounded['evidence'], NAMES)

    def test_09_existing_raw_validation_is_not_relaxed_or_repaired(self):
        data, raw = self.base(1)
        for key, value in [('material_id', 1), ('gemstone_id', 4), ('evidence_citations', ['E99']),
                           ('description', 'Giá chế tác 5000 đồng.'),
                           ('image_generation_prompt', 'A ring box on white.'),
                           ('personalization_reason', 'Kỷ niệm ngày đặc biệt.')]:
            with self.subTest(field=key):
                candidate = copy.deepcopy(raw); candidate[key] = value
                before = copy.deepcopy(candidate)
                with self.assertRaises(ValueError): assemble(data, candidate)
                self.assertEqual(candidate, before)

    def test_10_length_unicode_and_closed_control_vocabulary(self):
        data, raw = self.base(4)
        for field in CATEGORY_CONTROLS[3]:
            from app.schemas.design_brief import CHOICES
            data['controls'][field] = max(CHOICES[field], key=len)
        reason, aliases = self.reason(data)
        self.assertTrue(1 <= len(reason) <= 240)
        self.assertIn('sinh nhật', reason)
        self.assertEqual(reason.encode('utf-8').decode('utf-8'), reason)
        self.assertNotIn('\ufffd', reason)

    def test_11_no_selected_material_or_gemstone_does_not_claim_them(self):
        data, raw = self.base(3)
        data['material_id'] = None; data['gemstone_id'] = None
        reason, _ = self.reason(data)
        self.assertNotIn('bạc', reason); self.assertNotIn('CZ', reason)

    def test_12_model_rationale_and_case_identifiers_not_used_as_source(self):
        data, raw = self.base(2)
        before = assemble(data, raw)['personalization']['reason']
        raw['personalization_reason'] = 'Thích màu xanh và yêu thiên nhiên.'
        self.assertEqual(assemble(data, raw)['personalization']['reason'], before)
        # Synthetic ID changes do not drive the explanation; only closed requirements do.
        data['references'][0]['product_id'] = 888888
        raw['reference_product_ids'] = [888888]
        self.assertEqual(assemble(data, raw)['personalization']['reason'], before)

    def test_13_public_schemas_and_frozen_evidence_unchanged(self):
        before = json.loads((OUTPUT / 'preservation-before.json').read_text(encoding='utf-8'))
        for name in ['shared/atelier_generation_contract.py', 'shared/atelier_rag_contract.py']:
            self.assertEqual(hashlib.sha256((ROOT / name).read_bytes()).hexdigest(), before['protected_sha256'][name])
        # Provider integration may change the AI module; the frozen hardened prompt must remain exact.
        tree = ast.parse((ROOT / 'AI/atelier_generation.py').read_text(encoding='utf-8'))
        system = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                      and any(isinstance(t, ast.Name) and t.id == 'SYSTEM' for t in n.targets))
        self.assertEqual(hashlib.sha256(system.encode('utf-8')).hexdigest(), RESULT['source_identity']['SYSTEM']['sha256'])
        for name, digest in self.immutable.items():
            self.assertEqual(hashlib.sha256((LIVE / name).read_bytes()).hexdigest(), digest)

    def test_14_explicit_nature_and_blue_only_when_actually_selected(self):
        data, raw = self.base(2)
        first = self.reason(data)[0]
        data['controls'].update(theme='nature', color='blue')
        second = self.reason(data)[0]
        self.assertNotIn('thiên nhiên', first); self.assertNotIn('xanh', first)
        self.assertIn('chủ đề thiên nhiên', second); self.assertIn('màu xanh dương', second)
        self.assertNotIn('yêu thiên nhiên', second)

    def test_15_actual_create_path_uses_assembly_and_retains_disabled_gate(self):
        data, raw = self.base(2)
        inputs, aliases, grounded, latest = context_for(data)
        generated = generated_for(raw, '02')
        before = copy.deepcopy(generated)
        namespace = ASSEMBLY_NAMESPACE
        mocks = {'time': time, '_request_lock': threading.Lock(), 'current_snapshot': Mock(return_value=latest),
                 'provider_status': Mock(return_value={'generation_enabled': True}),
                 'rag': SimpleNamespace(PRIVATE_FIELDS=set(), retrieve=Mock(return_value=grounded)),
                 'RetrievalRequest': SimpleNamespace, 'verify_fresh': Mock(return_value=latest),
                 'taxonomy': Mock(return_value=(NAMES, 'offline-taxonomy-hash')),
                 'make_model_input': Mock(return_value=(inputs, aliases)), 'check_ttl': Mock(),
                 'ai_request': Mock(return_value=generated)}
        request = SimpleNamespace(expected_revision=1, strategy='hybrid', session_binding='a' * 64, variation=0)
        with patch.dict(namespace, mocks):
            proposal = namespace['create'](SimpleNamespace(rollback=Mock()), object(), 'offline-cookie', request)
            self.assertIn('mặt lá', proposal['personalization']['reason'])
            self.assertNotIn('thiên nhiên', proposal['personalization']['reason'])
            mocks['ai_request'].assert_called_once_with('generate', inputs.model_dump())
            self.assertEqual(generated, before)
            grounded['evidence'][0]['facts']['public_requirements']['pendant'] = 'moon'
            with self.assertRaises(HTTPException) as caught:
                namespace['create'](SimpleNamespace(rollback=Mock()), object(), 'offline-cookie', request)
            self.assertEqual(caught.exception.status_code, 503)
            mocks['provider_status'].return_value = {'generation_enabled': False}
            mocks['ai_request'].reset_mock(); mocks['rag'].retrieve.reset_mock()
            with self.assertRaises(HTTPException) as caught:
                namespace['create'](SimpleNamespace(rollback=Mock()), object(), 'offline-cookie', request)
            self.assertEqual(caught.exception.status_code, 503)
            mocks['ai_request'].assert_not_called(); mocks['rag'].retrieve.assert_not_called()

    def test_16_exact_legacy_assembly_diff_is_only_rationale_and_classification(self):
        # Compare with the actual pre-change assembly block; do not reproduce its fields in test logic.
        source = ast.parse((OUTPUT / 'atelier_generation.before.py').read_text(encoding='utf-8'))
        create = next(n for n in source.body if isinstance(n, ast.FunctionDef) and n.name == 'create')
        statements = next(n for n in create.body if isinstance(n, ast.Try)).body
        start = next(i for i, n in enumerate(statements) if isinstance(n, ast.Assign)
                     and any(isinstance(t, ast.Name) and t.id == 'form' for t in n.targets))
        end = next(i for i in range(start, len(statements)) if isinstance(statements[i], ast.Expr)
                   and isinstance(statements[i].value, ast.Call) and isinstance(statements[i].value.func, ast.Attribute)
                   and statements[i].value.func.attr == 'rollback')
        current = ast.parse((ROOT / 'backend/app/services/atelier_generation.py').read_text(encoding='utf-8'))
        function = copy.deepcopy(next(n for n in current.body if isinstance(n, ast.FunctionDef) and n.name == 'assemble_proposal'))
        function.name = 'legacy_assemble'
        function.body = [ast.parse("draft = validate_draft(generated['draft'], inputs)").body[0],
                         *copy.deepcopy(statements[start:end]), ast.Return(value=ast.Name(id='proposal', ctx=ast.Load()))]
        namespace = dict(ASSEMBLY_NAMESPACE)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])), '<actual-legacy-assembly>', 'exec'), namespace)
        for fixed, observed in zip(MANIFEST['cases'], RESULT['cases']):
            with self.subTest(case=observed['case_id']):
                inputs, aliases, grounded, latest = context_for(fixed['input'])
                arguments = (inputs, aliases, grounded, latest, NAMES,
                             SimpleNamespace(expected_revision=1, strategy='hybrid'),
                             generated_for(observed['draft_for_review'], observed['case_id']), 'offline-cookie')
                previous, updated = namespace['legacy_assemble'](*arguments), ASSEMBLE(*arguments)
                for proposal in [previous, updated]:
                    proposal.pop('proposal_id'); proposal.pop('issued_at_utc')
                    proposal['personalization'].pop('reason'); proposal['personalization'].pop('classification')
                self.assertEqual(previous, updated)


class CountingResult(unittest.TextTestResult):
    subtests = 0
    def addSubTest(self, test, subtest, err):
        self.subtests += 1
        super().addSubTest(test, subtest, err)


if __name__ == '__main__':
    log = io.StringIO()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(GroundedExplanationTests)
    result = unittest.TextTestRunner(stream=log, verbosity=2, resultclass=CountingResult).run(suite)
    (OUTPUT / 'targeted-tests.txt').write_text(log.getvalue(), encoding='utf-8')
    summary = {'status': 'PASS' if result.wasSuccessful() else 'FAIL', 'tests': result.testsRun,
               'subtests': result.subtests, 'failures': len(result.failures), 'errors': len(result.errors),
               'provider_calls': 0, 'database_used': False, 'network_blocked': True,
               'assembly': 'AST-loaded exact production assemble_proposal, not a copied implementation',
               'synthetic_server_context': 'E0 structured facts derived from frozen input; catalog reference stubs wrapped in existing Evidence/ReferenceItem schemas; no invented own-history mapping'}
    (OUTPUT / 'test-summary.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    if result.wasSuccessful():
        with (OUTPUT / 'offline-replay.json').open('w', encoding='utf-8') as handle:
            json.dump({'phase': '3.3B.1G', 'status': 'PASS', 'raw_llm_manual_history': {'PASS': 5, 'FAIL': 1},
                       'cases': GroundedExplanationTests.replay, 'provider_calls': 0}, handle, ensure_ascii=False, indent=2)
    print(json.dumps(summary))
    if not result.wasSuccessful(): print(log.getvalue())
    sys.exit(0 if result.wasSuccessful() else 1)
