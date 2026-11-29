"""Visibility contracts use synthetic users and memory-only SQLite."""
import io
from pathlib import Path
from unittest.mock import patch

import sqlalchemy as sa
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from alembic.config import Config
from alembic.script import ScriptDirectory
from alembic.migration import MigrationContext
from alembic.operations import Operations

from test_admin_products import AdminProductTests
from test_sepay_api import SepayTests


class VisibilityTests(AdminProductTests):
    def test_search_large_hidden_id_returns_matching_row_before_pagination(self):
        # Same ID size and two-row search transition as the failed live run.
        template = self.product_snapshot()
        with Session(self.engine) as db, db.begin():
            for ident in (2104123770, 2104123771):
                values = {**template, 'id': ident, 'sku': f'QA-ID-{ident}',
                          'barcode': f'QA-BAR-{ident}', 'name': 'QA search pair',
                          'is_visible': False}
                db.add(self.Product(**values))
        pair = self.product_call(ident=None, params={'q': 'QA search pair'})
        self.assertEqual(pair[0], 200)
        self.assertEqual(pair[1]['total'], 2)
        for ident in (2104123770, 2104123771):
            result = self.product_call(ident=None, params={'q': str(ident), 'page_size': 1})
            self.assertEqual(result[0], 200)
            self.assertEqual(result[1]['total'], 1)
            self.assertEqual([p['id'] for p in result[1]['items']], [ident])
            visible = self.product_call(ident=None, params={'q': str(ident), 'visibility': 'visible'})
            self.assertEqual(visible[1]['total'], 0)

    def visibility(self, visible=False, cookie='admin-token', body=None):
        return self.call(method='PATCH', path='/admin/products/1/visibility',
                         body={'is_visible': visible} if body is None else body,
                         cookie=None if cookie is None else 'lumiere_session='+cookie)

    def test_visibility_permissions_validation_atomicity(self):
        before=self.product_snapshot()
        for cookie, status in [(None,401),('test-token',403),('staff-token',403)]:
            self.assertEqual(self.visibility(cookie=cookie)[0],status)
        for body in [{},{'is_visible':None},{'is_visible':'false'},{'is_visible':0},{'is_visible':False,'stock':0}]:
            self.assertEqual(self.visibility(body=body)[0],422)
        with patch.object(Session,'commit',side_effect=SQLAlchemyError('synthetic')):
            self.assertEqual(self.visibility()[0],500)
        self.assertEqual(self.product_snapshot(),before)
        self.assertEqual(self.visibility()[0],200)
        after=self.product_snapshot()
        self.assertFalse(after['is_visible'])
        self.assertEqual({k:v for k,v in before.items() if k!='is_visible'},
                         {k:v for k,v in after.items() if k!='is_visible'})
        self.assertEqual(self.visibility(True)[0],200)
        self.assertEqual(self.product_snapshot(),before)

    def test_hidden_public_reads_staff_admin_statistics_filters(self):
        self.visibility()
        self.assertEqual(self.cart_call(path='/products/1',anonymous=True)[0],404)
        public=self.cart_call(path='/products',anonymous=True)[1]
        self.assertEqual([p['id'] for p in public['items']],[2])
        self.assertEqual(public['total'],1)
        self.assertEqual(self.product_call()[0],200)
        self.assertEqual(self.product_call('PATCH',body={'name':'Hidden edit'})[0],200)
        staff=self.admin_call(path='/staff/products',staff=True)
        self.assertEqual(staff[0],200)
        self.assertEqual(staff[1]['total'],2)
        stats=self.admin_call(path='/admin/product-statistics')[1]
        self.assertEqual((stats['total'],stats['hidden'],stats['low']),(2,1,2))
        for visibility,ids in [('all',[1,2]),('visible',[2]),('hidden',[1])]:
            result=self.product_call(ident=None,params={'visibility':visibility,'page_size':1})[1]
            self.assertEqual(result['total'],len(ids))
            self.assertEqual([p['id'] for p in result['items']],ids[:1])
        p=self.product_call()[1]
        for term in ['1',p['sku'],p['name']]:
            result=self.product_call(ident=None,params={'q':term,'visibility':'hidden',
                    'stock':'low','category_id':p['category']['id'],'sort':'price-desc'})
            self.assertEqual(result[0],200)
            self.assertEqual(result[1]['total'],1)
        self.assertEqual(self.product_call(ident=None,params={'visibility':'hidden','stock':'out'})[1]['total'],0)

    def test_hidden_cart_and_selective_checkout(self):
        self.add(2)
        self.add(product_id=2)
        before=self.cart_call()[1]['items']
        self.visibility()
        cart=self.cart_call()[1]
        self.assertEqual(len(cart['items']),2)
        self.assertFalse(cart['items'][0]['in_stock'])
        self.assertFalse(cart['items'][0]['product']['is_visible'])
        self.assertEqual(cart['subtotal_vnd'],cart['items'][1]['line_total_vnd'])
        self.assertEqual(self.add()[0],409)
        self.assertEqual(self.cart_call('PATCH',f"/cart/items/{before[0]['id']}",{'quantity':3})[0],409)
        self.assertEqual(self.checkout()[0],409)
        self.assertEqual(self.checkout({**self.shipping(),'cart_item_ids':[before[0]['id']]})[0],409)
        selected=self.checkout({**self.shipping(),'cart_item_ids':[before[1]['id']]})
        self.assertEqual(selected[0],201)
        self.assertEqual([i['product_id'] for i in selected[1]['items']],[2])
        self.assertEqual(self.stock(),5)
        self.assertEqual(len(self.cart_call()[1]['items']),1)
        self.assertEqual(self.cart_call('DELETE',f"/cart/items/{before[0]['id']}")[0],200)

    def test_existing_order_and_wishlist_survive_hide(self):
        self.add()
        order=self.checkout()[1]
        self.cart_call('POST','/wishlist/items',{'product_id':1})
        self.visibility()
        self.assertEqual(self.cart_call(path=f"/orders/{order['id']}")[1],order)
        wishlist=self.cart_call(path='/wishlist')[1]
        self.assertEqual(len(wishlist['items']),1)
        self.assertFalse(wishlist['items'][0]['product']['is_visible'])
        self.assertEqual(self.cart_call('DELETE','/wishlist/items/1')[0],200)
        self.assertEqual(self.status(order['id'],'cancelled')[0],200)
        self.assertEqual(self.stock(),5)

    def test_visibility_migration_preserves_rows_and_defaults(self):
        backend=Path(__file__).resolve().parents[1]
        revision=ScriptDirectory.from_config(Config(str(backend/'alembic.ini'))).get_revision('20261129_0013').module
        output=io.StringIO()
        with Operations.context(MigrationContext.configure(dialect_name='postgresql',opts={'as_sql':True,'output_buffer':output})):
            revision.upgrade()
        sql=output.getvalue().upper()
        self.assertIn('ADD COLUMN IS_VISIBLE BOOLEAN DEFAULT TRUE NOT NULL',sql)
        self.assertNotIn('DROP ',sql)
        engine=sa.create_engine('sqlite:///:memory:')
        try:
            with engine.begin() as connection:
                connection.exec_driver_sql('CREATE TABLE products (id INTEGER PRIMARY KEY, sku TEXT, stock INTEGER)')
                connection.exec_driver_sql("INSERT INTO products VALUES (42,'LEGACY',7)")
                with Operations.context(MigrationContext.configure(connection)):
                    revision.upgrade()
                self.assertEqual(tuple(connection.exec_driver_sql('SELECT * FROM products').one()),(42,'LEGACY',7,1))
                connection.exec_driver_sql("INSERT INTO products (id,sku,stock) VALUES (43,'NEW',3)")
                self.assertEqual(connection.exec_driver_sql('SELECT is_visible FROM products WHERE id=43').scalar(),1)
        finally:
            engine.dispose()


class VisibilityPaymentTests(SepayTests):
    def test_existing_vietqr_session_and_webhook_survive_visibility_change(self):
        order,payment=self.online()
        before=self.row(payment)
        status=self.admin_call('PATCH','/admin/products/1/visibility',{'is_visible':False})[0]
        self.assertEqual(status,200)
        self.assertEqual(self.row(payment),before)
        self.assertEqual(self.cart_call(path=self.path(order))[1]['transaction'],payment['transaction'])
        self.assertEqual(self.webhook(self.event(payment))[:2],(200,{'success':True}))
        self.assertEqual(self.cart_call(path=self.path(order))[1]['state'],'succeeded')
        self.assertEqual(self.stock(),4)
        self.assertEqual(self.status(order['id'],'confirmed')[0],200)
