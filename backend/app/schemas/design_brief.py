"""Approved Atelier form contract; requests are wishes, never product assertions."""
from decimal import Decimal, InvalidOperation
import re
import unicodedata
from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, field_validator

VERSION = '3.2A'
MAX_BUDGET = 999_999_999_999_999
MOTIFS = ('heart', 'flower', 'butterfly', 'infinity', 'star', 'moon', 'teardrop', 'clover',
          'leaf', 'geometric', 'zodiac', 'letter', 'name', 'other')
ZODIAC = ('Bạch Dương', 'Kim Ngưu', 'Song Tử', 'Cự Giải', 'Sư Tử', 'Xử Nữ',
          'Thiên Bình', 'Bọ Cạp', 'Nhân Mã', 'Ma Kết', 'Bảo Bình', 'Song Ngư')
GENERAL = {
    'category': ('1', '2', '3', '4'),
    'occasion': ('birthday', 'wedding', 'proposal', 'anniversary', 'valentine', 'graduation', 'everyday', 'other'),
    'audience': ('male', 'female'),
    'theme': ('love', 'nature', 'floral', 'ocean', 'zodiac', 'family', 'luck', 'other'),
    'season': ('spring', 'summer', 'autumn', 'winter'),
    'color': ('white', 'gold', 'pink', 'red', 'blue', 'green', 'purple', 'black'),
    'style': ('elegant', 'minimalist', 'refined'),
    'material': ('1', '2', '3', '4', '5'), 'gemstone': ('1', '2', '3', '4', '5', '6'),
}
CHOICES = {
    'ring-mode': ('single', 'pair'),
    'ring-shape': ('Trơn', 'Solitaire', 'Halo', 'Đính đá quanh thân', 'Xoắn', 'Hoa', 'Trái tim', 'Vô cực', 'Hình học', 'Khác'),
    'ring-stone-shape': ('Tròn', 'Oval', 'Trái tim', 'Vuông', 'Giọt nước', 'Chữ nhật', 'Marquise', 'Không đá'),
    'ring-engrave': ('no', 'yes'),
    'necklace-chain': ('Dây mảnh', 'Mắt xích', 'Dây bi', 'Dây hộp', 'Dây xoắn', 'Khác'),
    'pendant': (*MOTIFS, 'none'),
    'necklace-stones': ('Một viên chủ', 'Viền mặt dây', 'Rải dọc dây', 'Cụm đá', 'Không đính đá'),
    'bracelet-style': ('Mắt xích', 'Dây mảnh', 'Chuỗi hạt', 'Dây rút', 'Khác'),
    'charm': (*MOTIFS, 'none'),
    'earring-type': ('Nụ', 'Khoen', 'Dài'),
    'earring-shape': ('Tròn', 'Oval', 'Trái tim', 'Hoa', 'Giọt nước', 'Hình học', 'Mặt trăng', 'Cánh bướm', 'Chiếc lá', 'Cỏ bốn lá', 'Khác'),
    'earring-size': ('Nhỏ', 'Vừa', 'Lớn'),
    'earring-lock': ('Chốt đẩy', 'Chốt vặn', 'Khóa bật', 'Móc', 'Kẹp'),
    'earring-symmetry': ('symmetric', 'asymmetric'),
    'lettering-font': ('handwritten', 'modern', 'classic'), 'lettering-heart': ('no', 'yes'),
    'zodiac-sign': ZODIAC,
}
# name: (preset values, unit, minimum, maximum, step)
DIMENSIONS = {
    'ring-size-1': ((10, 12, 14, 16, 18, 20, 22), 'ni', '1', '40', '0.5'),
    'ring-size-2': ((10, 12, 14, 16, 18, 20, 22), 'ni', '1', '40', '0.5'),
    'ring-width': ((1.5, 2, 3, 4, 5, 6), 'mm', '0.5', '30', '0.1'),
    'necklace-length': ((40, 45, 50, 55, 60), 'cm', '10', '150', '0.5'),
    'wrist-size': ((14, 15, 16, 17, 18, 19, 20, 21), 'cm', '5', '50', '0.5'),
}
OTHER = ('occasion', 'theme', 'ring-shape', 'necklace-chain', 'pendant', 'bracelet-style', 'charm', 'earring-shape')
TEXT_LIMITS = {**{name + '-description': 500 for name in OTHER}, 'notes': 2000,
               'ring-engraving-1': 40, 'ring-engraving-2': 40, 'lettering-text': 30,
               'earring-left-design': 500, 'earring-right-design': 500}
