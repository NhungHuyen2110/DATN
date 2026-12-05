"""Deterministic visual allowlist. Never forward creative/raw/private text."""
from shared.atelier_dispatch import digest
from shared.atelier_image import ImageError

VERSION = 'atelier-private-image-prompt-v2-jewelry-color'
CATEGORIES = {1: 'ring', 2: 'necklace', 3: 'pair of earrings as one jewelry set', 4: 'bracelet'}
MATERIALS = {1: '925 silver', 2: '10 karat gold', 3: '14 karat gold', 4: '18 karat gold', 5: '18 karat white gold'}
GEMS = {1: 'diamond', 2: 'red ruby', 3: 'sapphire', 4: 'emerald', 5: 'moissanite', 6: 'cubic zirconia'}
CONTROLS = {
    'color': {v: v + ' color accents on the jewelry itself, preserving the specified metal and gemstone; do not satisfy jewelry color through background or lighting' for v in ('white', 'gold', 'pink', 'red', 'blue', 'green', 'purple', 'black')},
    'style': {v: v + ' styling' for v in ('elegant', 'minimalist', 'refined')},
    'ring-shape': dict(zip(('Trơn', 'Solitaire', 'Halo', 'Đính đá quanh thân', 'Xoắn', 'Hoa', 'Trái tim', 'Vô cực', 'Hình học'),
                          ('plain band', 'solitaire setting', 'halo setting', 'pave band', 'twisted band', 'floral motif', 'heart motif', 'infinity motif', 'geometric motif'))),
    'ring-stone-shape': dict(zip(('Tròn', 'Oval', 'Trái tim', 'Vuông', 'Giọt nước', 'Chữ nhật', 'Marquise'),
                               ('round stone', 'oval stone', 'heart cut stone', 'square stone', 'pear cut stone', 'rectangular stone', 'marquise stone'))),
    'necklace-chain': dict(zip(('Dây mảnh', 'Mắt xích', 'Dây bi', 'Dây hộp', 'Dây xoắn'),
                              ('fine chain', 'link chain', 'bead chain', 'box chain', 'twisted chain'))),
    'necklace-stones': {'Một viên chủ': 'one focal stone', 'Viền mặt dây': 'stone border around pendant', 'Rải dọc dây': 'stones spaced along chain', 'Cụm đá': 'stone cluster'},
    'bracelet-style': {'Mắt xích': 'link bracelet', 'Dây mảnh': 'fine chain bracelet', 'Chuỗi hạt': 'beaded bracelet', 'Dây rút': 'adjustable bracelet'},
    'earring-type': {'Nụ': 'stud earrings', 'Khoen': 'hoop earrings', 'Dài': 'drop earrings'},
    'earring-shape': {'Tròn': 'round shape', 'Oval': 'oval shape', 'Trái tim': 'heart motif', 'Hoa': 'floral motif', 'Giọt nước': 'teardrop shape', 'Hình học': 'geometric shape', 'Mặt trăng': 'moon motif', 'Cánh bướm': 'butterfly motif', 'Chiếc lá': 'leaf motif', 'Cỏ bốn lá': 'clover motif'},
    'earring-lock': {'Chốt đẩy': 'push back closure', 'Chốt vặn': 'screw back closure', 'Khóa bật': 'hinged closure', 'Móc': 'hook closure', 'Kẹp': 'clip closure'},
    'earring-symmetry': {'symmetric': 'symmetric pair', 'asymmetric': 'asymmetric pair'},
}
MOTIFS = {v: v + ' motif' for v in ('heart', 'flower', 'butterfly', 'infinity', 'star', 'moon', 'teardrop', 'clover', 'leaf', 'geometric')}
CONTROLS.update(pendant=MOTIFS, charm=MOTIFS)
CATEGORY_FIELDS = {1: ('ring-shape', 'ring-stone-shape'), 2: ('necklace-chain', 'necklace-stones', 'pendant'),
                   3: ('earring-type', 'earring-shape', 'earring-lock', 'earring-symmetry'), 4: ('bracelet-style', 'charm')}


def build(proposal, requirements, proposal_sha256):
    if digest(proposal) != proposal_sha256:
        raise ImageError('proposal_integrity')
    try:
        intent = requirements['intent']; form = intent['form']
        category = proposal['category_id']; material = proposal['material']['id']; gem = proposal['gemstone']['id']
        if (type(category) is not int or category not in CATEGORIES or str(category) != form['category'] or
                type(material) is not int or material not in MATERIALS or (gem is not None and (type(gem) is not int or gem not in GEMS)) or
                (form.get('material') and str(material) != form['material']) or
                (form.get('gemstone') and str(gem) != form['gemstone'])):
            raise ImageError('proposal_requirement_conflict')
        stone_free = intent['stone_policy'] == 'without_stones'
        if stone_free and gem is not None:
            raise ImageError('stone_free_conflict')
        parts = ['Studio product photography of one primary ' + CATEGORIES[category], MATERIALS[material],
                 'stone-free jewelry' if stone_free else GEMS.get(gem, 'no gemstone specified')]
        accepted_form = proposal['specifications']['customer_form']
        for field in ('color', 'style', *CATEGORY_FIELDS[category]):
            value = form.get(field)
            if value is None:
                continue
            if accepted_form.get(field) != value:
                raise ImageError('visual_requirement_conflict')
            if stone_free and field in ('ring-stone-shape', 'necklace-stones'):
                continue
            if stone_free and field == 'ring-shape' and value in ('Solitaire','Halo','Đính đá quanh thân'):
                continue
            phrase = CONTROLS[field].get(value)
            if phrase:
                parts.append(phrase)
        parts += ['clear metal detail' if stone_free else 'clear metal and stone detail', 'neutral background', 'no logo, watermark, text or engraving',
                  'visual design concept only, not a manufacturing or technical drawing']
        prompt = '; '.join(parts) + '.'
    except (KeyError, TypeError, ValueError):
        raise ImageError('invalid_accepted_proposal') from None
    if len(prompt) > 2048:
        raise ImageError('prompt_bound')
    return prompt
