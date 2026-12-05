"""Order lock -> loyalty account lock -> ledger, without explicit User locks.

Never commit here: points belong to the caller's order/payment transaction.
No existing path acquires an order/product/coupon/User lock after this lock.
First account insertion takes an implicit FK KEY SHARE on User; customer order
paths use NO KEY UPDATE so this cannot invert their customer -> order locks.
"""
from decimal import Decimal, localcontext
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from app.models import LoyaltyAccount, LoyaltyTransaction, Order, Role, User
from fastapi import HTTPException
from app.core.loyalty_policy import amounts, tier, VIP_POINTS, PRO_POINTS


def points_for(order):
    with localcontext() as ctx:
        ctx.prec = 80
        return amounts(order.subtotal_vnd, order.discount_vnd, Decimal(0), int(getattr(order, 'redeemed_points', 0) or 0))['earned_points']


def balance(db, user_id):
    return int(db.scalar(select(LoyaltyAccount.total_points).where(LoyaltyAccount.user_id == user_id)) or 0)


def summary(db, user_id):
    points = balance(db, user_id)
    available = int(db.scalar(select(LoyaltyAccount.available_points).where(LoyaltyAccount.user_id == user_id)) or 0)
    next_at = VIP_POINTS if points < VIP_POINTS else PRO_POINTS if points < PRO_POINTS else None
    return dict(total_points=points, qualifying_points=points, available_points=available, tier=tier(points), next_tier_points=next_at,
                points_to_next_tier=None if next_at is None else next_at - points)


def account_lock(db, user_id):
    insert = pg_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    db.execute(insert(LoyaltyAccount).values(user_id=user_id, total_points=0)
               .on_conflict_do_nothing(index_elements=["user_id"]))
    return db.scalar(select(LoyaltyAccount).where(LoyaltyAccount.user_id == user_id)
                     .with_for_update().execution_options(populate_existing=True))


def checked_balances(db, account):
    available, qualifying = db.execute(select(func.coalesce(func.sum(LoyaltyTransaction.points_delta), 0),
        func.coalesce(func.sum(LoyaltyTransaction.qualifying_delta), 0)).where(
        LoyaltyTransaction.user_id == account.user_id)).one()
    if int(account.total_points) != int(qualifying) or int(account.available_points) != int(available):
        raise HTTPException(409, 'Loyalty balance requires reconciliation')
    return int(available), int(qualifying)


def append_event(db, account, order, event, available_delta, qualifying_delta=0):
    available, qualifying = checked_balances(db, account)
    if available + available_delta < 0:
        # A future refund must resolve spent rewards explicitly, never forgive debt.
        raise HTTPException(409, detail={'code': 'loyalty_reversal_shortfall',
            'shortfall_points': -(available + available_delta), 'policy': 'block_until_reconciled'})
    if qualifying + qualifying_delta < 0:
        raise HTTPException(409, 'Loyalty qualifying balance requires reconciliation')
    account.available_points = Decimal(available + available_delta)
    account.total_points = Decimal(qualifying + qualifying_delta)
    db.add(LoyaltyTransaction(user_id=order.user_id, order_id=order.id, event_type=event,
        points_delta=available_delta, qualifying_delta=qualifying_delta))
    db.flush()


def redeem_order(db, order, account):
    if not order.redeemed_points:
        return
    existing = db.scalar(select(LoyaltyTransaction).where(LoyaltyTransaction.order_id == order.id,
        LoyaltyTransaction.event_type == 'redeem'))
    if existing is not None:
        if int(existing.points_delta) != -int(order.redeemed_points):
            raise HTTPException(409, 'Loyalty redemption requires reconciliation')
        return
    append_event(db, account, order, 'redeem', -int(order.redeemed_points))