CATEGORY_FIELDS = {
    '1': {'ring-mode', 'ring-size-1', 'ring-size-2', 'ring-shape', 'ring-stone-shape', 'ring-width',
          'ring-engrave', 'ring-engraving-1', 'ring-engraving-2', 'ring-shape-description'},
    '2': {'necklace-length', 'necklace-chain', 'necklace-chain-description', 'pendant', 'pendant-description',
          'necklace-stones', 'lettering-text', 'lettering-font'},
    '4': {'wrist-size', 'bracelet-style', 'bracelet-style-description', 'charm', 'charm-description',
          'charm-count', 'lettering-text', 'lettering-font', 'lettering-heart'},
    '3': {'earring-type', 'earring-shape', 'earring-shape-description', 'earring-size', 'earring-lock',
          'earring-symmetry', 'earring-left-design', 'earring-right-design'},
}
ALL_KEYS = set(GENERAL) | set(CHOICES) | set(TEXT_LIMITS) | set(DIMENSIONS) | {
    n + '-custom' for n in DIMENSIONS} | {'budget', 'charm-count'}


class IntentWrite(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    brief: dict[StrictStr, StrictStr] = Field(max_length=60)
    expected_revision: StrictInt = Field(ge=0)
    session_binding: StrictStr = Field(min_length=64, max_length=64, pattern='^[a-f0-9]+$')
    reference_product_id: StrictInt | None = Field(default=None, ge=1, le=2147483647)

    @field_validator('brief')
    @classmethod
    def bounded(cls, value):
        if any(len(k) > 60 or len(v) > 2000 for k, v in value.items()) or sum(map(len, value.values())) > 12000:
            raise ValueError('Brief vượt giới hạn dữ liệu')
        return value


class IntentReset(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_revision: StrictInt = Field(ge=0)
    session_binding: StrictStr = Field(min_length=64, max_length=64, pattern='^[a-f0-9]+$')


def invalid(name, message):
    raise ValueError(f'{name}: {message}')


def normalize(form):
    unknown = set(form) - ALL_KEYS
    if unknown:
        invalid('brief', 'Có trường không được hỗ trợ')
    cleaned = {}
    for name, raw in form.items():
        value = unicodedata.normalize('NFC', raw).strip()
        if any(unicodedata.category(ch) in {'Cc', 'Cs'} and not (name == 'notes' and ch in '\n\t\r') for ch in value):
            invalid(name, 'Ký tự không hợp lệ')
        if name in TEXT_LIMITS and len(value) > TEXT_LIMITS[name]:
            invalid(name, 'Nội dung quá dài')
        if value:
            cleaned[name] = value
    category = cleaned.get('category')
    if category not in GENERAL['category']:
        invalid('category', 'Chọn một trong bốn loại trang sức')
    allowed = set(GENERAL) | CATEGORY_FIELDS[category] | {'occasion-description', 'theme-description', 'notes', 'budget', 'zodiac-sign'}
    allowed.update(n + '-custom' for n in DIMENSIONS if n in allowed)
    ignored = set(cleaned) - allowed
    data = {k: v for k, v in cleaned.items() if k in allowed}

    def remove(*names):
        for name in names:
            if data.pop(name, None) is not None:
                ignored.add(name)

    def require(name):
        if not data.get(name):
            invalid(name, 'Vui lòng nhập nội dung cho lựa chọn này')

    pair = data.get('ring-mode') == 'pair'
    if not pair:
        remove('ring-size-2', 'ring-size-2-custom', 'ring-engraving-2')
    if data.get('ring-engrave') != 'yes':
        remove('ring-engraving-1', 'ring-engraving-2')
    else:
        require('ring-engraving-1')
        if pair:
            require('ring-engraving-2')
    if data.get('earring-symmetry') == 'asymmetric':
        require('earring-left-design'); require('earring-right-design')
    else:
        remove('earring-left-design', 'earring-right-design')
    decoration = data.get('pendant') or data.get('charm')
    if decoration in {'letter', 'name'}:
        require('lettering-text')
        content = data['lettering-text']
        if decoration == 'letter' and (len(content) != 1 or not content.isalpha()):
            invalid('lettering-text', 'Cần đúng một chữ cái')
        if decoration == 'name' and not all(unicodedata.category(c)[0] in {'L', 'M', 'N'} or c in " .'’‑-" for c in content):
            invalid('lettering-text', 'Tên chứa ký tự không hợp lệ')
    else:
        remove('lettering-text', 'lettering-font', 'lettering-heart')
    if not data.get('charm') or data.get('charm') == 'none':
        remove('charm-count')
    if decoration != 'zodiac' and data.get('theme') != 'zodiac':
        remove('zodiac-sign')
    else:
        require('zodiac-sign')
    for name in OTHER:
        if data.get(name) in {'other', 'Khác'}:
            require(name + '-description')
        else:
            remove(name + '-description')
    plain = data.get('ring-shape') == 'Trơn'
    no_pendant_stones = category == '2' and decoration in {'letter', 'name', 'none'}
    stone_less = plain or no_pendant_stones or (category == '4' and decoration in {'letter', 'name'}) or (
        data.get('ring-stone-shape') == 'Không đá' or data.get('necklace-stones') == 'Không đính đá')
    if stone_less and data.get('gemstone'):
        invalid('gemstone', 'Mâu thuẫn với lựa chọn không đính đá')
    if plain and data.get('ring-stone-shape'):
        invalid('ring-stone-shape', 'Nhẫn trơn không có yêu cầu hình dáng đá')
    if no_pendant_stones and data.get('necklace-stones'):
        invalid('necklace-stones', 'Bố trí đá không áp dụng cho mặt dây đã chọn')
    for name, options in (GENERAL | CHOICES).items():
        if name in data and data[name] not in options:
            invalid(name, 'Giá trị không nằm trong form đã duyệt')
    dimensions = {}
    for name, (presets, unit, minimum, maximum, step) in DIMENSIONS.items():
        selected = data.get(name)
        custom_name = name + '-custom'
        if selected != 'custom':
            remove(custom_name)
        if not selected:
            continue
        if selected != 'custom' and selected not in {str(p) for p in presets}:
            invalid(name, 'Chọn kích thước có sẵn hoặc Tùy chỉnh')
        if selected == 'custom':
            require(custom_name)
        raw = data[custom_name] if selected == 'custom' else selected
        if not re.fullmatch(r'\d{1,3}(?:\.\d{1,2})?', raw):
            invalid(name, 'Kích thước phải là số hữu hạn')
        number = Decimal(raw)
        if not Decimal(minimum) <= number <= Decimal(maximum) or (number - Decimal(minimum)) % Decimal(step):
            invalid(name, 'Kích thước ngoài khoảng hoặc sai bước nhập')
        canonical = format(number.normalize(), 'f')
        if selected == 'custom':
            data[custom_name] = canonical
        dimensions[name] = {'value': canonical, 'unit': unit, 'mode': 'custom' if selected == 'custom' else 'preset'}
    if 'charm-count' in data and (not re.fullmatch('[0-9]{1,2}', data['charm-count']) or not 1 <= int(data['charm-count']) <= 20):
        invalid('charm-count', 'Số charm từ 1 đến 20')
    if 'charm-count' in data:
        data['charm-count'] = str(int(data['charm-count']))
    budget = None
    if 'budget' in data:
        if len(data['budget']) > 27:
            invalid('budget', 'Nội dung ngân sách quá dài')
        match = re.fullmatch(r'(\d+|\d{1,3}(?:\.\d{3})+)(?:\s*(?:VNĐ|VND|₫|đ))?', data['budget'], re.IGNORECASE)
        if not match:
            invalid('budget', 'Ngân sách phải là số tiền nguyên VNĐ không âm')
        budget = str(int(match[1].replace('.', '')))
        if int(budget) > MAX_BUDGET:
            invalid('budget', 'Ngân sách vượt giới hạn 999.999.999.999.999 VNĐ')
        data['budget'] = budget
    return {'schema_version': VERSION, 'form': data, 'dimensions': dimensions,
            'budget_vnd': budget, 'stone_policy': 'without_stones' if stone_less else 'unspecified_or_requested',
            'ignored_fields': sorted(ignored)}
