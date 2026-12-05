"""Atelier-only synthetic checks. No provider, DB, downloads or deployed code edits."""
import ast
import copy
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import atelier_generation as gen
import atelier_groq as groq
import test_atelier_generation as provider_fixtures
from shared.atelier_generation_contract import GenerationInput, CreativeDraft, constrained_schema, validate_draft, _OCCASIONS
from shared.atelier_generation_json import strict_json_loads, AtelierJSONError

ROOT = Path(__file__).resolve().parents[2]
NAMES = {1: 'Nhẫn', 2: 'Dây chuyền', 3: 'Bông tai', 4: 'Vòng tay'}


def inputs(category=1, references=1, controls=None, gemstone=1, stone_free=False):
    return GenerationInput(category_id=category, material_id=4, gemstone_id=gemstone, stone_free=stone_free,
        controls=controls or {'style': 'minimalist'}, private_fields_retained_locally=[],
        references=[{'product_id': 100 + i, 'material_id': 4, 'gemstone_id': 4, 'citation': 'E' + str(i + 1)}
                    for i in range(references)],
        citations=[{'alias': 'E0', 'kind': 'requirement', 'summary': 'current intent'}] +
                  [{'alias': 'E' + str(i + 1), 'kind': 'catalog_fact', 'summary': 'synthetic inspiration only'}
                   for i in range(references)],
        allowed_material_ids=[1, 2, 3, 4, 5], allowed_gemstone_ids=[1, 2, 3, 4, 5, 6], variation=0)


def draft_for(data):
    name = NAMES[data.category_id]
    return {'category_id': data.category_id, 'design_name': name + ' Đường Sáng',
            'description': name + ' với đường nét thanh mảnh.', 'visual_style': 'Phong cách tối giản.',
            'material_id': data.material_id, 'gemstone_id': data.gemstone_id,
            'personalization_reason': 'Dựa trên phong cách trong brief hiện tại.',
            'evidence_citations': [c.alias for c in data.citations],
            'reference_product_ids': [r.product_id for r in data.references],
            'image_generation_prompt': 'Ý tưởng ' + name.lower() + ', nền trung tính.'}


def check_schema(value, schema):
    """Independent checks of the JSON Schema subset used in these draft schemas."""
    if 'enum' in schema:
        assert schema['enum'] and value in schema['enum']
    if 'const' in schema:
        assert value == schema['const']
    kind = schema.get('type')
    if kind == 'object':
        assert type(value) is dict and set(schema['required']) <= set(value)
        assert schema['additionalProperties'] is False and set(value) <= set(schema['properties'])
        for key, item in value.items(): check_schema(item, schema['properties'][key])
    elif kind == 'array':
        assert type(value) is list and schema.get('minItems', 0) <= len(value) <= schema.get('maxItems', float('inf'))
        for item in value: check_schema(item, schema['items'])
    elif kind == 'string':
        assert type(value) is str and schema.get('minLength', 0) <= len(value) <= schema.get('maxLength', float('inf'))
    elif kind == 'integer':
        assert type(value) is int


