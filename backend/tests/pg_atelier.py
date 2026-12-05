"""PostgreSQL acceptance in verified restore only; all fixture changes roll back."""
import os
import uuid
from sqlalchemy import select, delete
from app.core.database import SessionLocal
from app.models import User, Role, Product, Order, WishlistItem
from app.models.personalization import DesignBrief, PreferenceProfile
from app.services.personalization import refresh, reconcile, build


def main():
    assert os.environ['POSTGRES_DB'] == 'atelier_restore_20261201', 'Restore database only'
    checks = 0
    with SessionLocal() as db:
        try:
            customer_role = db.scalar(select(Role).where(Role.name == 'customer'))
            user = User(role_id=customer_role.id, full_name='Isolated scratch fixture',
                        email=str(uuid.uuid4()) + '@example.invalid', password_hash='not-a-login', is_active=True)
            db.add(user)
            db.flush()
            ident = user.id
            row = refresh(db, ident)
            assert row.payload['cold_start']
            checks += 1
            original_generation = row.generation
            assert refresh(db, ident).generation == original_generation
            checks += 1
            product = db.scalar(select(Product).order_by(Product.id))
            wish = WishlistItem(user_id=ident, product_id=product.id)
            db.add(wish)
            db.flush()
            row = refresh(db, ident)
            assert len(row.payload['evidence']) == 1 and row.payload['evidence'][0]['source'] == 'wishlist'
            checks += 1
            old_hash = row.fingerprint
            db.delete(wish)
            db.flush()
            row = refresh(db, ident)
            assert row.payload['cold_start'] and row.fingerprint != old_hash
            checks += 1
            db.add(DesignBrief(user_id=ident, preferences={'material': [product.material_id]}))
            db.flush()
            row = refresh(db, ident)
            assert row.payload['evidence'][0]['source'] == 'brief'
            checks += 1
            graph_key = row.graph_key
            # Use SQL delete and expire to verify actual PostgreSQL FK behavior.
            db.execute(delete(User).where(User.id == ident))
            db.flush()
            db.expire_all()
            assert db.get(DesignBrief, ident) is None
            checks += 1
            row = db.get(PreferenceProfile, graph_key)
            assert row.user_id is None
            checks += 1
            pending = reconcile(db)
            row = db.get(PreferenceProfile, graph_key)
            assert not row.payload['active'] and not row.payload['evidence']
            assert any(r['graph_key'] == graph_key for r in pending)
            checks += 1
            order = db.scalar(select(Order).where(Order.status == 'delivered', Order.payment_status == 'paid'))
            assert order is not None
            before = build(db, order.user_id)
            purchases_before = [e for e in before['evidence'] if e['source'] == 'delivered_paid']
            order.payment_status = 'refunded'
            db.flush()
            purchases_after = [e for e in build(db, order.user_id)['evidence'] if e['source'] == 'delivered_paid']
            assert len(purchases_after) < len(purchases_before)
            checks += 1
        finally:
            db.rollback()
    print({'postgres_checks_passed': checks, 'scratch_only': True, 'fixtures_rolled_back': True})


if __name__ == '__main__':
    main()
