"""Opt-in PostgreSQL Marketing races; retained synthetic fixtures, zero orders.

MARKETING_CONCURRENCY_DATABASE must name a newly created dedicated database.
The application database is never a connection target. No real SMTP allowed.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import sys
from threading import Barrier, Event, Lock
import time
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import sqlalchemy as sa
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
EVIDENCE = []


class MarketingConcurrencyTests(unittest.TestCase):
    def setUp(self):
        name = os.environ.get('MARKETING_CONCURRENCY_DATABASE', '')
        if not re.fullmatch(r'lumiere_marketing_concurrency_[0-9a-f]+_test', name):
            raise RuntimeError('Explicit isolated database required')
        from app.core.database import Base
        from app.models import Role, User, Coupon, MarketingCampaign, CampaignRecipient
        from app.services import marketing
        self.M, self.R, self.U, self.marketing = MarketingCampaign, CampaignRecipient, User, marketing
        url = sa.engine.URL.create('postgresql+psycopg', host=os.environ['POSTGRES_HOST'],
            port=int(os.getenv('POSTGRES_PORT', '5432')), username=os.environ['POSTGRES_USER'],
            password=os.environ['POSTGRES_PASSWORD'], database=name)
        self.raw = sa.create_engine(url, pool_size=8, max_overflow=0, connect_args={
            'options': '-c statement_timeout=15000 -c lock_timeout=10000',
            'application_name': 'lumiere_marketing_concurrency_test'})
        self.addCleanup(self.raw.dispose)
        with self.raw.begin() as c:
            actual, version = c.execute(sa.text('SELECT current_database(), current_setting(\'server_version_num\')::int')).one()
            self.assertEqual(actual, name)
            self.assertEqual(version // 10000, 17)
            self.schema = 'marketing_race_' + uuid4().hex
            c.execute(sa.schema.CreateSchema(self.schema))
        self.engine = self.raw.execution_options(schema_translate_map={None: self.schema})
        Base.metadata.create_all(self.engine)
        with Session(self.engine) as db, db.begin():
            db.add_all([Role(id=1, name='customer'), Role(id=3, name='admin')]); db.flush()
            db.add_all([User(id=1, role_id=1, full_name='Synthetic Marketing Fixture',
                email='fixture@example.invalid', password_hash='unused-no-login', is_active=True,
                marketing_opt_in=True, marketing_token='synthetic-test-token-'+'x'*32),
                User(id=3, role_id=3, full_name='Synthetic Admin', email='admin@example.invalid',
                     password_hash='unused-no-login', is_active=True)])
            db.flush()
            db.add(Coupon(id=1, code='FIXTUREONLY', discount_type='fixed', discount_value=100,
                min_order_vnd=0, used_count=0, is_active=True, target_tier='all',
                starts_at=marketing.now()-timedelta(days=1), ends_at=marketing.now()+timedelta(days=1)))
            db.flush()
            for ident,status in ((1,'queued'),(2,'queued'),(3,'draft'),(4,'queued')):
                db.add(MarketingCampaign(id=ident,campaign_name='Synthetic fixture',target_tier='all',
                    coupon_id=1, subject='Mock only', content='Mock only', status=status, created_by=3))
            db.flush()
            for ident in (1,4):
                db.add(CampaignRecipient(campaign_id=ident,user_id=1,delivery_status='pending',attempt_count=0))
        cfg=patch.dict(os.environ, {'MARKETING_EMAIL_ENABLED':'false',
            'MARKETING_PUBLIC_BASE_URL':'https://fixture.example.invalid','SMTP_FROM':'fixture@example.invalid'})
        cfg.start(); self.addCleanup(cfg.stop)
        self.addCleanup(self.preserve_evidence)
        self.state = Path('/tmp') / ('lumiere-marketing-concurrency-' + uuid4().hex)

    def preserve_evidence(self):
        with Session(self.engine) as db:
            old=[(c.id,c.status) for c in db.scalars(sa.select(self.M).where(self.M.id<=3).order_by(self.M.id))]
            self.assertEqual(old,[(1,'queued'),(2,'queued'),(3,'draft')])
            old_r=db.scalar(sa.select(self.R).where(self.R.campaign_id==1))
            self.assertEqual((old_r.delivery_status,old_r.attempt_count),('pending',0))
            from app.models import Order
            self.assertEqual(db.scalar(sa.select(sa.func.count()).select_from(Order)),0)
            row=db.scalar(sa.select(self.R).where(self.R.campaign_id==4))
            EVIDENCE.append(dict(test=self._testMethodName,schema=self.schema,
                status=row.delivery_status,attempt_count=row.attempt_count,old_campaigns_unchanged=True,
                synthetic_orders=0))

    def process(self, transport, ready=None):
        # Keep an explicit connection so observed PID remains stable across commits.
        with self.engine.connect() as connection:
            pid=connection.scalar(sa.text('SELECT pg_backend_pid()')); connection.rollback()
            if ready: ready(pid)
            with Session(bind=connection) as db:
                result=self.marketing.process_one(db,4,dry_run=False,transport=transport)
            return pid,result

    def row(self):
        with Session(self.engine) as db:
            r=db.scalar(sa.select(self.R).where(self.R.campaign_id==4))
            return r.delivery_status,r.attempt_count

    def wait_for_lock(self,pid):
        deadline=time.monotonic()+7
        while time.monotonic()<deadline:
            with self.raw.connect() as c:
                state=c.execute(sa.text('SELECT wait_event_type FROM pg_stat_activity WHERE pid=:pid'),{'pid':pid}).scalar()
            if state=='Lock':return
            time.sleep(.025)
        self.fail('Expected PostgreSQL row-lock wait was not observed')

    def test_two_connections_claim_once(self):
        gate=Barrier(2); transport=Mock()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(self.process,transport,lambda pid:gate.wait(5)) for _ in range(2)]
            rows=[f.result(timeout=15) for f in futures]
        self.assertEqual(len({r[0] for r in rows}),2)
        self.assertEqual(transport.call_count,1)
        self.assertEqual(self.row(),('sent',1))

    def test_optout_commit_while_dispatch_waits_is_skipped(self):
        transport=Mock(); ready=Event(); holder={}
        def started(pid):holder['pid']=pid;ready.set()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with Session(self.engine) as consent:
                user=consent.scalar(sa.select(self.U).where(self.U.id==1).with_for_update())
                future=pool.submit(self.process,transport,started)
                try:
                    self.assertTrue(ready.wait(5));self.wait_for_lock(holder['pid'])
                    self.assertEqual(self.row(),('sending',1))
                    user.marketing_opt_in=False;consent.commit()
                finally:
                    consent.rollback()
            future.result(timeout=15)
        transport.assert_not_called();self.assertEqual(self.row(),('skipped',1))

    def test_unsubscribe_serializes_with_inflight_send(self):
        entered,release,ready=Event(),Event(),Event();holder={}
        def send(_):entered.set();self.assertTrue(release.wait(7))
        transport=Mock(side_effect=send)
        def optout():
            with self.engine.connect() as c:
                holder['pid']=c.scalar(sa.text('SELECT pg_backend_pid()'));c.rollback();ready.set()
                with Session(bind=c) as db:
                    return self.marketing.unsubscribe(db,'synthetic-test-token-'+'x'*32)
        with ThreadPoolExecutor(max_workers=2) as pool:
            sending=pool.submit(self.process,transport)
            try:
                self.assertTrue(entered.wait(5));unsub=pool.submit(optout)
                self.assertTrue(ready.wait(5));self.wait_for_lock(holder['pid'])
            finally:release.set()
            sending.result(timeout=15);unsub.result(timeout=15)
        self.assertEqual(transport.call_count,1)
        with Session(self.engine) as db:self.assertFalse(db.get(self.U,1).marketing_opt_in)
        self.assertEqual(self.row(),('sent',1))

    def test_crash_claim_is_durable_and_not_retried(self):
        class Crash(BaseException):pass
        with self.assertRaises(Crash):self.process(Mock(side_effect=Crash()))
        self.assertEqual(self.row(),('sending',1))
        with Session(self.engine) as db,db.begin():db.get(self.M,4).next_send_at=self.marketing.now()-timedelta(seconds=1)
        transport=Mock();self.process(transport);transport.assert_not_called()
        self.assertEqual(self.row(),('sending',1))

    def test_unknown_remains_unretried_under_concurrency(self):
        self.process(Mock(side_effect=TimeoutError('synthetic timeout')))
        with Session(self.engine) as db,db.begin():db.get(self.M,4).next_send_at=self.marketing.now()-timedelta(seconds=1)
        gate=Barrier(2);transport=Mock()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(self.process,transport,lambda pid:gate.wait(5)) for _ in range(2)]
            for f in futures:f.result(timeout=15)
        transport.assert_not_called();self.assertEqual(self.row(),('unknown',1))

    def test_two_runner_instances_database_prevents_duplicate(self):
        import marketing_worker
        gate=Barrier(2);original=self.marketing.process_one;transport=Mock()
        def synchronized(*args,**kwargs):gate.wait(5);return original(*args,**kwargs)
        def work(index):return marketing_worker.run_batch(self.engine,[4],self.state/str(index),
            apply=True,transport=transport,limit=1)
        with patch.object(self.marketing,'process_one',side_effect=synchronized), ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(work,[1,2]))
        self.assertEqual(sum(r['processed'] for r in results),1)
        self.assertEqual(transport.call_count,1);self.assertEqual(self.row(),('sent',1))

    def test_runner_shared_state_lock_rejects_second_instance(self):
        import marketing_worker
        entered,release=Event(),Event()
        def send(_):entered.set();self.assertTrue(release.wait(7))
        transport=Mock(side_effect=send)
        def work():return marketing_worker.run_batch(self.engine,[4],self.state,
            apply=True,transport=transport,limit=1)
        with ThreadPoolExecutor(max_workers=1) as pool:
            first=pool.submit(work)
            try:
                self.assertTrue(entered.wait(5))
                with self.assertRaises(OSError):work()
            finally:release.set()
            first.result(timeout=15)
        self.assertEqual(transport.call_count,1);self.assertEqual(self.row(),('sent',1))


def main():
    target=os.environ['MARKETING_CONCURRENCY_DATABASE']
    original=sa.engine.Engine.connect
    def isolated_only(engine,*args,**kwargs):
        if engine.url.database!=target:raise AssertionError('Non-isolated database access forbidden')
        return original(engine,*args,**kwargs)
    log=io.StringIO()
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(sa.engine.Engine,'connect',isolated_only))
        stack.enter_context(patch('smtplib.SMTP',side_effect=AssertionError('Real SMTP forbidden')))
        stack.enter_context(patch('smtplib.SMTP_SSL',side_effect=AssertionError('Real SMTP forbidden')))
        with contextlib.redirect_stdout(io.StringIO()):
            result=unittest.TextTestRunner(stream=log,verbosity=2).run(
                unittest.defaultTestLoader.loadTestsFromTestCase(MarketingConcurrencyTests))
    # Only synthetic fixture identifiers/statuses are printed. No credentials/URLs.
    print(json.dumps(dict(success=result.wasSuccessful(),tests=result.testsRun,
        failures=len(result.failures),errors=len(result.errors),database=target,
        isolation='separate database on existing PostgreSQL 17 server',
        smtp='mock only',evidence=EVIDENCE,test_log=log.getvalue())))
    return 0 if result.wasSuccessful() else 1


if __name__=='__main__':raise SystemExit(main())
