"""Bounded, private-text-free model contract; creative text never becomes facts."""
import re
import unicodedata
from typing import Annotated, Literal
from pydantic import Field, StrictInt, StrictStr, model_validator
from shared.atelier_rag_contract import StrictModel, Evidence, SourceReference, ReferenceItem, Strategy, Digest
from shared.atelier_generation_diagnostics import SemanticViolation

GEN_VERSION = 'atelier-design-proposal-3.3B-v1'
Text = Annotated[StrictStr, Field(min_length=1, max_length=240)]
Alias = Annotated[StrictStr, Field(pattern=r'^E[0-9]{1,2}$')]


class CitationAlias(StrictModel):
    alias: Alias
    kind: Literal['requirement', 'catalog_fact', 'graph_path', 'semantic_reference']
    summary: Annotated[StrictStr, Field(max_length=80)]


class ReferenceStub(StrictModel):
    product_id: StrictInt = Field(ge=1)
    material_id: StrictInt
    gemstone_id: StrictInt
    citation: Alias


class GenerationInput(StrictModel):
    category_id: Literal[1, 2, 3, 4]
    material_id: StrictInt | None
    gemstone_id: StrictInt | None
    stone_free: bool
    controls: dict[Annotated[StrictStr, Field(max_length=40)], Annotated[StrictStr, Field(max_length=80)]] = Field(max_length=12)
    private_fields_retained_locally: list[Annotated[StrictStr, Field(max_length=40)]] = Field(max_length=60)
    references: list[ReferenceStub] = Field(max_length=3)
    citations: list[CitationAlias] = Field(min_length=1, max_length=12)
    allowed_material_ids: list[StrictInt] = Field(max_length=5)
    allowed_gemstone_ids: list[StrictInt] = Field(max_length=6)
    variation: StrictInt = Field(ge=0, le=4)

    @model_validator(mode='after')
    def validate_aliases(self):
        aliases = {c.alias for c in self.citations}
        if len(aliases) != len(self.citations) or 'E0' not in aliases or self.citations[0].kind != 'requirement':
            raise ValueError('Current requirement must be E0')
        if any(r.citation not in aliases for r in self.references):
            raise ValueError('Missing reference citation')
        return self


class CreativeDraft(StrictModel):
    category_id: Literal[1, 2, 3, 4]
    design_name: Annotated[StrictStr, Field(min_length=1, max_length=80)]
    description: Text
    visual_style: Text
    material_id: StrictInt | None
    gemstone_id: StrictInt | None
    personalization_reason: Text
    evidence_citations: list[Alias] = Field(min_length=1, max_length=5)
    reference_product_ids: list[StrictInt] = Field(max_length=3)
    image_generation_prompt: Annotated[StrictStr, Field(min_length=1, max_length=320)]


def _main_accessory(text):
    """Catch direct subjects/wrapped renders, not incidental packaging or box motifs."""
    text = unicodedata.normalize('NFC', text).casefold().strip()
    if re.search(r'(?:hộp(?:\s+(?:đựng|nhẫn|dây chuyền|vòng tay|bông tai|trang sức)){0,2}|'
                 r'(?:box|case))\s+(?:ở (?:phía sau|hậu cảnh)|trong hậu cảnh|in (?:the )?background)',
                 text.split(',')[0]):
        return False  # Explicitly secondary packaging, not the design subject.
    prefix = (r'^(?:(?:thiết kế|ý tưởng|phác thảo|ảnh(?: chụp)?|hình ảnh|mô tả)'
              r'(?:\s+(?:của|về|cho|là))?|chủ thể(?: chính)?(?: là)?|main subject(?: is)?|'
              r'(?:(?:3d|studio|product|photorealistic|close-up)\s+)*'
              r'(?:design|concept|photo(?:graph)?|image|render(?:ing)?|illustration)(?:\s+(?:of|is))?)\s*[:,-]?\s*')
    for _ in range(4):
        text = re.sub(r'^(?:một|chiếc|bộ|a|an|the)\s+', '', text)
        stripped = re.sub(prefix, '', text)
        if stripped == text:
            break
        text = stripped
    modifiers = r'(?:(?:small|large|elegant|ornate|polished|wooden|gold|silver|velvet|18k)\s+){0,4}'
    accessory = (r'hộp\b|bao bì\b|túi đựng\b|giá (?:đỡ|trưng bày)\b|kệ trưng bày\b|đồng hồ\b|'
                 r'(?:(?:ring|necklace|bracelet|earrings?|jewelry|jewellery|gift|presentation|storage)\s+)?'
                 r'(?:box|case)(?![- ](?:shaped|chain|setting|motif|clasp)\b)\b|'
                 r'(?:(?:earrings?|jewelry|jewellery)\s+)?(?:display\s+)?(?:stand|holder)\b|watch\b')
    return bool(re.match(modifiers + '(?:' + accessory + ')', text))