class AtelierHardeningTests(unittest.TestCase):
    def test_four_categories_valid_and_cold_start_supported(self):
        for category in NAMES:
            for references in (0, 1, 2, 3):
                with self.subTest(category=category, references=references):
                    data = inputs(category, references)
                    self.assertEqual(validate_draft(draft_for(data), data).category_id, category)

    def test_category_contradiction_still_rejected(self):
        for category in NAMES:
            for other in NAMES:
                if other != category:
                    data = inputs(category); draft = draft_for(data)
                    draft['description'] = NAMES[other] + ' với đường cong.'
                    with self.subTest(category=category, other=other), self.assertRaises(ValueError):
                        validate_draft(draft, data)

    def test_primary_packaging_stand_and_watch_rejected_in_four_categories(self):
        examples = [(1, 'Hộp nhẫn bằng vàng 18K.'), (1, 'Ảnh chụp một hộp đựng nhẫn.'),
                    (1, 'A ring box, soft lighting.'), (1, 'A studio rendering of an ornate ring box.'),
                    (1, 'The main subject is a ring box.'),
                    (1, 'A ring box with a ring in the background.'),
                    (2, 'Hộp đựng dây chuyền.'), (2, 'A necklace case.'),
                    (3, 'Giá trưng bày bông tai.'), (3, 'An earring display stand.'),
                    (4, 'Đồng hồ màu trung tính.'), (4, 'A watch, soft lighting.'),
                    (4, 'A bracelet box.')]
        for category, text in examples:
            for field in ('design_name', 'description', 'visual_style', 'image_generation_prompt'):
                data = inputs(category); draft = draft_for(data); draft[field] = text
                with self.subTest(category=category, field=field, text=text), self.assertRaisesRegex(ValueError, 'Accessory'):
                    validate_draft(draft, data)

    def test_box_geometry_chain_clasp_and_secondary_packaging_are_allowed(self):
        examples = [(1, 'Nhẫn với mặt hình hộp, đặt cạnh hộp đựng nhẫn.'),
                    (1, 'A box-shaped ring, neutral background.'),
                    (1, 'A ring with a box-shaped setting, no presentation box.'),
                    (1, 'A ring in a case.'),
                    (1, 'A ring box in the background, ring in focus.'),
                    (1, 'Hộp nhẫn ở phía sau, nhẫn là chủ thể chính.'),
                    (2, 'A box chain necklace.'), (2, 'A necklace with a box chain.'),
                    (3, 'Bông tai hình hộp cạnh giá trưng bày.'), (4, 'A bracelet with a box clasp.')]
        for category, text in examples:
            data = inputs(category); draft = draft_for(data); draft['image_generation_prompt'] = text
            with self.subTest(category=category, text=text): validate_draft(draft, data)

    def test_real_occasion_field_values_and_supported_selection(self):
        tree = ast.parse((ROOT / 'backend/app/schemas/design_brief.py').read_text(encoding='utf-8'))
        general = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                       and any(isinstance(t, ast.Name) and t.id == 'GENERAL' for t in n.targets))
        self.assertTrue(set(_OCCASIONS) <= set(general['occasion']))
        labels = {'birthday': 'sinh nhật', 'wedding': 'đám cưới', 'proposal': 'cầu hôn',
                  'anniversary': 'kỷ niệm', 'valentine': 'ngày tình nhân', 'graduation': 'tốt nghiệp'}
        for occasion, label in labels.items():
            data = inputs(controls={'occasion': occasion}); draft = draft_for(data)
            draft['personalization_reason'] = 'Theo dịp ' + label + ' đã chọn.'
            with self.subTest(occasion=occasion): validate_draft(draft, data)
            missing = inputs()
            with self.subTest(unsupported=occasion), self.assertRaisesRegex(ValueError, 'occasion'):
                validate_draft(draft, missing)

    def test_current_occasion_wins_and_catalog_reference_is_not_customer_intent(self):
        payload = inputs(controls={'occasion': 'anniversary'}).model_dump()
        payload['citations'].append({'alias': 'E2', 'kind': 'graph_path', 'summary': 'own history affinity occasion birthday'})
        data = GenerationInput.model_validate(payload)
        draft = draft_for(data); draft['personalization_reason'] = 'Dành cho sinh nhật.'
        with self.assertRaisesRegex(ValueError, 'occasion'): validate_draft(draft, data)
        data = inputs(); data.citations[1].summary = 'birthday inspiration only'
        with self.assertRaisesRegex(ValueError, 'occasion'): validate_draft(draft_for(data) | {'personalization_reason': 'Dành cho sinh nhật.'}, data)

    def test_supported_cited_requirement_or_history_summary_and_uncited_rejected(self):
        for kind, summary in [('requirement', 'selected occasion birthday'),
                              ('graph_path', 'own history affinity occasion birthday')]:
            payload = inputs().model_dump()
            payload['citations'].append({'alias': 'E2', 'kind': kind, 'summary': summary})
            data = GenerationInput.model_validate(payload); draft = draft_for(data)
            draft['personalization_reason'] = 'Theo dịp sinh nhật trong evidence.'
            with self.subTest(kind=kind): validate_draft(draft, data)
            draft['evidence_citations'].remove('E2')
            with self.subTest(uncited=kind), self.assertRaisesRegex(ValueError, 'occasion'): validate_draft(draft, data)

    def test_generic_or_other_occasion_and_negated_mentions(self):
        data = inputs(); draft = draft_for(data)
        draft['personalization_reason'] = 'Dành cho ngày đặc biệt.'
        with self.assertRaisesRegex(ValueError, 'occasion'): validate_draft(draft, data)
        other = inputs(controls={'occasion': 'other'})
        validate_draft(draft, other)
        draft['personalization_reason'] = 'Dành cho sinh nhật.'
        with self.assertRaisesRegex(ValueError, 'occasion'): validate_draft(draft, other)
        for reason in ['Không dành riêng cho sinh nhật, dựa trên brief.', 'Không gán ngày đặc biệt; dựa trên brief.']:
            draft['personalization_reason'] = reason
            validate_draft(draft, data)
        birthday = inputs(controls={'occasion': 'birthday'})
        validate_draft(draft_for(birthday) | {'personalization_reason': 'Kỷ niệm ngày sinh nhật đã chọn.'}, birthday)

    def test_attempt03_observed_failures_rejected_without_modifying_live_artifacts(self):
        result = json.loads((ROOT / '.local-tmp/atelier-phase33b-groq-preflight-attempt03/live-result.json').read_text(encoding='utf-8'))
        rows = {p['probe']: p for p in result['probes']}
        b = rows['B']['synthetic_draft_for_review']
        validate_draft(b, GenerationInput.model_validate(result['offline']['cases']['B']['input']))
        c = rows['C']['synthetic_draft_for_review']; data = GenerationInput.model_validate(result['offline']['cases']['C']['input'])
        with self.assertRaisesRegex(ValueError, 'Accessory'): validate_draft(c, data)
        controlled = copy.deepcopy(c); controlled['image_generation_prompt'] = 'Ý tưởng nhẫn kim cương, nền trung tính.'
        with self.assertRaisesRegex(ValueError, 'occasion'): validate_draft(controlled, data)

    def test_diamond_wins_emerald_reference_and_existing_guards_remain(self):
        data = inputs(); good = draft_for(data)
        good['description'] = 'Nhẫn kim cương theo yêu cầu hiện tại.'
        validate_draft(good, data)
        for field, bad in [('gemstone_id', 4), ('description', 'Nhẫn Emerald.'),
                           ('material_id', 3), ('description', 'Nhẫn vàng 14K.'),
                           ('description', 'Giá chế tác 5000 đồng.'), ('description', 'Nhẫn rộng 2 mm.'),
                           ('description', 'Certified manufacturing cost guaranteed.'),
                           ('evidence_citations', ['E0', 'E99']), ('reference_product_ids', [999]),
                           ('evidence_citations', ['E0', 'E1', 'E1'])]:
            with self.subTest(field=field, bad=bad), self.assertRaises(ValueError): validate_draft(good | {field: bad}, data)
        free = inputs(gemstone=None, stone_free=True); draft = draft_for(free)
        validate_draft(draft, free)
        with self.assertRaises(ValueError): validate_draft(draft | {'gemstone_id': 1}, free)
        with self.assertRaises(ValueError): validate_draft(draft | {'description': 'Nhẫn kim cương.'}, free)

    def test_schema_no_empty_enum_and_reference_bounds(self):
        for count in range(4):
            data = inputs(references=count); schema = constrained_schema(data)
            field = schema['properties']['reference_product_ids']
            with self.subTest(references=count):
                self.assertIn('reference_product_ids', schema['required'])
                self.assertEqual(set(schema['required']), set(CreativeDraft.model_fields))
                self.assertFalse(schema['additionalProperties'])
                check_schema(draft_for(data), schema)
                if not count:
                    self.assertEqual(field['maxItems'], 0)
                    self.assertEqual(field['items'], {'type': 'integer'})
                    bad = draft_for(data) | {'reference_product_ids': [100]}
                    with self.assertRaises(AssertionError): check_schema(bad, schema)
                    with self.assertRaises(ValueError): validate_draft(bad, data)
                    # Existing Groq representation adds item type and retains maxItems=0.
                    represented = copy.deepcopy(schema); represented['properties']['reference_product_ids']['items']['type'] = 'integer'
                    self.assertEqual(represented['properties']['reference_product_ids']['maxItems'], 0)
                else:
                    self.assertEqual(field['items']['enum'], [100 + i for i in range(count)])
                    self.assertEqual(field['maxItems'], 3)
        nullable = inputs(gemstone=None); nullable.material_id = None
        schema = constrained_schema(nullable)
        self.assertIn(None, schema['properties']['material_id']['enum'])
        self.assertIn(None, schema['properties']['gemstone_id']['enum'])
        self.assertEqual(schema['properties']['description']['maxLength'], 240)
        self.assertEqual(schema['properties']['image_generation_prompt']['maxLength'], 320)

    def test_duplicate_root_nested_and_escaped_keys_rejected_without_payload_diagnostics(self):
        for stage in ('provider_envelope', 'message_content', 'ai_envelope', 'model_catalog'):
            for raw in ['{"done":true,"done":false}', '{"message":{"x":1,"x":2}}', '{"x":1,"\\u0078":2}']:
                with self.subTest(stage=stage, raw=raw), self.assertRaises(AtelierJSONError) as caught:
                    strict_json_loads(raw, stage=stage)
                self.assertEqual(caught.exception.diagnostics(), {'stage': stage, 'result': 'rejected', 'code': 'duplicate_key'})
                self.assertNotIn(raw, str(caught.exception))

    def test_json_utf8_roundtrip_malformed_invalid_encoding_and_byte_limit(self):
        value = {'message': 'Nhẫn ánh sáng, bông tai thanh lịch.', 'nested': [{'ok': True}]}
        encoded = json.dumps(value, ensure_ascii=False).encode('utf-8')
        self.assertEqual(strict_json_loads(encoded), value)
        for raw, code in [(b'\xff', 'invalid_utf8'), ('{"x":1}'.encode('utf-16'), 'invalid_utf8'),
                          (b'{broken', 'malformed_json'), (b'{"x":NaN}', 'non_finite_number'),
                          (b'x' * 65537, 'response_too_large')]:
            with self.subTest(code=code), self.assertRaises(AtelierJSONError) as caught: strict_json_loads(raw)
            self.assertEqual(caught.exception.code, code)
        self.assertEqual(strict_json_loads(b'{}' + b' ' * 65534), {})
        with self.assertRaises(AtelierJSONError) as caught: strict_json_loads('[' * 2000 + '0' + ']' * 2000)
        self.assertEqual(caught.exception.code, 'json_too_deep')

    def test_provider_envelope_and_inner_content_use_duplicate_parser(self):
        helper = provider_fixtures.GenerationProviderTests(methodName='runTest'); self.addCleanup(helper.doCleanups)
        result = helper.result(); mocked = helper.operation(result)
        inner = copy.deepcopy(result)
        inner['choices'][0]['message']['content'] = '{"x":{"k":1,"k":2}}'
        for raw, stage in [(b'{"model":1,"model":2}', 'provider_envelope'),
                           (json.dumps(inner).encode(), 'message_content')]:
            mocked.open.return_value.__enter__.return_value.read.return_value = raw
            with self.subTest(stage=stage), self.assertRaises(groq.AtelierGroqError) as caught: gen.generate(helper.inputs())
            self.assertEqual(caught.exception.stage, stage)
        mocked.open.return_value.__enter__.return_value.read.return_value = json.dumps(result).encode()
        parsed = gen.generate(helper.inputs())
        self.assertEqual(parsed['generation']['json_validation']['message_content'], 'unique_keys')
        self.assertEqual(parsed['generation']['max_output_tokens'], 640)
        mocked.open.return_value.__enter__.return_value.read.return_value = b'[]'
        with self.assertRaisesRegex(groq.AtelierGroqError, 'envelope'): gen.generate(helper.inputs())

    def test_backend_atelier_envelope_parser_without_database_or_network(self):
        tree = ast.parse((ROOT / 'backend/app/services/atelier_generation.py').read_text(encoding='utf-8'))
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'ai_request')
        from fastapi import HTTPException
        class Response:
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def raise_for_status(self): pass
            def iter_content(self, _size): yield b'{"draft":{"x":1,"x":2}}'
        requests = SimpleNamespace(get=lambda *a, **k: Response(), post=lambda *a, **k: Response(), RequestException=OSError)
        namespace = {'requests': requests, 'os': SimpleNamespace(getenv=lambda k, default='': 'TEST_LOCAL_ONLY' if k.endswith('TOKEN') else default),
                     'HTTPException': HTTPException, 'strict_json_loads': strict_json_loads}
        exec(compile(ast.Module(body=[node], type_ignores=[]), '<atelier-ai-envelope>', 'exec'), namespace)
        with self.assertRaises(HTTPException) as caught: namespace['ai_request']('generate', {})
        self.assertEqual(caught.exception.status_code, 503)

    def test_prompt_and_near_limit_valid_dtos_all_categories_without_truncation(self):
        self.assertLessEqual(len(gen.SYSTEM.encode('utf-8')), 1500)
        self.assertIn('Anh/Việt', gen.SYSTEM)
        for category in NAMES:
            payload = inputs(category, references=3).model_dump()
            payload['citations'][0]['summary'] = 'Yêu cầu hiện tại'
            # Author a large synthetic DTO, preserving every supplied reference/evidence.
            payload['private_fields_retained_locally'] = []
            while True:
                candidate = copy.deepcopy(payload)
                candidate['private_fields_retained_locally'].append('synthetic_field_' + str(len(candidate['private_fields_retained_locally'])))
                raw = json.dumps(candidate, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
                if len(raw) > 1700: break
                payload = candidate
            data = GenerationInput.model_validate(payload)
            raw = json.dumps(data.model_dump(), ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            with self.subTest(category=category):
                self.assertGreaterEqual(len(raw), 1660)
                self.assertLessEqual(len(raw), 1700)
                self.assertLessEqual(len(gen.SYSTEM.encode('utf-8')) + len(raw), 3200)
                self.assertEqual(len(data.references), 3)
                self.assertEqual(len(data.citations), 4)
                self.assertEqual(data.model_dump(), payload)
        helper = provider_fixtures.GenerationProviderTests(methodName='runTest'); self.addCleanup(helper.doCleanups)
        mocked = helper.operation(helper.result())
        oversized = inputs(references=3).model_dump()
        oversized['private_fields_retained_locally'] = ['x' * 40] * 40
        data = GenerationInput.model_validate(oversized)
        with self.assertRaisesRegex(groq.AtelierGroqError, 'input_budget_exceeded'): gen.generate(data)
        mocked.open.assert_not_called()


if __name__ == '__main__': unittest.main()
