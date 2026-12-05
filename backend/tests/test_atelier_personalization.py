"""Real session authorization and source reconciliation with isolated fixtures."""
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_customer_content import CustomerContentTests


class AtelierTests(CustomerContentTests):
    def test_cold_start_and_identity_injection(self):
        status, body = self.api(path='/atelier/profile', customer_id=2)
        self.assertEqual(status, 200)
        self.assertTrue(body['cold_start'])
        self.assertNotIn('graph_key', body)
        status, _ = self.api('PUT', '/atelier/brief', {'customer_id': 2, 'material': [1]})
        self.assertEqual(status, 422)
        for token, expected in [(None, 401), ('staff', 403), ('admin', 403), ('bad', 401)]:
            self.assertEqual(self.api(path='/atelier/profile', token=token)[0], expected)

    def test_brief_isolation_validation_and_delete(self):
        self.assertEqual(self.api('PUT', '/atelier/brief', {'material': [999]})[0], 422)
        self.assertEqual(self.api('PUT', '/atelier/brief', {'material': [1, 1]})[1]['preferences']['material'], [1])
        self.assertEqual(self.api(path='/atelier/brief', token='other')[1]['preferences'], {})
        first = self.api(path='/atelier/profile')[1]
        self.assertEqual(first['evidence'][0]['source'], 'brief')
        self.api('PUT', '/atelier/brief', {'material': [1]})
        self.assertEqual(self.api(path='/atelier/profile')[1]['generation'], first['generation'])
        self.api('DELETE', '/atelier/brief')
        self.assertTrue(self.api(path='/atelier/profile')[1]['cold_start'])

    def test_sources_refund_removal_idempotency_and_ack_race(self):
        from app.services.personalization import reconcile
        from app.models.personalization import PreferenceProfile
        self.add_favorite()
        paid = self.buy()
        self.buy(payment_status='unpaid')
        self.buy(user_id=2)
        self.buy(status='shipping')
        first = self.api(path='/atelier/profile')[1]
        self.assertEqual(sorted(e['source'] for e in first['evidence']), ['delivered_paid', 'wishlist'])
        self.assertEqual(self.api(path='/atelier/profile')[1]['generation'], first['generation'])
        with Session(self.engine) as db, db.begin():
            pending = reconcile(db)
            self.assertTrue(pending)
            row = db.scalar(select(PreferenceProfile).where(PreferenceProfile.user_id == 1))
            row.synced_fingerprint = row.fingerprint
        self.api('DELETE', '/wishlist/items/1')
        with Session(self.engine) as db, db.begin():
            db.get(self.models.Order, paid).payment_status = 'refunded'
        body = self.api(path='/atelier/profile')[1]
        self.assertTrue(body['cold_start'])
        self.assertEqual(body['graph_sync'], 'pending')
        with Session(self.engine) as db, db.begin():
            reconcile(db)
            db.get(self.User, 1).is_active = False
        with Session(self.engine) as db, db.begin():
            reconcile(db)
            row = db.scalar(select(PreferenceProfile).where(PreferenceProfile.user_id == 1))
            self.assertFalse(row.payload['active'])
