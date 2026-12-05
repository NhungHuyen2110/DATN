"""New v5 synthetic fixtures; no replay or capture of live provider output."""
import copy,json,unittest
from unittest.mock import patch
import httpx
from fastapi import HTTPException
import atelier_generation as ai
import atelier_groq as groq
from shared.atelier_generation_contract import GenerationInput,constrained_schema,validate_draft
from test_atelier_semantic_contract_v3 import inputs,draft,LABELS
from test_atelier_reference_pairing_v4 import three_refs
from test_atelier_generation_diagnosis import GenerationDiagnosisTests
from test_atelier_generation import model_content


def content(data):
    value=draft(data)
    value['image_generation_prompt']=LABELS[data.category_id]+' với đường cong thanh lịch.'
    return model_content(value,data)


class DeterministicGroundingV5Tests(unittest.TestCase):
    def test_schema_excludes_server_fields_and_keeps_creative_constraints(self):
        for category in LABELS:
            for count in [0,1,3]:
                with self.subTest(category=category,references=count):
                    data=three_refs(category) if count==3 else inputs(category,references=bool(count))
                    before=copy.deepcopy(data.model_dump());schema=groq.groq_schema(data)
                    self.assertTrue(groq.GROUNDING_FIELDS.isdisjoint(schema['properties']))
                    self.assertTrue(groq.GROUNDING_FIELDS.isdisjoint(schema['required']))
                    owned=groq.GROUNDING_FIELDS | groq.physical_plan(data).keys()
                    self.assertEqual(set(schema['properties']),set(constrained_schema(data)['properties'])-owned)
                    self.assertEqual(set(schema['required']),set(schema['properties']))
                    self.assertFalse(schema['additionalProperties'])
                    self.assertTrue({'category_id','material_id','gemstone_id'}.isdisjoint(schema['properties']))
                    self.assertEqual(data.model_dump(),before)

    def test_plan_selects_supplied_provenance_without_fabrication_or_mutation(self):
        for category in LABELS:
            with self.subTest(category=category):
                raw=three_refs(category).model_dump()
                raw['citations'] += [{'alias':'E4','kind':'semantic_reference','summary':'supplied visual context'},
                    {'alias':'E5','kind':'graph_path','summary':'own history affinity style'}]
                data=GenerationInput.model_validate(raw);original=copy.deepcopy(data.model_dump())
                plan=groq.grounding_plan(data)
                self.assertEqual(plan['reference_product_ids'],[r.product_id for r in data.references])
                self.assertEqual(plan['evidence_citations'],['E0','E1','E2','E3','E5'])
                self.assertTrue(set(plan['evidence_citations'])<={c.alias for c in data.citations})
                self.assertEqual(data.model_dump(),original)
        cold=inputs(references=False)
        self.assertEqual(groq.grounding_plan(cold),{'reference_product_ids':[],'evidence_citations':['E0']})

    def test_four_categories_and_actual_ring_controls_through_mocked_transport(self):
        for category in LABELS:
            for references in [False,True]:
                with self.subTest(category=category,references=references):
                    raw=(three_refs(category) if references else inputs(category,references=False)).model_dump()
                    if category==1:
                        raw['controls']={'occasion':'wedding','audience':'female','theme':'nature','season':'summer',
                            'style':'elegant','color':'white','ring-shape':'Hình học','ring-stone-shape':'Tròn','ring-mode':'single'}
                    data=GenerationInput.model_validate(raw);value=content(data);seen=[]
                    async def respond(request):
                        payload=json.loads(request.content);seen.append(payload)
                        self.assertEqual(payload['response_format']['json_schema']['name'],groq.MODEL_OUTPUT_CONTRACT)
                        self.assertTrue(groq.GROUNDING_FIELDS.isdisjoint(payload['response_format']['json_schema']['schema']['properties']))
                        self.assertEqual(json.loads(payload['messages'][1]['content']),data.model_dump())
                        self.assertIn('Server-attached citation aliases:',payload['messages'][0]['content'])
                        return httpx.Response(200,json={'model':groq.MODEL,'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value)}}],
                            'usage':{'prompt_tokens':200,'completion_tokens':100,'total_tokens':300}})
                    with patch.dict('os.environ',{'GROQ_API_KEY':'synthetic-v5-fixture'},clear=True),patch.object(groq,'_client',
                        side_effect=lambda:httpx.AsyncClient(transport=httpx.MockTransport(respond),trust_env=False)):
                        result=groq.generate(data,ai.generation_system(data))
                    self.assertEqual(len(seen),1);self.assertTrue(groq.GROUNDING_FIELDS.isdisjoint(value))
                    self.assertEqual(result['draft'],{**value,**groq.grounding_plan(data),**groq.physical_plan(data)})
                    self.assertEqual(result['generation']['reference_and_citation_ownership'],'server_selected_input_provenance')
                    validate_draft(result['draft'],data)

    def pipeline(self,fault='none'):
        helper=GenerationDiagnosisTests('runTest')
        async def respond(h,request):
            wire=json.loads(request.content);data=GenerationInput.model_validate(json.loads(wire['messages'][1]['content']))
            h.synthetic_input=data
            value=content(data);plan=groq.grounding_plan(data)
            if fault=='owned_ids':value['reference_product_ids']=plan['reference_product_ids']
            if fault=='owned_citations':value['evidence_citations']=plan['evidence_citations']
            if fault=='wrong_owned':value.update(reference_product_ids=[999999],evidence_citations=['E99'])
            if fault=='category_bool':value['category_id']=True
            if fault=='material_prose':value['description']='Nhẫn bạc thanh lịch.' if data.material_id!=1 else 'Nhẫn vàng 18K thanh lịch.'
            if fault=='gemstone_prose':value['description']='Nhẫn Emerald thanh lịch.' if data.gemstone_id!=4 else 'Nhẫn Ruby thanh lịch.'
            if fault=='occasion':value['personalization_reason']='Dành cho sinh nhật.' if data.controls.get('occasion')!='birthday' else 'Dành cho lễ cưới.'
            if fault=='missing_text':del value['description']
            h.synthetic_content=copy.deepcopy(value)
            h.envelope['choices'][0]['message']['content']=json.dumps(value,ensure_ascii=False)
            return httpx.Response(200,json=h.envelope)
        return helper,helper.case(respond)

    def test_business_success_assembles_real_contract_without_llm_pair_arrays(self):
        helper,context=self.pipeline()
        with context as h,patch('shared.atelier_acceptance.MAX_ATTEMPTS',1):
            result=h.create();self.assertEqual(result['generation']['prompt_version'],ai.PROMPT_VERSION)
            self.assertEqual(result['description'],h.synthetic_content['description'])
            self.assertEqual([r['product_id'] for r in result['reference_products']],
                [r.product_id for r in h.synthetic_input.references])
            self.assertTrue(h.state()['closed']);self.assertIsNone(h.state()['pending']);self.assertFalse(h.marker.exists())
            with self.assertRaises(HTTPException):h.create()
            self.assertEqual(len(h.wire),1)

    def test_model_owned_fields_and_creative_conflicts_still_fail_closed(self):
        cases={'owned_ids':'invalid_draft_schema','owned_citations':'invalid_draft_schema','wrong_owned':'invalid_draft_schema',
            'category_bool':'invalid_draft_schema','material_prose':'semantic_material_prose_conflict',
            'gemstone_prose':'semantic_gemstone_prose_conflict','occasion':'semantic_occasion_unsupported',
            'missing_text':'invalid_provider_response_or_draft'}
        for fault,code in cases.items():
            with self.subTest(fault=fault):
                helper,context=self.pipeline(fault)
                with context as h,patch('shared.atelier_acceptance.MAX_ATTEMPTS',1):
                    with self.assertRaises(HTTPException) as caught:h.create()
                    self.assertEqual(caught.exception.status_code,503)
                    expected={code,'semantic_gold_silver_conflict'} if fault=='material_prose' else {code}
                    self.assertTrue(any(e['code'] in expected for e in h.events))
                    self.assertEqual(h.state()['used'],1);self.assertTrue(h.state()['closed'])
                    self.assertIsNotNone(h.state()['pending']);self.assertTrue(h.marker.exists())
                    with self.assertRaises(HTTPException):h.create()
                    self.assertEqual(len(h.wire),1)

    def test_tainted_input_pairing_rejects_before_transport_and_closes(self):
        for fault in ['reference_as_E0','wrong_kind','duplicate_id','duplicate_alias']:
            with self.subTest(fault=fault):
                helper,context=self.pipeline()
                with context as h,patch('shared.atelier_acceptance.MAX_ATTEMPTS',1):
                    original=h.ns['make_model_input']
                    def tainted(*args):
                        data,aliases=original(*args);raw=data.model_dump()
                        if fault=='reference_as_E0':raw['references'][0]['citation']='E0'
                        if fault=='wrong_kind':
                            for c in raw['citations']:
                                if c['alias']==raw['references'][0]['citation']:c['kind']='semantic_reference'
                        if fault in ['duplicate_id','duplicate_alias']:
                            ref=copy.deepcopy(raw['references'][0])
                            if fault=='duplicate_alias':ref['product_id']+=100000
                            raw['references'].append(ref)
                        return GenerationInput.model_validate(raw),aliases
                    h.ns['make_model_input']=tainted
                    with self.assertRaises(HTTPException) as caught:h.create()
                    self.assertEqual(caught.exception.status_code,503);self.assertEqual(h.wire,[])
                    self.assertEqual(h.state()['used'],1);self.assertTrue(h.state()['closed'])
                    self.assertIsNotNone(h.state()['pending']);self.assertTrue(h.marker.exists())
                    self.assertTrue(any(e['code']=='schema_or_request_rejection' for e in h.events))

    def test_business_revalidation_rejects_tampered_assembled_citation(self):
        helper,context=self.pipeline()
        with context as h,patch('shared.atelier_acceptance.MAX_ATTEMPTS',1):
            original=h.ns['ai_request']
            def tampered(path,*args,**kwargs):
                result=original(path,*args,**kwargs)
                if path=='generate':result['draft']['evidence_citations']=['E0']
                return result
            h.ns['ai_request']=tampered
            with self.assertRaises(HTTPException) as caught:h.create()
            self.assertEqual(caught.exception.status_code,503)
            self.assertEqual(h.state()['used'],1);self.assertTrue(h.state()['closed'])
            self.assertIsNotNone(h.state()['pending']);self.assertTrue(h.marker.exists());self.assertEqual(len(h.wire),1)

    def test_near_limit_input_budget_and_pre_provider_overflow_are_preserved(self):
        for category in LABELS:
            with self.subTest(category=category):
                raw=three_refs(category).model_dump()
                while True:
                    trial=copy.deepcopy(raw);trial['private_fields_retained_locally'].append('synthetic_'+str(len(trial['private_fields_retained_locally'])))
                    if len(json.dumps(trial,ensure_ascii=False,separators=(',',':')).encode())>1700:break
                    raw=trial
                data=GenerationInput.model_validate(raw)
                system=ai.generation_system(data)+' Server-attached citation aliases: '+','.join(groq.grounding_plan(data)['evidence_citations'])+'.'
                dto=json.dumps(raw,ensure_ascii=False,separators=(',',':'))
                self.assertGreater(len(dto.encode()),1660);self.assertLessEqual(len((system+dto).encode()),3200)
        helper,context=self.pipeline()
        with context as h,patch.object(ai,'SYSTEM','x'*3201):
            with self.assertRaises(HTTPException):h.create()
            self.assertEqual(h.wire,[]);self.assertEqual(h.state()['used'],1)
            self.assertTrue(h.state()['closed']);self.assertIsNotNone(h.state()['pending']);self.assertTrue(h.marker.exists())
