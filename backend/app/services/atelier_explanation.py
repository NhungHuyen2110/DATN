"""Atelier-only explanation from current server-owned requirements, never LLM prose."""
from app.schemas.design_brief import CHOICES

CATEGORIES = {1: 'nhẫn', 2: 'dây chuyền', 3: 'bông tai', 4: 'vòng tay'}
STYLES = {'elegant': 'thanh lịch', 'minimalist': 'tối giản', 'refined': 'tinh tế'}
COLORS = {'white': 'trắng', 'gold': 'vàng', 'pink': 'hồng', 'red': 'đỏ', 'blue': 'xanh dương',
          'green': 'xanh lá', 'purple': 'tím', 'black': 'đen'}
THEMES = {'love': 'tình yêu', 'nature': 'thiên nhiên', 'floral': 'hoa', 'ocean': 'đại dương',
          'zodiac': 'hoàng đạo', 'family': 'gia đình', 'luck': 'may mắn'}
OCCASIONS = {'birthday': 'sinh nhật', 'wedding': 'lễ cưới', 'proposal': 'cầu hôn',
             'anniversary': 'kỷ niệm', 'valentine': 'Valentine', 'graduation': 'tốt nghiệp',
             'everyday': 'sử dụng hằng ngày'}
MOTIFS = {'heart': 'trái tim', 'flower': 'hoa', 'butterfly': 'cánh bướm', 'infinity': 'vô cực',
          'star': 'ngôi sao', 'moon': 'mặt trăng', 'teardrop': 'giọt nước', 'clover': 'cỏ bốn lá',
          'leaf': 'lá', 'geometric': 'hình học', 'zodiac': 'hoàng đạo'}
CATEGORY_CONTROLS = {
    1: ('ring-shape', 'ring-stone-shape', 'ring-mode'),
    2: ('necklace-chain', 'pendant', 'necklace-stones'),
    3: ('earring-type', 'earring-shape', 'earring-size', 'earring-lock', 'earring-symmetry'),
    4: ('bracelet-style', 'charm'),
}


def _control_phrase(field, value):
    # Only closed choices are rendered. Other/letter/name/private text is never interpreted.
    if value not in CHOICES[field] or value in {'other', 'Khác', 'none', 'letter', 'name'}:
        return None
    if field in {'pendant', 'charm'}:
        motif = MOTIFS.get(value)
        if field == 'pendant' and value == 'moon':
            return 'mặt dây hình mặt trăng'
        return ('mặt ' if field == 'pendant' else 'charm hình ') + motif if motif else None
    if field == 'ring-mode':
        return {'single': 'nhẫn đơn', 'pair': 'nhẫn đôi'}[value]
    if field == 'earring-symmetry':
        return {'symmetric': 'đối xứng', 'asymmetric': 'bất đối xứng'}[value]
    prefix = {'ring-shape': 'dáng ', 'ring-stone-shape': 'dáng đá ', 'earring-type': 'kiểu ',
              'earring-shape': 'dáng ', 'earring-size': 'cỡ '}.get(field, '')
    return prefix + value.lower()


def grounded_explanation(inputs, aliases, evidence, taxonomy_names):
    """Return a bounded rationale and aliases actually used, without modifying inputs.

    GenerationInput is built by the server from the authenticated current brief.
    E0 must be its structured requirement evidence, not catalog/similarity data.
    Existing history CitationAlias summaries have no verified value mapping;
    do not parse them into preferences or purchases. Current brief is sufficient.
    """
    eid = aliases.get('E0')
    matches = [e for e in evidence if e['evidence_id'] == eid]
    if len(matches) != 1 or matches[0]['kind'] != 'requirement' or matches[0]['trust'] != 'customer_request_not_fact':
        raise ValueError('Missing current requirement evidence')
    facts = matches[0]['facts']
    public = facts.get('public_requirements', {})
    if public.get('category') != str(inputs.category_id):
        raise ValueError('Current requirement category mismatch')
    for field, selected in [('material', inputs.material_id), ('gemstone', inputs.gemstone_id)]:
        if selected is not None and public.get(field) != str(selected):
            raise ValueError('Current requirement taxonomy mismatch')
    if inputs.stone_free and facts.get('stone_policy') != 'without_stones':
        raise ValueError('Current stone-free evidence missing')

    base = 'Thiết kế ' + CATEGORIES[inputs.category_id]
    if inputs.material_id is not None:
        name = taxonomy_names['material'].get(inputs.material_id)
        if not name:
            raise ValueError('Current material label missing')
        base += ' ' + name[0].lower() + name[1:]
    if inputs.stone_free:
        base += ' không đá'
    elif inputs.gemstone_id is not None:
        name = taxonomy_names['gemstone'].get(inputs.gemstone_id)
        if not name:
            raise ValueError('Current gemstone label missing')
        base += ' với đá ' + name
    base += ' theo yêu cầu hiện tại'
    clauses = []
    fields = ('style', 'occasion', *CATEGORY_CONTROLS[inputs.category_id], 'theme', 'color')
    for field in fields:
        value = inputs.controls.get(field)
        if value is None:
            continue
        if public.get(field) != value:
            raise ValueError('Current design control evidence mismatch')
        if field == 'style':
            phrase = 'phong cách ' + STYLES[value] if value in STYLES else None
        elif field == 'occasion':
            phrase = ('phù hợp ' if value == 'everyday' else 'cho dịp ') + OCCASIONS[value] if value in OCCASIONS else None
        elif field == 'theme':
            phrase = 'chủ đề ' + THEMES[value] if value in THEMES else None
        elif field == 'color':
            phrase = 'màu ' + COLORS[value] if value in COLORS else None
        else:
            phrase = _control_phrase(field, value)
            if inputs.stone_free and field == 'ring-stone-shape':
                phrase = None
        if phrase:
            # Drop a whole optional clause at the existing bound; never clip Unicode/evidence.
            candidate = base + ', ' + ', '.join([*clauses, phrase]) + '.'
            if len(candidate) <= 240:
                clauses.append(phrase)
    reason = base + (', ' + ', '.join(clauses) if clauses else '') + '.'
    if not 1 <= len(reason) <= 240:
        raise ValueError('Grounded explanation length exceeded')
    return reason, ('E0',)
