"""Resolve exact cart rows under the caller's existing user lock/transaction."""
from fastapi import HTTPException
from sqlalchemy import select

from app.models import Cart, CartItem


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
