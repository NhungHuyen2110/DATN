"""Atomic checkout and order transitions; no payment gateway operations."""

from contextlib import contextmanager
from decimal import Decimal, localcontext

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import load_only, selectinload

from app.models import Order, OrderItem, Product, User
from app.schemas.order import OrderResponse


TRANSITIONS = {
    "pending": {"confirmed", "cancelled"},
    "confirmed": {"packing", "cancelled"},
    "packing": {"shipping"},
    "shipping": {"delivered"},
    "delivered": set(), "cancelled": set(),
}


@contextmanager
def transaction(db):
    try:
        yield
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Dữ liệu đơn hàng đã thay đổi; vui lòng kiểm tra lại") from None
    except SQLAlchemyError:
        db.rollback()
        raise HTTPException(status_code=500, detail="Không thể xử lý đơn hàng") from None
    except Exception:
        db.rollback()
        raise


def lock_user(db, user_id, required_role=None):
    # PostgreSQL NO KEY UPDATE still serializes account/role changes, while
    # allowing FK KEY SHARE checks when loyalty creates its first account.
    # FOR UPDATE here would cycle: customer -> order / order -> account -> customer.
    user = db.scalar(select(User).where(User.id == user_id).with_for_update(key_share=required_role == "customer").execution_options(populate_existing=True))
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Tài khoản không khả dụng")
    allowed_roles = {required_role} if isinstance(required_role, str) else required_role
    if allowed_roles and user.role.name not in allowed_roles:
        raise HTTPException(status_code=403, detail="Bạn không có quyền thực hiện thao tác này")
    return user


def lock_products(db, ids):
    # One canonical order across checkout and cancellation prevents product-lock cycles.
    products = db.scalars(select(Product).where(Product.id.in_(ids)).order_by(Product.id).options(
        load_only(Product.id, Product.sku, Product.name, Product.sale_price, Product.stock, Product.is_visible)
    ).with_for_update().execution_options(populate_existing=True)).all()
    if len(products) != len(set(ids)):
        raise HTTPException(status_code=409, detail="Sản phẩm trong giỏ hoặc đơn không còn tồn tại")
    return {product.id: product for product in products}


def serialize_order(db, order):
    db.flush()
    return OrderResponse.model_validate(order).model_dump()


def checkout(db, user_id, request):
    from app.services.payment_providers import require_new_payment_method
    require_new_payment_method(request.payment_method)
    with transaction(db):
        lock_user(db, user_id, "customer")  # Same first lock as cart mutations.
        from app.services.cart_selection import checkout_items
        items = checkout_items(db, user_id, request)
        products = lock_products(db, [item.product_id for item in items])
        snapshots = []
        with localcontext() as context:
            context.prec = 50
            subtotal = Decimal("0.00")
            for item in items:
                product = products[item.product_id]
                if not product.is_visible:
                    raise HTTPException(409, 'Sản phẩm không còn khả dụng.')
                if item.quantity <= 0 or item.quantity > product.stock:
                    raise HTTPException(status_code=409, detail="Số lượng sản phẩm vượt tồn kho")
                amount = product.sale_price * item.quantity
                subtotal += amount
                snapshots.append(OrderItem(
                    product_id=product.id, sku=product.sku, product_name=product.name,
                    quantity=item.quantity, unit_price_vnd=product.sale_price, line_total_vnd=amount,
                ))
            if subtotal >= Decimal(10) ** 36:
                raise HTTPException(status_code=409, detail="Tổng tiền vượt giới hạn đơn hàng")
        coupon = None
        discount, total = Decimal("0.00"), subtotal
        if request.coupon_code is not None:
            from app.services.coupons import redeem
            coupon, (discount, total) = redeem(db, request.coupon_code, user_id, subtotal)
        from app.services.shipping import calculate_shipping
        shipping_cost = calculate_shipping(subtotal)
        from app.services.loyalty import account_lock, redeem_order
        tier_coupon = coupon is not None and coupon.target_tier != 'all'
        account = account_lock(db, user_id) if request.redeemed_points or tier_coupon else None
        if tier_coupon:
            # Freeze rank through commit, after the canonical coupon -> account locks.
            from app.services.coupons import failure_reason
            reason = failure_reason(db, coupon, user_id, subtotal, coupon._evaluated_at)
            if reason:
                raise HTTPException(409, 'Coupon invalid: ' + reason)
        pricing = reward_price(db, user_id, subtotal, discount, shipping_cost, request.redeemed_points, account)
        total = pricing['total_vnd']
        from app.services.order_codes import next_order_code
        order = Order(
            code=next_order_code(db), user_id=user_id,
            recipient_name=request.recipient_name, phone=request.phone, address=request.address,
            status="pending", payment_status="unpaid", payment_method=request.payment_method, stock_restored=False,
            subtotal_vnd=subtotal, shipping_vnd=shipping_cost, discount_vnd=discount,
            total_vnd=total, items=snapshots,
            redeemed_points=request.redeemed_points, points_discount_vnd=pricing['points_discount_vnd'],
            earned_points=pricing['earned_points'],
            coupon_id=None if coupon is None else coupon.id,
            coupon_code=None if coupon is None else coupon.code,
        )
        if request.payment_method == "vnpay":
            from app.services.payment_providers import get_provider
            get_provider().amount_units(total)
        if request.payment_method == "sepay":
            from app.services.sepay import create_session
            db.add(order)
            db.flush()
            create_session(db, order)
        db.add(order)
        if coupon is not None:
            from app.services.coupons import record_usage
            db.flush()
            record_usage(db, coupon, order, user_id)
        if request.redeemed_points:
            db.flush()
            redeem_order(db, order, account)
        for item in items:
            products[item.product_id].stock -= item.quantity
            if request.buy_now is None:
                db.delete(item)
        result = serialize_order(db, order)
    return result


