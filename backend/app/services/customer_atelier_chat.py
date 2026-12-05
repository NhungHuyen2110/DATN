"""Read-only Business tool. No LLM, SQL generation, mutations or AI credentials."""
import re
from uuid import UUID
from sqlalchemy import select
from app.models import AtelierDesign as Design, Order
from app.services.atelier_review import LABELS
from shared.conversation import STORE, normalized


def retrieve(db, owner_id, *, design_id=None, order_id=None, order_code=None):
    designs = select(Design).where(Design.user_id==owner_id)
    orders = select(Order).where(Order.user_id==owner_id,Order.source=='custom')
    if design_id:
        designs = designs.where(Design.id==design_id)
        orders = orders.where(Order.custom_design_id==design_id)
    if order_id or order_code:
        match = Order.id==order_id if order_id else Order.code==order_code
        orders = orders.where(match)
        designs = designs.where(Design.id.in_(select(Order.custom_design_id).where(
            Order.user_id==owner_id,Order.source=='custom',match)))
    rows = db.scalars(designs.order_by(Design.created_at.desc(),Design.id).limit(21)).all()
    purchases = db.scalars(orders.order_by(Order.id.desc()).limit(21)).all()
    def design_fields(d):
        from app.services.atelier_pricing import official_amount
        from shared.atelier_dispatch import digest
        q = d.confirmed_pricing_snapshot or {}
        try:
            official = (d.status=='approved' and q.get('schema_version')=='atelier-official-price-v1'
                and q.get('currency')=='VND' and q.get('design_id')==str(d.id)
                and q.get('submission_revision')==d.submission_revision
                and q.get('submission_sha256')==digest(d.submission_snapshot)
                and q.get('reviewer_id')==d.reviewed_by and d.reviewed_role=='admin'
                and official_amount(q.get('amount_vnd'))==d.confirmed_price_vnd)
        except ValueError:
            official = False
        return dict(id=str(d.id),name=(d.validated_proposal or {}).get('design_name','Thiết kế riêng'),
            status=d.status,status_label=LABELS.get(d.status,d.status),
            official_price_vnd=q['amount_vnd'] if official else None,currency='VND' if official else None,
            rejection_reason=d.review_note if d.status=='rejected' else None)
    return dict(designs=[design_fields(d) for d in rows[:20]],orders=[dict(id=o.id,code=o.code,
        design_id=str(o.custom_design_id),status=o.status,payment_status=o.payment_status,
        total_vnd=str(o.total_vnd)) for o in purchases[:20]],has_more=len(rows)>20 or len(purchases)>20)


ORDER_LABELS = {'pending':'Chờ xác nhận','confirmed':'Đã xác nhận','packing':'Đang chuẩn bị giao',
    'shipping':'Đang giao','delivered':'Đã giao','cancelled':'Đã hủy'}
PAYMENT_LABELS = {'unpaid':'Chưa xác nhận thanh toán','paid':'Đã xác nhận thanh toán','refunded':'Đã ghi nhận hoàn tiền'}


def answer(db, actor, query, conversation_id, session_scope):
    token,row = STORE.resolve(conversation_id,('customer_atelier',actor.id,session_scope))
    if not row['lock'].acquire(blocking=False):
        return dict(handled=True,success=False,answer='Câu trước đang xử lý. Vui lòng chờ.',conversation_id=token)
    try:
        text = normalized(query)
        explicit = any(s in text for s in ('thiet ke','atelier','custom','don hang','don nay','don nay','thanh toan','da dat mua'))
        explicit = explicit or bool(re.search(r'\b(?:don|order)\s+(?:lm[0-9]{10}|[0-9]{1,10})\b',text))
        followup = bool(row.get('atelier_selected')) and any(s in text for s in ('gia','duyet','tu choi','trang thai','don nay','don do','da tra','ly do'))
        if not explicit and not followup:
            row.pop('atelier_selected',None)
            return dict(handled=False,conversation_id=token)
        if any(s in text for s in ('dat hang giup','huy don','thanh toan giup','approve','phe duyet giup')):
            return dict(handled=True,success=True,products=[],conversation_id=token,
                answer='Tôi chỉ tra cứu. Vui lòng xác nhận thao tác tại trang thiết kế hoặc đơn hàng.')
        ids = re.findall(r'\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b',query,re.I)
        order_match = re.search(r'(?:#|\b(?:don(?: hang)?|order)\s+(?:so\s+)?)([0-9]{1,10})\b',text)
        order_id = int(order_match[1]) if order_match else None
        order_code_match = re.search(r'\bLM[0-9]{10}\b',query,re.I)
        order_code = order_code_match[0].upper() if order_code_match else None
        design_id = UUID(ids[0]) if len(ids)==1 else None
        if len(ids)>1:
            return dict(handled=True,success=True,products=[],conversation_id=token,answer='Vui lòng chọn một mã thiết kế để tra cứu.')
        if not ids and order_id is None and order_code is None and followup:
            selected = row['atelier_selected']
            design_id = UUID(selected) if selected else None
        data = retrieve(db,actor.id,design_id=design_id,order_id=order_id,order_code=order_code)
        row.pop('atelier_selected',None)
        if len(data['designs'])==1:
            row['atelier_selected']=data['designs'][0]['id']
        lines=[]
        if len(data['designs'])>1:
            lines.append('Có nhiều thiết kế. Hãy gửi mã thiết kế hoặc mã đơn để chọn rõ:')
        for d in data['designs']:
            lines.append(f"{d['name']} ({d['id']}): {d['status_label']}. " +
                (f"Giá chính thức: {d['official_price_vnd']} VND." if d['official_price_vnd'] is not None
                 else 'Chưa có giá chính thức đã duyệt.'))
            if d['rejection_reason']:
                lines.append('Lý do từ chối: '+d['rejection_reason'])
        for o in data['orders']:
            lines.append(f"Đơn #{o['id']} ({o['code']}): {ORDER_LABELS[o['status']]}; "
                f"{PAYMENT_LABELS[o['payment_status']]}; tổng {o['total_vnd']} VND.")
        if not data['designs'] and not data['orders']:
            lines.append('Chưa có dữ liệu phù hợp trong tài khoản của bạn.')
        elif not data['orders']:
            lines.append('Chưa có đơn mua thiết kế phù hợp.')
        if data['has_more']:
            lines.append('Đang hiển thị tối đa 20 mục; xem đầy đủ tại trang tài khoản.')
        return dict(handled=True,success=True,products=[],conversation_id=token,
            intent='customer_atelier_read',answer='\n'.join(lines),data=data)
    finally:
        row['lock'].release()