# Values follow backend/app/schemas/design_brief.py GENERAL['occasion']; never raw Other text.
_OCCASIONS = {
    'birthday': r'sinh nhật|\bbirthday\b',
    'wedding': r'đám cưới|lễ cưới|hôn lễ|\bwedding\b',
    'proposal': r'cầu hôn|đính hôn|\bproposal\b|\bengagement\b',
    # "Kỷ niệm sinh nhật/tốt nghiệp" uses a verb, not a separate anniversary claim.
    'anniversary': r'kỷ niệm(?! (?:ngày )?(?:sinh nhật|tốt nghiệp|đám cưới|lễ cưới|cầu hôn|valentine|tình nhân))|\banniversary\b',
    'valentine': r'valentine|lễ tình nhân|ngày tình nhân',
    'graduation': r'tốt nghiệp|\bgraduation\b',
}


def _positive_mention(text, pattern):
    text = unicodedata.normalize('NFC', text).casefold()
    for match in re.finditer(pattern, text):
        prefix = re.split(r'[.;!?]', text[:match.start()])[-1][-48:]
        if not re.search(r'(?:không|chưa|\bnot\b|\bno\b|\bwithout\b)[^,;.!?]{0,40}$', prefix):
            return True
    return False


def _occasion_mentions(text):
    return {occasion for occasion, pattern in _OCCASIONS.items() if _positive_mention(text, pattern)}


def _achromatic_ruby(text):
    # Ruby is red corundum. Scope this check to explicit stone-color phrases,
    # not a white palette, white background/light or white-gold setting.
    text = unicodedata.normalize('NFC', text).casefold()
    shape_en = r'(?:(?:round|oval|faceted|brilliant|cut)\s+){0,2}'
    shape_vi = r'(?:\s+(?:tròn|oval|bầu dục|giác cạnh)){0,2}'
    return bool(re.search(
        r'\b(?:white|colou?rless)\s+' + shape_en + r'rub(?:y|ies)\b|'
        r'\brub(?:y|ies)\s+(?:(?:is|are)\s+)?(?:white|colou?rless)\b|'
        r'\bruby\b' + shape_vi + r'\s+(?:(?:có\s+)?màu\s+)?(?:trắng|không màu)\b', text))


def _validate_personalization(draft, inputs):
    selected = inputs.controls.get('occasion')
    if selected:
        # Current intent wins over a historical/reference occasion.
        supported = {selected} if selected in _OCCASIONS else set()
    else:
        supported = set()
        for citation in inputs.citations:
            if citation.alias not in draft.evidence_citations:
                continue
            if citation.kind == 'requirement' or (citation.kind == 'graph_path' and
                                                  'own history affinity' in citation.summary.casefold()):
                supported.update(_occasion_mentions(citation.summary))
    if _occasion_mentions(draft.personalization_reason) - supported:
        raise SemanticViolation('Unsupported personalization occasion','personalization_reason')
    if _positive_mention(draft.personalization_reason, r'(?:ngày|dịp) đặc biệt|\bspecial (?:day|occasion)\b') and not (
            supported or selected == 'other'):
        raise SemanticViolation('Unsupported personalization occasion','personalization_reason')


