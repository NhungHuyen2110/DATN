"""Synthetic pairing fixtures only; no raw draft from the failed live run."""
import copy,itertools,json,unittest
from unittest.mock import patch
import httpx
from fastapi import HTTPException
import atelier_generation as ai
import atelier_groq as groq
from shared.atelier_generation_contract import GenerationInput,validate_draft
from shared.atelier_generation_diagnostics import semantic_rejection_code
from test_atelier_semantic_contract_v3 import inputs,draft,LABELS
from test_atelier_generation_diagnosis import GenerationDiagnosisTests


def three_refs(category=1):
    value=inputs(category).model_dump()
    value['references']=[{'product_id':2147483647-i,'material_id':1,'gemstone_id':4,'citation':'E'+str(i+1)} for i in range(3)]
    value['citations'] += [{'alias':'E'+str(i),'kind':'catalog_fact','summary':'supplied inspiration only'} for i in [2,3]]
    return GenerationInput.model_validate(value)


class ReferencePairingV4Tests(unittest.TestCase):
    def test_prompt_maps_only_validated_pairs_and_does_not_mutate_dto(self):
        for category in LABELS:
            for count in [1,3]:
                with self.subTest(category=category,count=count):
                    data=inputs(category) if count==1 else three_refs(category)
                    original=copy.deepcopy(data.model_dump());text=ai.generation_system(data)
                    pairs=json.loads(text.split('product_id:citation pairs=',1)[1].split('. Paired fields example=',1)[0])
                    example=json.loads(text.split('. Paired fields example=',1)[1].split('. E0 alone',1)[0])
                    self.assertEqual(pairs,{str(r.product_id):r.citation for r in data.references})
                    self.assertEqual(example,{'reference_product_ids':[data.references[0].product_id],
                        'evidence_citations':['E0',data.references[0].citation]})
                    self.assertEqual(data.model_dump(),original)
                    self.assertLessEqual(len(text.encode('utf-8'))+1700,3200)
        self.assertEqual(ai.generation_system(inputs(references=False)),ai.SYSTEM)

    def test_all_nonempty_reference_subsets_remain_valid_across_four_categories(self):
        for category in LABELS:
            data=three_refs(category)
            for size in [1,2,3]:
                for selected in itertools.combinations(data.references,size):
                    with self.subTest(category=category,selected=[r.product_id for r in selected]):
                        value=draft(data);value['reference_product_ids']=[r.product_id for r in selected]
                        value['evidence_citations']=['E0']+[r.citation for r in selected]
                        result=validate_draft(value,data)
                        self.assertEqual(result.model_dump(),value)

    def test_missing_one_paired_alias_is_never_repaired(self):
        for category in LABELS:
            data=three_refs(category)
            for missing in data.references:
                with self.subTest(category=category,missing_alias=missing.citation):
                    value=draft(data);value['evidence_citations'].remove(missing.citation)
                    original=copy.deepcopy(value)
                    with self.assertRaises(ValueError) as caught:validate_draft(value,data)
                    self.assertEqual(semantic_rejection_code(caught.exception),'semantic_reference_citation_missing')
                    self.assertEqual(value,original)

    def test_synthetic_business_success_and_missing_wrong_duplicate_pair_fail_closed(self):
        for fault in ['none','missing','wrong','duplicate']:
            with self.subTest(fault=fault):
                helper=GenerationDiagnosisTests('runTest')
                async def respond(h,request):
                    wire=json.loads(request.content);data=GenerationInput.model_validate(json.loads(wire['messages'][1]['content']))
                    self.assertEqual(wire['messages'][0]['content'],ai.generation_system(data))
                    value=draft(data)
                    # Neutral creative wording: synthetic fixture, not a recovered live draft.
                    value['image_generation_prompt']=LABELS[data.category_id]+' với đường cong thanh lịch.'
                    value['evidence_citations']=list(dict.fromkeys(['E0']+[r.citation for r in data.references]))
                    self.assertTrue(data.references)
                    if fault=='missing':value['evidence_citations']=['E0']
                    if fault=='wrong':
                        value['evidence_citations']=['E0','E99']
                    if fault=='duplicate':value['evidence_citations'].append('E0')
                    h.synthetic_draft=copy.deepcopy(value)
                    h.envelope['choices'][0]['message']['content']=json.dumps(value,ensure_ascii=False)
                    return httpx.Response(200,json=h.envelope)
                with helper.case(respond) as h,patch('shared.atelier_acceptance.MAX_ATTEMPTS',1):
                    if fault=='none':
                        result=h.create();self.assertEqual(result['generation']['prompt_version'],ai.PROMPT_VERSION)
                        self.assertEqual(result['description'],h.synthetic_draft['description'])
                        self.assertIsNone(h.state()['pending']);self.assertFalse(h.marker.exists())
                    else:
                        with self.assertRaises(HTTPException) as caught:h.create()
                        self.assertEqual(caught.exception.status_code,503)
                        expected={'duplicate':'semantic_reference_or_citation_duplicate',
                            'wrong':'semantic_citation_invalid','missing':'semantic_reference_citation_missing'}[fault]
                        self.assertTrue(any(e['code']==expected and e['stage']=='draft_semantics' for e in h.events))
                        self.assertIsNotNone(h.state()['pending']);self.assertTrue(h.marker.exists())
                    self.assertTrue(h.state()['closed']);self.assertEqual(h.state()['used'],1)
                    with self.assertRaises(HTTPException):h.create()
                    self.assertEqual(len(h.wire),1)

    def test_near_limit_inputs_keep_every_pair_and_remain_inside_wire_budget(self):
        for category in LABELS:
            with self.subTest(category=category):
                value=three_refs(category).model_dump()
                while True:
                    trial=copy.deepcopy(value);trial['private_fields_retained_locally'].append('synthetic_'+str(len(trial['private_fields_retained_locally'])))
                    if len(json.dumps(trial,ensure_ascii=False,separators=(',',':')).encode())>1700:break
                    value=trial
                data=GenerationInput.model_validate(value);dto=json.dumps(data.model_dump(),ensure_ascii=False,separators=(',',':'))
                self.assertGreater(len(dto.encode()),1660)
                self.assertLessEqual(len((ai.generation_system(data)+dto).encode()),3200)
                self.assertEqual(data.model_dump(),value)

    def test_oversized_prompt_still_closes_before_mock_transport(self):
        helper=GenerationDiagnosisTests('runTest')
        with helper.case() as h,patch.object(ai,'SYSTEM','x'*3201):
            with self.assertRaises(HTTPException) as caught:h.create()
            self.assertEqual(caught.exception.status_code,503);self.assertEqual(h.wire,[])
            self.assertEqual(h.state()['used'],1);self.assertTrue(h.state()['closed'])
            self.assertIsNotNone(h.state()['pending']);self.assertTrue(h.marker.exists())
            self.assertTrue(any(e['code']=='input_budget_exceeded' for e in h.events))
