"""Seed pre-existing transactions in isolated test databases, never initiation APIs."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4


def seed_payment(db, order, provider):
    from app.models import PaymentTransaction
    from app.schemas.payment import PaymentResponse
    now = datetime.now(timezone.utc).replace(microsecond=0)
    payment = PaymentTransaction(order_id=order.id, provider='vnpay', reference=uuid4().hex,
        amount_vnd=order.total_vnd, status='pending', review_required=False,
        merchant_code=provider.merchant, return_url=provider.return_url, client_ip='127.0.0.1',
        created_at=now, expires_at=now+timedelta(minutes=15))
    db.add(payment); db.flush()
    return {'transaction':PaymentResponse.model_validate(payment).model_dump(mode='json'),
            'payment_url':provider.payment_url(payment)}


def seed_custom_order(db, design, quote, preview, body):
    from app.models import Order, OrderItem
    from app.services.order_codes import next_order_code
    from shared.atelier_dispatch import digest
    name=str(design.validated_proposal.get('design_name') or 'Historical custom fixture')[:255]
    # This immutable snapshot represents an old approved policy, not a current
    # installable policy. No availability/security function is patched out.
    frozen_policy={'payment_methods':['cod','vnpay','sepay'],'fulfillment_enabled':False}
    amount=design.confirmed_price_vnd
    order=Order(code=next_order_code(db), user_id=design.user_id, source='custom',
        custom_design_id=design.id,custom_request_sha256=digest(body),
        custom_snapshot=dict(schema_version='atelier-order-v1',official_quote=quote,
            submission=design.submission_snapshot,quote_sha256=digest(quote),name=name,
            policy=frozen_policy,inventory='not_applicable',capacity_reserved=False),
        recipient_name=body['recipient_name'],phone=body['phone'],address=body['address'],
        status='pending',payment_status='unpaid',payment_method='vnpay',stock_restored=False,
        subtotal_vnd=amount,shipping_vnd=Decimal(preview['shipping_vnd']),discount_vnd=0,
        points_discount_vnd=0,redeemed_points=0,earned_points=0,total_vnd=Decimal(preview['total_vnd']),
        items=[OrderItem(source='custom',custom_design_id=design.id,
            custom_reference='ATELIER:'+str(design.id),product_id=None,sku=None,
            product_name=name,quantity=1,unit_price_vnd=amount,line_total_vnd=amount)])
    db.add(order);db.flush();return order