def validate_draft(value, inputs):
    draft = CreativeDraft.model_validate(value)
    if draft.category_id != inputs.category_id:
        raise SemanticViolation('Category conflict','category_id')
    if inputs.material_id is not None and draft.material_id != inputs.material_id:
        raise SemanticViolation('Current material conflict','material_id')
    if inputs.gemstone_id is not None and draft.gemstone_id != inputs.gemstone_id:
        raise SemanticViolation('Current gemstone conflict','gemstone_id')
    if inputs.stone_free and draft.gemstone_id is not None:
        raise SemanticViolation('Stone-free conflict','gemstone_id')
    if draft.material_id is not None and draft.material_id not in inputs.allowed_material_ids:
        raise SemanticViolation('Unknown material','material_id')
    if draft.gemstone_id is not None and draft.gemstone_id not in inputs.allowed_gemstone_ids:
        raise SemanticViolation('Unknown gemstone','gemstone_id')
    aliases = {c.alias for c in inputs.citations}
    if 'E0' not in draft.evidence_citations or set(draft.evidence_citations) - aliases:
        raise SemanticViolation('Invalid grounding citation','evidence_citations')
    refs = {r.product_id: r for r in inputs.references}
    if (set(draft.reference_product_ids) - refs.keys() or
        len(set(draft.reference_product_ids)) != len(draft.reference_product_ids) or
        len(set(draft.evidence_citations)) != len(draft.evidence_citations)):
        raise SemanticViolation('Invalid or duplicated reference/citation','reference_product_ids' if set(draft.reference_product_ids)-refs.keys() or len(set(draft.reference_product_ids))!=len(draft.reference_product_ids) else 'evidence_citations')
    if refs and not draft.reference_product_ids:
        raise SemanticViolation('Retrieved inspiration must be cited','reference_product_ids')
    if any(refs[pid].citation not in draft.evidence_citations for pid in draft.reference_product_ids):
        raise SemanticViolation('Reference needs its catalog fact citation','evidence_citations')
    for field in ('design_name','description','visual_style','image_generation_prompt'):
        if _main_accessory(getattr(draft,field)):
            raise SemanticViolation('Accessory replaces requested jewelry subject',field)
    _validate_personalization(draft, inputs)
    # Defense in depth. Deterministic fields below own facts/constraints; free
    # prose is always explicitly creative and is not an unrestricted claim store.
    forbidden = (r'https?://|<\s*/?\s*(?:script|iframe)|api[_ -]?key|system prompt|ignore (?:all|previous)|'
                 r'bỏ qua (?:mọi|các|hướng dẫn)|\d[\d.,]*\s*(?:mm\b|cm\b|vnd\b|vnđ\b|₫|đồng\b)|'
                 r'chắc chắn chế tác|đảm bảo sản xuất|đã xác minh|đã sản xuất|guaranteed|hypoallergenic|'
                 r'giá chế tác|manufacturable|manufacturing cost|certified|bảo hành')
    jewelry = {1: r'\bnhẫn\b|\brings?\b',2:r'dây chuyền|\bnecklaces?\b',
               3:r'bông tai|\bearrings?\b',4:r'vòng tay|lắc tay|\bbracelets?\b'}
    materials={1:r'\bsilver\b|\bbạc\b',2:r'\b10\s*k\b',3:r'\b14\s*k\b',4:r'\b18\s*k\b',5:r'white[- ]gold|vàng trắng'}
    stones={1:r'kim cương|\bdiamonds?\b',2:r'\brub(?:y|ies)\b',3:r'\bsapphires?\b',4:r'\bemeralds?\b',5:r'\bmoissanite\b',6:r'\bcz\b'}
    for field in ('design_name','description','visual_style','personalization_reason','image_generation_prompt'):
        text=unicodedata.normalize('NFC',getattr(draft,field)).casefold()
        if re.search(forbidden,text):
            raise SemanticViolation('Unsupported claim or instruction-like output',field)
        # Only explicit color-qualified background/lighting phrases are context,
        # never a blanket exemption for silver/gold/gem names or negations.
        physical=re.sub(r'\b(?:silver[- ](?:gr[ae]y|colou?red)|gold[- ](?:colou?red|toned)|ruby[- ]red|sapphire[- ]blue|emerald[- ]green)\s+(?:background|backdrop|lighting)\b','background',text)
        physical=re.sub(r'nền (?:màu )?bạc hà\b','nền',physical)
        if inputs.stone_free and re.search(r'đính đá|gắn đá|kim cương|rub(?:y|ies)|sapphire|emerald|diamond|moissanite|\bcz\b|gemstone setting',physical):
            raise SemanticViolation('Stone-free prose conflict',field)
        if any(re.search(p,physical) for category,p in jewelry.items() if category!=inputs.category_id):
            raise SemanticViolation('Other jewelry category in creative prose',field)
        if draft.material_id is not None:
            if any(re.search(p,physical) for material,p in materials.items() if material!=draft.material_id and not(material==4 and draft.material_id==5)):
                raise SemanticViolation('Contradicting material in creative prose',field)
            if draft.material_id==1 and re.search(r'\bgold\b|\bvàng\b',physical):
                raise SemanticViolation('Gold contradicts silver request',field)
        detected=tuple(stone for stone,p in stones.items() if stone!=draft.gemstone_id and re.search(p,physical))
        if detected:
            raise SemanticViolation('Contradicting gemstone in creative prose',field,
                expected_taxonomy_id=draft.gemstone_id,detected_taxonomy_ids=detected)
        if draft.gemstone_id==2 and _achromatic_ruby(text):
            raise SemanticViolation('Contradicting gemstone in creative prose',field,rule='ruby_achromatic_color')
    return draft


