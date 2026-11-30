"""Discuss previous ranked cards with fresh catalog facts, never new candidates."""
from decimal import Decimal
import re
from shared.retrieval_limits import SourceGate
from jewelry_agents.entity_linking import normalize
from jewelry_agents.business_catalog import fetch_catalog
from jewelry_agents.intent_router import classify_query

_gate=SourceGate('product-discussion',timeout=4,cooldown=10)
_ORDINAL={'mot':1,'nhat':1,'hai':2,'ba':3,'tu':4,'bon':4,'nam':5}
_REFERENCE=re.compile(r'\b(?:mau|san pham)\s+(?:thu\s+|so\s+)?(\d+|mot|nhat|hai|ba|tu|bon|nam)\b')


def catalog_information_reply(message, top_k=3):
    """Exact catalog identities for factual questions, never semantic substitutes."""
    from jewelry_agents.query_reference import reference_request
    from jewelry_agents.business_catalog import CatalogUnavailable
    from shared.retrieval_limits import SourceUnavailable
    text = normalize(message)
    sku_codes = re.findall(r'\bsp\d+\b', text)
    explicit_code = re.search(r'\b(?:sku|ma san pham|ma hang|ma sp)\s+([a-z0-9-]+)\b', text)
    named_request = re.search(r'\b(?:shop\s+)?co\s+((?:nhan|day chuyen|lac tay|bong tai)\s+.+?)\s+khong\b', text)
    if named_request and re.search(r'\b(?:duoi|tren|tu|den|trieu|nghin|vang|bac|nam|nu|cho|bang|gia|chat lieu|da)\b', named_request.group(1)):
        named_request = None  # Availability with shopping constraints is still search.
    factual = bool(sku_codes or explicit_code or named_request or
                   re.search(r'\bgia bao nhieu\b|\bbao nhieu\b|\bxin gia\b|\bbiet gia\b|\bchat lieu\b|\blam bang\b', text))
    if not factual or reference_request(message)['active']:
        return None
    # Ordinal references belong to discussion_reply and its conversation state.
    if re.search(r'\bmau (?:dau|cuoi|nay|do|thu|so|mot|hai|ba)\b', text):
        return None
    result = {'success': True, 'intent': 'product_information', 'status': 'ok', 'products': []}
    try:
        catalog = _gate.call(fetch_catalog)
    except (CatalogUnavailable, SourceUnavailable):
        return {**result, 'success': False, 'status': 'catalog_unavailable',
                'answer': 'Tạm thời chưa xác minh được giá và thuộc tính sản phẩm. Bạn vui lòng thử lại sau.'}
    codes = set(sku_codes + ([explicit_code.group(1)] if explicit_code else []))
    if codes:
        items = [p for p in catalog.values() if normalize(p.get('SKU', '')) in codes]
    else:
        names = {p['ProductName'] for p in catalog.values()
                 if ' '+normalize(p['ProductName'])+' ' in ' '+text+' '}
        if not names and not named_request:
            return None
        if named_request and not names:
            items = []
        else:
            items = [p for p in catalog.values() if p['ProductName'] in names]
    if not items:
        return {**result, 'answer': 'Không tìm thấy sản phẩm có đúng mã hoặc tên bạn hỏi trong danh mục hiện tại. Bạn kiểm tra lại tên hoặc SKU nhé.'}
    items = sorted(items, key=lambda p: p['ProductID'])
    from .rag_service import build_safe_answer
    selected = items[:top_k]
    answer = build_safe_answer(selected)
    if len(items) > 1:
        answer = f'Có {len(items)} sản phẩm khớp tên bạn hỏi, mỗi SKU có giá và thuộc tính riêng. Bạn chọn SKU để xác định đúng mẫu.\n\n' + answer
    answer += '\n' + '\n'.join(f"SKU: {p['SKU']}" for p in selected)
    return {**result, 'products': selected, 'answer': answer, 'verified_source': 'business_api'}


def previous_reference_query(message, previous):
    """Compile related-card references to the established product-ID contract."""
    from jewelry_agents.query_reference import reference_request
    from jewelry_agents.dialogue_state_controller import identity_request
    if (not reference_request(message)['active'] or identity_request(message)
            or classify_query(message) in {'restricted_request', 'unverified_policy', 'shipping_policy', 'customer_order_guidance'}):
        return None
    text = normalize(message)
    products = (previous or {}).get('products', [])
    matches = list(_REFERENCE.finditer(text))
    positions = [int(m.group(1)) if m.group(1).isdigit() else _ORDINAL[m.group(1)] for m in matches]
    if not matches and re.search(r'\bmau (?:dau|dau tien)\b', text):
        positions = [1]
    if not positions and len(products) == 1 and re.search(r'\bmau (?:nay|do|vua xem)\b', text):
        positions = [1]
    if not positions and not re.search(r'\bmau (?:nay|do|vua xem|thu|so)\b', text):
        return None  # Explicit name/ID resolution remains owned by retrieval.
    if len(positions) != 1 or not 1 <= positions[0] <= len(products):
        return {'success': True, 'status': 'clarification_required', 'intent': 'clarification', 'products': [],
                'answer': 'Bạn muốn tìm mẫu tương tự mẫu số mấy trong danh sách trước? Mình cần một mẫu tham chiếu xác định.'}
    pid = products[positions[0]-1].get('ProductID')
    if type(pid) is not int or pid <= 0:
        return {'success': False, 'status': 'reference_unavailable', 'intent': 'clarification', 'products': [],
                'answer': 'Mình chưa xác minh được mã của mẫu tham chiếu.'}
    query = _REFERENCE.sub('', text)
    query = re.sub(r'\bmau (?:dau tien|dau|nay|do|vua xem)\b', '', query)
    return query + ' với sản phẩm ' + str(pid)