def release_order(db, order):
    if order.status != 'cancelled' or not order.stock_restored:
        return
    if not order.redeemed_points:
        return
    account = account_lock(db, order.user_id)
    events = {e.event_type: int(e.points_delta) for e in db.scalars(select(LoyaltyTransaction).where(LoyaltyTransaction.order_id == order.id))}
    if events.get('redeem') != -int(order.redeemed_points):
        raise HTTPException(409, 'Loyalty redemption requires reconciliation')
    if 'release' in events and events['release'] != int(order.redeemed_points):
        raise HTTPException(409, 'Loyalty release requires reconciliation')
    if 'release' not in events:
        append_event(db, account, order, 'release', int(order.redeemed_points))


def reconcile_order(db, order, *, notify=True):
    """Caller MUST own the order row lock; a full refund reverses once.

    Current application has no refund execution API. This prepares its safe hook
    without adding a refund operation or exposing manual point mutations.
    """
    if getattr(order, 'source', 'catalog') == 'custom':
        return  # No approved custom loyalty policy; no account/rank mutations.
    # Reversal still applies if the customer was later assigned a staff role.
    if order.payment_status != "refunded" and not db.scalar(select(User.id).join(Role).where(User.id == order.user_id, Role.name == "customer")):
        return
    if order.payment_status != "refunded" and not (order.status == "delivered" and order.payment_status == "paid"):
        return
    db.flush()
    account = account_lock(db, order.user_id)
    events = {e.event_type: int(e.points_delta) for e in db.scalars(select(LoyaltyTransaction).where(LoyaltyTransaction.order_id == order.id))}
    event, delta = None, 0
    if order.payment_status == "refunded":
        if "earn" in events and "reversal" not in events:
            event, delta = "reversal", -events["earn"]
    elif 'earn' not in events and 'reversal' not in events:
        event, delta = "earn", points_for(order)
    if event:
        previous = int(account.total_points)
        append_event(db, account, order, event, delta, delta)
        if event == 'earn':
            from app.services.marketing import record_tier_milestones
            record_tier_milestones(db, order.user_id, previous, int(account.total_points), notify=notify)


def history(db, user_id, page=1, page_size=20):
    query = select(LoyaltyTransaction).where(LoyaltyTransaction.user_id == user_id)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(query.order_by(LoyaltyTransaction.id.desc()).offset((page-1)*page_size).limit(page_size))
    return dict(total=total, page=page, page_size=page_size, items=[dict(id=r.id, order_id=r.order_id,
        points_delta=int(r.points_delta), available_delta=int(r.points_delta), qualifying_delta=int(r.qualifying_delta),
        event_type=r.event_type, created_at=r.created_at) for r in rows])


def order_points(db, order):
    events = {r.event_type: int(r.points_delta) for r in db.scalars(select(LoyaltyTransaction).where(LoyaltyTransaction.order_id == order.id))}
    return dict(expected_points=points_for(order), earned_points=events.get("earn", 0),
                redeemed_points=-events.get('redeem', 0), released_points=events.get('release', 0),
                reversed_points=-events.get("reversal", 0),
                status="reversed" if "reversal" in events else "earned" if "earn" in events else "ineligible" if order.status == "cancelled" or order.payment_status == "refunded" else "pending")


def backfill(db, *, apply=False):
    """Keyset scan; apply uses a separate transaction for each locked order."""
    customers, eligible, points = set(), 0, 0
    last_id = 0
    while True:
        try:
            query = select(Order).join(User).join(Role).where(Role.name == "customer",
                Order.status == "delivered", Order.payment_status == "paid", Order.id > last_id).order_by(Order.id).limit(1)
            if apply:
                query = query.with_for_update(of=Order)
            order = db.scalar(query)
            if order is None:
                db.rollback()
                break
            last_id = order.id
            exists = db.scalar(select(LoyaltyTransaction.id).where(LoyaltyTransaction.order_id == order.id,
                LoyaltyTransaction.event_type.in_(['earn', 'reversal'])))
            if order.status == "delivered" and order.payment_status == "paid" and not exists:
                customers.add(order.user_id)
                eligible += 1
                points += points_for(order)
                if apply:
                    reconcile_order(db, order, notify=False)
            db.commit() if apply else db.rollback()
        except Exception:
            db.rollback()
            raise
    return dict(customers=len(customers), eligible_orders=eligible, expected_points=points, dry_run=not apply)
