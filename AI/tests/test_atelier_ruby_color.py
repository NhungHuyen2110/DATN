"""Narrow Ruby color guard tests; no provider transport or live-draft replay."""
import copy,json,unittest,unicodedata
from unittest.mock import patch
import httpx
from fastapi import HTTPException
from shared.atelier_generation_contract import GenerationInput,validate_draft
from shared.atelier_generation_diagnostics import semantic_rejection_code
from test_atelier_semantic_contract_v3 import inputs,draft,LABELS
from test_atelier_generation_diagnosis import GenerationDiagnosisTests
from test_atelier_generation import model_content


class RubyColorTests(unittest.TestCase):
    def test_explicit_achromatic_ruby_rejects_in_each_creative_field(self):
        fields=['design_name','description','visual_style','personalization_reason','image_generation_prompt']
        phrases=['White ruby','A round white ruby','A white round ruby','Colorless ruby','Colourless rubies',
                 'Ruby is white','Ruby trắng','Ruby tròn trắng tinh khiết','Ruby màu trắng','Ruby tròn không màu']
        data=inputs()
        for field in fields:
            for phrase in phrases:
                with self.subTest(field=field,phrase=phrase):
                    value=draft(data);value[field]=phrase;original=copy.deepcopy(value)
                    with self.assertRaises(ValueError) as caught:validate_draft(value,data)
                    self.assertEqual(semantic_rejection_code(caught.exception),'semantic_gemstone_prose_conflict')
                    self.assertEqual(value,original)

    def test_four_categories_red_ruby_white_palette_remain_valid(self):
        for category in LABELS:
            with self.subTest(category=category):
                data=inputs(category);value=draft(data)
                value['description']=LABELS[category]+' vàng 18K với Ruby đỏ, nền trắng.'
                value['image_generation_prompt']=LABELS[category]+' gold 18K, round red ruby, white background and soft white light.'
                self.assertEqual(validate_draft(value,data).model_dump(),value)

    def test_white_gold_background_and_cross_field_boundary_are_not_stone_color(self):
        data=inputs().model_copy(update={'material_id':5});value=draft(data)
        value['description']='Nhẫn vàng trắng 18K với Ruby đỏ.'
        value['image_generation_prompt']='White gold ring with ruby, white background and white light.'
        validate_draft(value,data)
        data=inputs();value=draft(data);value['description']='Ruby';value['visual_style']='White background.'
        validate_draft(value,data)

    def test_other_stones_may_be_colorless_and_current_constraints_still_reject(self):
        for stone in [1,3,5,6]:
            with self.subTest(stone=stone):
                data=inputs().model_copy(update={'gemstone_id':stone});value=draft(data)
                value['image_generation_prompt']='Nhẫn vàng 18K với đá không màu trên nền trắng.'
                validate_draft(value,data)
        data=inputs();value=draft(data);value['gemstone_id']=3
        with self.assertRaisesRegex(ValueError,'Current gemstone conflict'):validate_draft(value,data)

    def test_decomposed_unicode_is_also_rejected_without_rewriting_content(self):
        data=inputs();value=draft(data)
        value['description']=unicodedata.normalize('NFD','Ruby tròn trắng tinh khiết')
        original=copy.deepcopy(value)
        with self.assertRaises(ValueError):validate_draft(value,data)
        self.assertEqual(value,original)

    def test_new_color_conflict_closes_at_ai_and_business_without_second_dispatch(self):
        for phase in ['ai','business']:
            with self.subTest(phase=phase):
                helper=GenerationDiagnosisTests('runTest')
                async def respond(h,request):
                    wire=json.loads(request.content);data=GenerationInput.model_validate(json.loads(wire['messages'][1]['content']))
                    value=draft(data)
                    value['description']='Nhẫn Ruby trắng.' if phase=='ai' else 'Nhẫn Ruby đỏ.'
                    value['image_generation_prompt']='Nhẫn trên nền trắng.'
                    h.envelope['choices'][0]['message']['content']=json.dumps(model_content(value,data),ensure_ascii=False)
                    return httpx.Response(200,json=h.envelope)
                with helper.case(respond) as h,patch('shared.atelier_acceptance.MAX_ATTEMPTS',1):
                    h.context['current_design_intent']['brief']['form']['gemstone']='2'
                    original=h.ns['ai_request']
                    def tampered(path,*args,**kwargs):
                        result=original(path,*args,**kwargs)
                        if phase=='business' and path=='generate':result['draft']['description']='Nhẫn Ruby trắng.'
                        return result
                    h.ns['ai_request']=tampered
                    with self.assertRaises(HTTPException) as caught:h.create()
                    self.assertEqual(caught.exception.status_code,503)
                    if phase=='ai':self.assertTrue(any(e['code']=='semantic_gemstone_prose_conflict' for e in h.events))
                    self.assertTrue(h.state()['closed']);self.assertEqual(h.state()['used'],1)
                    self.assertIsNotNone(h.state()['pending']);self.assertTrue(h.marker.exists())
                    with self.assertRaises(HTTPException):h.create()
                    self.assertEqual(len(h.wire),1)
