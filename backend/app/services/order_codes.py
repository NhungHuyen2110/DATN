"""Daily display codes; never alters order identities or historical codes."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.models import Order, OrderCodeCounter


VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")


def next_order_code(db):
    day = datetime.now(timezone.utc).astimezone(VIETNAM).date()
    prefix = "LM" + day.strftime("%y%m%d")
    # Respect any already-imported short codes, without touching those rows.
    existing = db.scalars(select(Order.code).where(
        Order.code.like(prefix + "%"), func.length(Order.code) == 12)).all()
    start = 1 + max((int(code[8:]) for code in existing
                     if code[8:].isascii() and code[8:].isdigit()), default=0)
    if start > 9999:
        raise HTTPException(409, "Đã hết mã đơn hàng trong ngày; vui lòng thử lại vào ngày tiếp theo")
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    # Upsert takes a database row lock, including the first order of the day.
    # The counter rolls back with checkout on any payment/stock/coupon failure.
    number = db.scalar(insert(OrderCodeCounter).values(day=day, last_value=start)
        .on_conflict_do_update(index_elements=["day"], set_={"last_value": case(
            (OrderCodeCounter.last_value < start, start), else_=OrderCodeCounter.last_value + 1)},
            where=OrderCodeCounter.last_value < 9999)
        .returning(OrderCodeCounter.last_value))
    if number is None:
        raise HTTPException(409, "Đã hết mã đơn hàng trong ngày; vui lòng thử lại vào ngày tiếp theo")
    return f"{prefix}{number:04d}"