def change_status(db, admin_id, order_id, new_status, *, allow_staff=False):
    with transaction(db):
        lock_user(db, admin_id, {"staff", "admin"} if allow_staff else "admin")
        order = db.scalar(select(Order).where(Order.id == order_id).with_for_update().execution_options(populate_existing=True))
        if order is None:
            raise HTTPException(status_code=404, detail="Không tìm thấy đơn hàng")
        if new_status != order.status:
            if new_status not in TRANSITIONS[order.status]:
                raise HTTPException(status_code=409, detail="Chuyển trạng thái đơn hàng không hợp lệ")
            custom = order.source == 'custom'
            if custom:
                from app.services.atelier_orders import transition
                transition(order,new_status)
            if (order.payment_method == "sepay" and order.payment_status != "paid"
                    and new_status in {"confirmed", "packing", "shipping", "delivered"}):
                raise HTTPException(status_code=409, detail="Đơn VietQR chưa được xác nhận thanh toán")
            if new_status == "cancelled":
                if order.payment_status != "unpaid" or order.stock_restored:
                    raise HTTPException(status_code=409, detail="Không thể tự động hủy hoặc hoàn kho đơn này")
                from app.services.payments import cancellation_allowed
                cancellation_allowed(db, order)
                if not custom:
                    items = db.scalars(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.product_id)).all()
                    products = lock_products(db, [item.product_id for item in items])
                    for item in items:
                        product = products[item.product_id]
                        if product.stock + item.quantity > 2147483647:
                            raise HTTPException(status_code=409, detail="Hoàn kho vượt giới hạn số lượng")
                        product.stock += item.quantity
                    from app.services.coupons import return_usage
                    return_usage(db, order)
                    order.stock_restored = True
            if new_status in {"packing", "shipping", "delivered"} and order.payment_method == "vnpay" and order.payment_status != "paid":
                raise HTTPException(status_code=409, detail="Đơn VNPay chưa được xác nhận thanh toán")
            order.status = new_status
        from app.services.loyalty import reconcile_order
        from app.services.loyalty import release_order
        release_order(db, order)
        reconcile_order(db, order)
        result = serialize_order(db, order)
    return result


def order_query():
    return select(Order).options(selectinload(Order.items))


def reward_price(db, user_id, subtotal, discount, shipping, requested, account=None):
    from app.core.loyalty_policy import amounts, MIN_REDEEM_POINTS
    from app.services.loyalty import summary
    available = int(account.available_points) if account is not None else summary(db, user_id)['available_points']
    result = amounts(subtotal, discount, shipping, requested)
    if requested and requested < MIN_REDEEM_POINTS:
        raise HTTPException(409, 'Below minimum loyalty redemption')
    if requested > available:
        raise HTTPException(409, 'Insufficient available loyalty points')
    if requested > result['max_redeemable_points']:
        raise HTTPException(409, 'Loyalty redemption exceeds 20% of merchandise after coupon')
    return result | {'available_points': available,
        'max_usable_points': min(available, result['max_redeemable_points'])}


def quote(db, user_id, request):
    """Server-priced cart preview. Does not reserve stock, points or daily benefit."""
    with transaction(db):
        lock_user(db, user_id, 'customer')
        from app.services.cart_selection import checkout_items
        items = checkout_items(db, user_id, request)
        products = lock_products(db, [item.product_id for item in items])
        with localcontext() as ctx:
            ctx.prec = 80
            subtotal = Decimal(0)
            for item in items:
                product = products[item.product_id]
                if not product.is_visible or not 0 < item.quantity <= product.stock:
                    raise HTTPException(409, 'Product unavailable or insufficient stock')
                subtotal += product.sale_price * item.quantity
            if subtotal >= Decimal(10) ** 36:
                raise HTTPException(409, 'Order amount exceeds limit')
        discount = Decimal(0)
        if request.coupon_code is not None:
            from app.services.coupons import evaluate
            _, prices, reason = evaluate(db, request.coupon_code, user_id, subtotal)
            if reason:
                raise HTTPException(409, 'Coupon invalid: ' + reason)
            discount = prices[0]
        from app.services.shipping import calculate_shipping
        result = reward_price(db, user_id, subtotal, discount, calculate_shipping(subtotal), request.redeemed_points)
    return result
