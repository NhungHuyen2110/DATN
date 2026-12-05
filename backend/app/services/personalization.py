"""Rebuild evidence from truth; periodic full reconciliation catches raw SQL changes too."""
import hashlib
import json
from sqlalchemy import select, text
from app.models import User, Role, Product, WishlistItem, Order, OrderItem
from app.models.personalization import DesignBrief, PreferenceProfile

DIMENSIONS = ('category', 'material', 'gemstone', 'collection')


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def lock(db):
    if db.bind.dialect.name == 'postgresql':
        db.execute(text('SELECT pg_advisory_xact_lock(31012026)'))


def build(db, user_id):
    evidence = []
    def add(product, source, ident, quantity=1):
        key = fingerprint([source, ident])
        evidence.append({'key': key, 'source': source, 'product_id': product.id, 'quantity': quantity,
                         'preferences': {d: getattr(product, d + '_id') for d in DIMENSIONS}})
    for item, product in db.execute(select(WishlistItem, Product).join(Product, Product.id == WishlistItem.product_id)
                                    .where(WishlistItem.user_id == user_id).order_by(WishlistItem.id)):
        add(product, 'wishlist', item.id)
    for item, product in db.execute(select(OrderItem, Product).join(Order, Order.id == OrderItem.order_id)
                                    .join(Product, Product.id == OrderItem.product_id)
                                    .where(Order.user_id == user_id, Order.status == 'delivered', Order.payment_status == 'paid')
                                    .order_by(OrderItem.id)):
        add(product, 'delivered_paid', item.id, item.quantity)
    brief = db.get(DesignBrief, user_id)
    if brief:
        for dimension in DIMENSIONS:
            for value in sorted(set(brief.preferences.get(dimension, []))):
                evidence.append({'key': fingerprint(['brief', dimension, value]), 'source': 'brief',
                                 'preferences': {dimension: value}})
    return {'active': True, 'cold_start': not evidence, 'evidence': evidence}


def refresh(db, user_id):
    lock(db)
    user = db.get(User, user_id) if user_id is not None else None
    active = user is not None and user.is_active and user.role.name == 'customer'
    payload = build(db, user_id) if active else {'active': False, 'cold_start': True, 'evidence': []}
    row = db.scalar(select(PreferenceProfile).where(PreferenceProfile.user_id == user_id)) if user_id is not None else None
    if row is None:
        if not active:
            return None
        row = PreferenceProfile(user_id=user_id, payload=payload, fingerprint=fingerprint(payload), generation=1)
        db.add(row)
    elif row.fingerprint != fingerprint(payload):
        row.payload, row.fingerprint = payload, fingerprint(payload)
        row.generation += 1
    db.flush()
    return row


def reconcile(db):
    lock(db)
    # Include inactive/deleted/role-changed owners, even when they no longer have history.
    ids = set(db.scalars(select(User.id).join(Role).where(Role.name == 'customer', User.is_active.is_(True))))
    ids.update(db.scalars(select(PreferenceProfile.user_id).where(PreferenceProfile.user_id.is_not(None))))
    for ident in sorted(ids):
        refresh(db, ident)
    for row in db.scalars(select(PreferenceProfile).where(PreferenceProfile.user_id.is_(None))):
        payload = {'active': False, 'cold_start': True, 'evidence': []}
        if row.fingerprint != fingerprint(payload):
            row.payload, row.fingerprint = payload, fingerprint(payload)
            row.generation += 1
    db.flush()
    return [{'graph_key': r.graph_key, 'payload': r.payload, 'fingerprint': r.fingerprint, 'generation': r.generation}
            for r in db.scalars(select(PreferenceProfile).order_by(PreferenceProfile.graph_key))
            if r.synced_fingerprint != r.fingerprint]
