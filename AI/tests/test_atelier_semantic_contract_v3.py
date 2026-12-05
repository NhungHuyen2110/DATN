"""New semantic-contract fixtures; none is represented as a raw live response."""
import copy,json,unittest
from unittest.mock import patch
import httpx
import atelier_generation as ai
import atelier_groq as groq
from shared.atelier_generation_contract import GenerationInput,validate_draft
from shared.atelier_generation_diagnostics import semantic_rejection_code
from test_atelier_generation import idle_modules,model_content

LABELS={1:'Nhẫn',2:'Dây chuyền',3:'Bông tai',4:'Vòng tay'}

def inputs(category=1,references=True,controls=None,stone_free=False):
    return GenerationInput(category_id=category,material_id=4,gemstone_id=None if stone_free else 2,
        stone_free=stone_free,controls=controls or {'style':'elegant','occasion':'wedding'},private_fields_retained_locally=[],
        references=[{'product_id':101,'material_id':1,'gemstone_id':4,'citation':'E1'}] if references else [],
        citations=[{'alias':'E0','kind':'requirement','summary':'current intent takes priority'}]+([
            {'alias':'E1','kind':'catalog_fact','summary':'inspiration only; not full brief match'}] if references else []),
        allowed_material_ids=[1,2,3,4,5],allowed_gemstone_ids=[1,2,3,4,5,6],variation=0)

def draft(data):
    label=LABELS[data.category_id]
    return {'category_id':data.category_id,'design_name':label+' Nét Sáng','description':label+' với đường nét thanh lịch.',
        'visual_style':'Đường cong nhẹ và bố cục tinh tế.','material_id':data.material_id,'gemstone_id':data.gemstone_id,
        'personalization_reason':'Dựa trên lựa chọn trong brief hiện tại.','evidence_citations':[c.alias for c in data.citations],
        'reference_product_ids':[r.product_id for r in data.references],
        'image_generation_prompt':label+' vàng 18K'+(' không đá.' if data.stone_free else ' Ruby tròn, nền trung tính.')}

class SemanticContractV3Tests(unittest.TestCase):
    def test_four_categories_positive_references_and_cold_start(self):
        for category in LABELS:
            for refs in [True,False]:
                with self.subTest(category=category,references=refs):
                    data=inputs(category,refs);result=validate_draft(draft(data),data)
                    self.assertEqual(result.category_id,category)
                    schema=groq.groq_schema(data)
                    self.assertTrue({'category_id','material_id','gemstone_id'}.isdisjoint(schema['properties']))

    def test_four_categories_negative_ids_citations_references_and_prose(self):
        for category in LABELS:
            for fault in ['category','material','gemstone','citation','missing_reference','reference_citation','material_prose','gemstone_prose']:
                with self.subTest(category=category,fault=fault):
                    data=inputs(category);bad=draft(data)
                    if fault=='category':bad['category_id']=category%4+1
                    if fault=='material':bad['material_id']=1
                    if fault=='gemstone':bad['gemstone_id']=4
                    if fault=='citation':bad['evidence_citations']=['E99']
                    if fault=='missing_reference':bad['reference_product_ids']=[]
                    if fault=='reference_citation':bad['evidence_citations']=['E0']
                    if fault=='material_prose':bad['visual_style']='Vàng trắng tạo nét sáng.'
                    if fault=='gemstone_prose':bad['visual_style']='Emerald lấy từ mẫu tham khảo.'
                    with self.assertRaises(ValueError):validate_draft(bad,data)

    def test_actual_ring_public_controls_are_explicitly_synthetic_fixture(self):
        controls={'occasion':'wedding','audience':'female','theme':'nature','season':'summer','style':'elegant','color':'white',
                  'ring-shape':'Hình học','ring-stone-shape':'Tròn','ring-mode':'single'}
        data=inputs(controls=controls);value=draft(data)
        value['description']='Nhẫn vàng 18K với Ruby tròn và mặt hình học thanh lịch.'
        value['personalization_reason']='Dựa trên dịp lễ cưới và phong cách thanh lịch đã chọn.'
        validate_draft(value,data)
        for field,text,expected in [('personalization_reason','Dành cho sinh nhật.','semantic_occasion_unsupported'),
                ('description','Nhẫn vàng trắng Ruby.','semantic_material_prose_conflict'),
                ('description','Nhẫn vàng 18K Emerald.','semantic_gemstone_prose_conflict')]:
            with self.subTest(field=field,text=text):
                bad=copy.deepcopy(value);bad[field]=text
                with self.assertRaises(ValueError) as caught:validate_draft(bad,data)
                self.assertEqual(semantic_rejection_code(caught.exception),expected)

    def test_stone_free_and_unsupported_personalization(self):
        for category in LABELS:
            data=inputs(category,stone_free=True);validate_draft(draft(data),data)
            bad=draft(data);bad['description']=LABELS[category]+' đính đá.'
            with self.subTest(category=category),self.assertRaises(ValueError):validate_draft(bad,data)
        data=inputs(controls={'style':'elegant'});bad=draft(data);bad['personalization_reason']='Dành cho ngày đặc biệt.'
        with self.assertRaises(ValueError):validate_draft(bad,data)

    def test_new_prompt_budget_and_version_through_mocked_ai_operation(self):
        self.assertLessEqual(len(ai.generation_system(inputs()).encode('utf-8'))+1700,3200)
        data=inputs();value=draft(data);seen=[]
        async def respond(request):
            payload=json.loads(request.content);seen.append(payload)
            self.assertTrue(payload['messages'][0]['content'].startswith(ai.generation_system(data)))
            return httpx.Response(200,json={'model':groq.MODEL,'choices':[{'finish_reason':'stop','message':{'content':json.dumps(model_content(value,data))}}],
                'usage':{'prompt_tokens':200,'completion_tokens':100,'total_tokens':300}})
        factory=lambda:httpx.AsyncClient(transport=httpx.MockTransport(respond),trust_env=False,follow_redirects=False)
        with patch.dict('os.environ',{'GROQ_API_KEY':'synthetic-contract-fixture'},clear=True),patch.dict('sys.modules',idle_modules()),\
             patch.object(ai,'LIVE_GENERATION_VALIDATED',True),patch.object(ai,'_gate',type('Gate',(),{'call':staticmethod(lambda f:f())})()),\
             patch.object(groq,'_client',side_effect=factory):
            result=ai.generate(data)
        self.assertEqual(result['generation']['prompt_version'],ai.PROMPT_VERSION)
        self.assertEqual(result['draft'],value);self.assertEqual(len(seen),1)
