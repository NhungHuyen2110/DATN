"""Explicit PostgreSQL email races; dedicated *_test DB, retained fixture schemas.

Run with LOYALTY_TEST_DATABASE_URL. No real SMTP calls are made.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import os
from threading import Barrier
import unittest
from unittest.mock import Mock, patch

import sqlalchemy as sa
from sqlalchemy.orm import Session
from pg_loyalty_races import LoyaltyRaces


class EmailRaces(LoyaltyRaces):
    def setUp(self):
        super().setUp()
        from app.models import LoyaltyAccount,MarketingCampaign,CampaignRecipient,User
        from app.services.coupons import provision_member_benefits
        with Session(self.engine) as db,db.begin():
            user=db.get(User,1); user.marketing_opt_in=True; user.marketing_token='s'*43
            db.add(LoyaltyAccount(user_id=1,total_points=500,available_points=500))
            provision_member_benefits(db,apply=True,activate=True)
            db.add(MarketingCampaign(id=1,campaign_name='Fixture',automatic_tier='vip',
                target_tier='vip',subject='Fixture',content='Fixture',status='queued',created_by=1))
            db.flush()
            db.add(CampaignRecipient(campaign_id=1,user_id=1,delivery_status='pending',attempt_count=0))
        self.config=patch.dict(os.environ,{'MARKETING_PUBLIC_BASE_URL':'https://example.com',
            'SMTP_FROM':'fixture@example.com'})
        self.config.start(); self.addCleanup(self.config.stop)

    def process(self, transport):
        from app.services.marketing import process_one
        with Session(self.engine) as db:
            return process_one(db,1,dry_run=False,transport=transport)

    def test_two_workers_claim_once(self):
        from app.models import CampaignRecipient
        gate=Barrier(2); transport=Mock()
        def work(_):
            gate.wait(timeout=5)
            return self.process(transport)
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(work,range(2)))
        self.assertEqual(transport.call_count,1)
        with Session(self.engine) as db:
            r=db.scalar(sa.select(CampaignRecipient))
            self.assertEqual((r.delivery_status,r.attempt_count),('sent',1))

    def test_crash_after_claim_stays_sending_and_never_retries(self):
        from app.models import CampaignRecipient,MarketingCampaign
        from app.services.marketing import now
        class SimulatedCrash(BaseException): pass
        with self.assertRaises(SimulatedCrash):
            self.process(Mock(side_effect=SimulatedCrash()))
        with Session(self.engine) as db,db.begin():
            r=db.scalar(sa.select(CampaignRecipient))
            self.assertEqual((r.delivery_status,r.attempt_count),('sending',1))
            db.get(MarketingCampaign,1).next_send_at=now()-timedelta(seconds=3)
        transport=Mock(); self.process(transport); transport.assert_not_called()

    def test_optout_committed_before_dispatch_is_skipped(self):
        from app.models import User,CampaignRecipient
        from app.services.marketing import unsubscribe
        with Session(self.engine) as db:
            unsubscribe(db,'s'*43)
        transport=Mock(); self.process(transport); transport.assert_not_called()
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(sa.select(CampaignRecipient)).delivery_status,'skipped')
            self.assertFalse(db.get(User,1).marketing_opt_in)


if __name__=='__main__':
    suite=unittest.TestSuite(EmailRaces(name) for name in EmailRaces.__dict__ if name.startswith('test_'))
    with patch('smtplib.SMTP',side_effect=AssertionError('Real SMTP forbidden')):
        result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())
