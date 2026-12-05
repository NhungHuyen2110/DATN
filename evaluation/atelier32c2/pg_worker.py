"""Executed from stdin in an existing Backend interpreter; no files deployed.

Bindings leave this process only through the private parent pipe, never artifacts.
"""
import hashlib
import json
from sqlalchemy import select, text
from app.core.database import SessionLocal
from app.models import User, Role
from app.models.personalization import PreferenceProfile
from app.services.atelier_recommendation import catalog
from app.services.personalization import build, fingerprint
from shared.verified_attributes import reviews_enabled


def export():
    with SessionLocal() as db:
        db.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY'))
        assert db.scalar(text('SHOW transaction_read_only')) == 'on'
        products = catalog(db)
        rows = []
        for p in products.values():
            m = p['model']
            rows.append({'id':p['id'], 'name':m.name, 'description':m.description, 'text':p['text'],
                         'attributes':p['attributes'], 'reviews':p['reviews'], 'price_vnd':str(m.sale_price),
                         'stock':m.stock, 'is_visible':m.is_visible,
                         'labels':{d:getattr(m,d).name for d in p['attributes']}})
        profiles, bindings = [], []
        for user in db.scalars(select(User).join(Role).where(Role.name=='customer', User.is_active.is_(True)).order_by(User.id)):
            profile = build(db, user.id)  # SELECT only. Never refresh/context/sync.
            if not profile['evidence']:
                continue
            stored = db.scalar(select(PreferenceProfile).where(PreferenceProfile.user_id==user.id))
            if stored is None:
                continue
            local_id = 'EP-' + hashlib.sha256(('atelier32c1:'+stored.graph_key).encode()).hexdigest()[:16]
            evidence, keys = [], {}
            for e in profile['evidence']:
                row = {k:v for k,v in e.items() if k in ('source','product_id','quantity','preferences')}
                row['key'] = hashlib.sha256((local_id+':'+e['key']).encode()).hexdigest()
                keys[row['key']] = e['key']
                evidence.append(row)
            profiles.append({'profile_id':local_id, 'origin':'existing_customer_evidence',
                             'evidence':sorted(evidence,key=lambda e:e['key'])})
            bindings.append({'profile_id':local_id, 'graph_key':stored.graph_key,
                             'keys':keys, 'fingerprint':fingerprint(profile),
                             'projection_fresh':stored.fingerprint==fingerprint(profile)==stored.synced_fingerprint})
        result = {'snapshot':{'catalog':rows, 'profiles':sorted(profiles,key=lambda p:p['profile_id']),
                              'reviews_enabled':reviews_enabled(),
                              'alembic_revision':db.scalar(text('SELECT version_num FROM alembic_version'))},
                  'bindings':bindings, 'read_only':True}
        db.rollback()
        return result


if __name__ == '__main__':
    print(json.dumps(export()))
