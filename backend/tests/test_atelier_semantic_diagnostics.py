"""New fixed-rule classification checks only. Synthetic data, mocked HTTP, no DB."""
import ast,copy,json,pathlib,unittest
from unittest.mock import patch
import httpx
import atelier_groq as groq
import test_atelier_generation_diagnosis as harness
from shared.atelier_generation_diagnostics import SEMANTIC_RULE_CODES, semantic_rejection_code, CODES
from shared.atelier_generation_contract import GenerationInput
from test_atelier_generation import synthetic_content

CANARY=harness.CANARY
ROOT=pathlib.Path(__file__).resolve().parents[2]


class SemanticDiagnosticsTests(unittest.TestCase):
    def setUp(self):self.fixture=harness.GenerationDiagnosisTests('runTest')

    def test_all_fixed_semantic_guards_have_safe_distinct_codes(self):
        tree=ast.parse((ROOT/'shared/atelier_generation_contract.py').read_text(encoding='utf-8'))
        guards=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in {'validate_draft','_validate_personalization'}]
        messages={n.args[0].value for g in guards for n in ast.walk(g) if isinstance(n,ast.Call)
                  and isinstance(n.func,ast.Name) and n.func.id in {'ValueError','SemanticViolation'} and n.args and isinstance(n.args[0],ast.Constant)}
        self.assertEqual(messages,set(SEMANTIC_RULE_CODES))
        self.assertEqual(len(set(SEMANTIC_RULE_CODES.values())),len(messages))
        for message in messages:
            code=semantic_rejection_code(ValueError(message))
            self.assertIn(code,CODES);self.assertTrue(code.startswith('semantic_'))

    def test_unknown_messages_subclasses_and_internal_errors_never_serialize(self):
        class Hostile(ValueError):
            def __str__(self):raise AssertionError('exception strings forbidden')
        for error in [ValueError(CANARY),ValueError('Current material conflict: '+CANARY),ValueError(CANARY,1),Hostile(CANARY)]:
            with self.subTest(kind=type(error).__name__):
                self.assertEqual(semantic_rejection_code(error),'semantic_validation_rejected')
        self.assertEqual(semantic_rejection_code(KeyError(CANARY)),'semantic_validator_internal_error')
        self.assertEqual(semantic_rejection_code(TypeError(CANARY)),'semantic_validator_internal_error')

    def test_each_actual_semantic_rule_still_rejects_and_closes_pipeline(self):
        faults={
            'category':'semantic_category_conflict','material':'semantic_material_conflict',
            'gemstone':'semantic_gemstone_conflict','stone_free':'semantic_stone_free_conflict',
            'unknown_material':'semantic_material_unknown','unknown_gemstone':'semantic_gemstone_unknown',
            'citation':'semantic_citation_invalid','duplicate':'semantic_reference_or_citation_duplicate',
            'required_reference':'semantic_reference_required','reference_citation':'semantic_reference_citation_missing',
            'accessory':'semantic_accessory_subject','occasion':'semantic_occasion_unsupported',
            'claim':'semantic_claim_or_instruction','stone_prose':'semantic_stone_free_prose',
            'category_prose':'semantic_category_prose_conflict','material_prose':'semantic_material_prose_conflict',
            'gold_silver':'semantic_gold_silver_conflict','gemstone_prose':'semantic_gemstone_prose_conflict'}
        for fault,code in faults.items():
            async def response(h,request):
                wire=json.loads(request.content);data=GenerationInput.model_validate(json.loads(wire['messages'][1]['content']))
                result=copy.deepcopy(h.envelope);result['choices'][0]['message']['content']=json.dumps(synthetic_content(data))
                return httpx.Response(200,json=result)
            with self.subTest(rule=fault),self.fixture.case(response) as h:
                form=h.context['current_design_intent']['brief']['form']
                self.assertEqual(form['category'],'1')
                if fault in ['stone_free','stone_prose']:
                    form.pop('gemstone',None);h.context['current_design_intent']['brief']['stone_policy']='without_stones'
                if fault=='unknown_material':form.pop('material',None)
                if fault=='unknown_gemstone':form.pop('gemstone',None)
                if fault=='occasion':form['occasion']='wedding'
                if fault=='gold_silver':form['material']='1'
                original=groq.validate_draft
                def tainted_assembled(value,data):
                    # Faults at the shared validator boundary. Model-owned ID /
                    # citation injection is separately rejected at draft_schema.
                    draft=copy.deepcopy(value)
                    draft.update(design_name='Ring concept',description='A ring with soft lines.',visual_style='Elegant contours.',
                        personalization_reason='Based on selected controls.',image_generation_prompt='A ring, neutral background.')
                    if fault=='category':draft['category_id']=2
                    if fault=='material':draft['material_id']=1
                    if fault=='gemstone':draft['gemstone_id']=6
                    if fault=='stone_free':draft['gemstone_id']=2
                    if fault=='unknown_material':draft['material_id']=999
                    if fault=='unknown_gemstone':draft['gemstone_id']=999
                    if fault=='citation':draft['evidence_citations']=['E99']
                    if fault=='duplicate':draft['evidence_citations']=['E0','E0']
                    if fault in ['required_reference','reference_citation']:self.assertTrue(draft['reference_product_ids'])
                    if fault=='required_reference':draft['reference_product_ids']=[]
                    if fault=='reference_citation':draft['evidence_citations']=['E0']
                    if fault=='accessory':draft['design_name']='A ring box'
                    if fault=='occasion':draft['personalization_reason']='Birthday inspiration.'
                    if fault=='claim':draft['description']='Guaranteed manufacturing.'
                    if fault=='stone_prose':draft['description']='A ring with gemstone setting.'
                    if fault=='category_prose':draft['image_generation_prompt']='A bracelet and a ring.'
                    if fault=='material_prose':draft['image_generation_prompt']='A silver ring.'
                    if fault=='gold_silver':draft['image_generation_prompt']='A gold ring.'
                    if fault=='gemstone_prose':draft['image_generation_prompt']='A Ruby ring.'
                    return original(draft,data)
                with patch.object(groq,'validate_draft',side_effect=tainted_assembled):self.fixture.failed(h)
                self.fixture.event(h,'groq','draft_semantics',code)
                self.assertFalse(any(e['stage']=='provider_complete' for e in h.events))

    def test_unknown_and_internal_validator_failures_remain_closed(self):
        for error,code in [(ValueError(CANARY),'semantic_validation_rejected'),
                (KeyError(CANARY),'semantic_validator_internal_error'),(TypeError(CANARY),'semantic_validator_internal_error')]:
            with self.subTest(kind=type(error).__name__),self.fixture.case() as h,patch.object(groq,'validate_draft',side_effect=error):
                self.fixture.failed(h);self.fixture.event(h,'groq','draft_semantics',code)
                self.assertNotIn(CANARY,json.dumps(h.events))

    def test_valid_draft_provider_contract_and_success_are_preserved(self):
        with self.fixture.case() as h:
            expected=json.loads(h.envelope['choices'][0]['message']['content']);proposal=h.create()
            self.assertEqual(proposal['category_id'],int(h.context['current_design_intent']['brief']['form']['category']))
            self.assertEqual(proposal['design_name'],expected['design_name'])
            self.assertEqual(proposal['image_generation_prompt'],expected['image_generation_prompt'])
            self.assertIsNone(h.state()['pending']);self.assertFalse(h.marker.exists());self.assertEqual(len(h.wire),1)
            self.assertFalse(any(e['code'].startswith('semantic_') for e in h.events))

    def test_logger_failure_still_closes_semantic_rejection(self):
        from shared.atelier_generation_diagnostics import logger
        with (self.fixture.case() as h,
              patch.object(groq,'validate_draft',side_effect=ValueError('Current material conflict')),
              patch.object(logger,'warning',side_effect=RuntimeError(CANARY))):
            self.fixture.failed(h)
