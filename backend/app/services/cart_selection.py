"""Resolve exact cart rows under the caller's existing user lock/transaction."""
from fastapi import HTTPException
from sqlalchemy import select
from dataclasses import dataclass

from app.models import Cart, CartItem


@dataclass(frozen=True)
class DirectItem:
    product_id: int
    quantity: int


def checkout_items(db, user_id, request):
    """Direct purchases never create, merge, lock or remove cart rows."""
    if request.buy_now is not None:
        return [DirectItem(request.buy_now.product_id, request.buy_now.quantity)]
    if request.cart_item_ids is None:
        raise HTTPException(409, "Thiếu lựa chọn thanh toán")
    return selected_items(db, user_id, request.cart_item_ids)


def selected_items(db, user_id, item_ids=None):
    cart = db.scalar(select(Cart).where(Cart.user_id == user_id))
    query = select(CartItem).where(CartItem.cart_id == (cart.id if cart else -1))
    if item_ids is not None:
        query = query.where(CartItem.id.in_(item_ids))
    items = db.scalars(query.order_by(CartItem.product_id).with_for_update()).all()
    if item_ids is not None and (not item_ids or len(items) != len(item_ids)):
        raise HTTPException(status_code=409, detail="Lựa chọn không còn hợp lệ. Vui lòng kiểm tra lại giỏ hàng.")
    if not items:
        raise HTTPException(status_code=409, detail="Không thể đặt giỏ hàng rỗng")
    return items