def discussion_reply(message,previous):
    text=normalize(message)
    if classify_query(message) in {'restricted_request','shipping_policy','unverified_policy','customer_order_guidance'}:
        return None
    from jewelry_agents.query_reference import reference_request
    if reference_request(message)['active']:
        # A catalog product ID is not an ordinal card position. Related-product
        # requests must reach graph retrieval even without earlier chat cards.
        return None
    # Never reinterpret shopping, account or policy operations as card discussion.
    if any(word in text for word in ('mat khau','doanh thu','don hang','bao hanh','doi tra',
                                     'mua ngay','dat hang','giong','tuong tu','tim them','goi y them')):
        return None
    products=(previous or {}).get('products',[])
    compare='so sanh' in text
    positions=[]
    for match in _REFERENCE.finditer(text):
        value=match.group(1)
        position=int(value) if value.isdigit() else _ORDINAL[value]
        if position not in positions:positions.append(position)
    if compare and not positions and re.search(r'\b(?:hai|2) mau (?:dau|vua)\b',text):positions=[1,2]
    if 'mau dau' in text and 1 not in positions:positions.append(1)
    if 'mau cuoi' in text and products and len(products) not in positions:positions.append(len(products))
    referring=bool(positions or any(term in text for term in ('mau nay','mau do','hai mau','2 mau')))
    if not referring or not (compare or any(term in text for term in
            ('tai sao','vi sao','chat lieu','loai da','gia bao nhieu','con hang','khac nhau','noi ro','giai thich'))):
        return None
    result={'success':True,'intent':'product_discussion','products':[],'referenced_product_ids':[],
            'status':'clarification_required','response_mode':'grounded_product_discussion'}
    if not products:
        return {**result,'answer':'Mình chưa có danh sách mẫu trong cuộc trò chuyện này. Bạn gửi mã sản phẩm hoặc yêu cầu tìm mẫu trước nhé.'}
    if not positions and len(products)==1:positions=[1]
    if not positions or (compare and len(positions)<2):
        return {**result,'answer':'Bạn muốn nói đến những mẫu nào trong danh sách vừa rồi? Ví dụ: “so sánh mẫu thứ nhất và mẫu thứ hai”.'}
    if len(positions)>3 or any(not 1<=i<=len(products) for i in positions):
        return {**result,'answer':'Số thứ tự bạn nêu chưa khớp danh sách vừa rồi. Bạn chọn lại số thứ tự hoặc gửi mã sản phẩm nhé.'}
    selected=[products[i-1] for i in positions]
    ids=[item['ProductID'] for item in selected]
    result['referenced_product_ids']=ids
    try:
        catalog=_gate.call(fetch_catalog)
        current=[catalog[pid] for pid in ids]
        lines=[]
        prices=[]
        for item in current:
            price=Decimal(str(item['Price']))
            if not price.is_finite() or price<0:raise ValueError('Invalid price')
            prices.append(price)
            amount=f'{price:,.0f}'.replace(',','.')
            lines.append(f"• {item['ProductName']} (mã {item['ProductID']}): {item['Material']}; đá {item['Gemstone']}; {amount} ₫; tồn kho {item['Stock']}.")
        if compare:
            difference=max(prices)-min(prices)
            detail=('Các mẫu đang có cùng giá.' if difference==0 else
                    'Chênh lệch giữa giá cao nhất và thấp nhất là '+f'{difference:,.0f}'.replace(',','.')+' ₫.')
            answer='Mình so sánh đúng các mẫu bạn chọn, với giá và tồn kho vừa kiểm tra:\n'+'\n'.join(lines)+'\n'+detail
        else:
            answer='Đây là thông tin hiện tại của mẫu bạn đang hỏi:\n'+'\n'.join(lines)
            if 'tai sao' in text or 'vi sao' in text:
                answer+='\nMẫu này có trong danh sách tham khảo cho yêu cầu trước. Giá và tồn kho là dữ liệu kiểm tra được; chúng chưa chứng minh mẫu hợp sở thích hoặc có nhãn phong cách bạn muốn.'
        return {**result,'status':'ok','answer':answer,'verified_source':'business_api'}
    except Exception:
        # Do not use the old card price as though it were a current observation.
        return {**result,'status':'catalog_unavailable',
                'answer':'Mình hiểu bạn đang hỏi các mẫu vừa xem, nhưng chưa đối chiếu được thông tin hiện tại. Mình giữ nguyên các mã đã chọn và không thay bằng sản phẩm khác.'}