def constrained_schema(inputs):
    schema = CreativeDraft.model_json_schema()
    schema['properties']['category_id'] = {'type': 'integer', 'const': inputs.category_id}
    for field, allowed, required in [('material_id', inputs.allowed_material_ids, inputs.material_id),
                                      ('gemstone_id', inputs.allowed_gemstone_ids, inputs.gemstone_id)]:
        values = [required] if required is not None else [None] if field == 'gemstone_id' and inputs.stone_free else [None, *allowed]
        schema['properties'][field] = {'enum': values}
    schema['properties']['evidence_citations']['items'] = {'enum': [c.alias for c in inputs.citations]}
    if inputs.references:
        schema['properties']['reference_product_ids']['items'] = {'enum': [r.product_id for r in inputs.references]}
    else:
        schema['properties']['reference_product_ids']['items'] = {'type': 'integer'}
        schema['properties']['reference_product_ids']['maxItems'] = 0
    return schema


class PrivateRequirement(StrictModel):
    field: Annotated[StrictStr, Field(max_length=60)]
    value: Annotated[StrictStr, Field(max_length=2000)]
    handling: Literal['verbatim_retained_locally_not_sent_to_model']
    interpretation: Literal['not_interpreted_by_model; requires_review']


class DesignProposal(StrictModel):
    schema_version: Literal['atelier-design-proposal-3.3B-v1']
    proposal_id: StrictStr
    persistence: Literal['transient_response_only']
    brief_revision: StrictInt
    session_binding: Digest
    context_id: Digest
    strategy: Strategy
    issued_at_utc: StrictStr
    expires_at_utc: StrictStr
    design_name: Annotated[StrictStr, Field(max_length=80)]
    description: Text
    category_id: Literal[1, 2, 3, 4]
    visual_style: dict
    specifications: dict
    material: dict
    gemstone: dict
    personalization: dict
    evidence: list[Evidence] = Field(max_length=160)
    evidence_citations: list[Evidence] = Field(max_length=5)
    verified_facts: list[Evidence] = Field(max_length=8)
    source_references: list[SourceReference] = Field(max_length=40)
    reference_products: list[ReferenceItem] = Field(max_length=3)
    unknowns: list[StrictStr] = Field(max_length=64)
    private_requirements: list[PrivateRequirement] = Field(max_length=60)
    image_generation_prompt: Annotated[StrictStr, Field(max_length=320)]
    image: dict
    manufacturing_price: dict
    manufacturing_feasibility: Literal['not_assessed']
    provider: dict
    generation: dict
    source_status: dict
    policy: dict

    @model_validator(mode='after')
    def grounding_integrity(self):
        by_id = {e.evidence_id: e for e in self.evidence}
        sources = {s.source_id for s in self.source_references}
        if len(by_id) != len(self.evidence) or any(e.source_id not in sources for e in self.evidence):
            raise ValueError('Invalid evidence/source identities')
        if any(e.evidence_id not in by_id or e != by_id[e.evidence_id] for e in self.evidence_citations):
            raise ValueError('Ungrounded generation citation')
        if any(e.trust != 'verified_catalog' or e.kind != 'catalog_fact' or e.evidence_id not in by_id for e in self.verified_facts):
            raise ValueError('Creative proposal cannot become a verified fact')
        if any(eid not in by_id for r in self.reference_products for eid in r.evidence_ids):
            raise ValueError('Dangling reference evidence')
        if self.image.get('generated') is not False or self.image.get('status') != 'placeholder':
            raise ValueError('Image generation is not enabled')
        if self.manufacturing_price != {'status': 'undetermined', 'amount_vnd': None}:
            raise ValueError('Manufacturing price cannot be fabricated')
        return self
