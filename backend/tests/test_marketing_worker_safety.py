"""New worker operator safeguards, only memory fixtures and injected transport."""
import asyncio
import os
from pathlib import Path
import threading
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
import sqlalchemy as sa
from sqlalchemy.orm import Session
from test_loyalty_marketing import LoyaltyMarketingTests
from marketing_worker import run_batch, reviewed_ids, reserve, state_lock


class MarketingWorkerSafetyTests(LoyaltyMarketingTests):
    def new_campaign(self):
        from app.models import MarketingCampaign, CampaignRecipient
        ident = self.campaign_setup()
        with Session(self.engine) as db, db.begin():
            db.get(MarketingCampaign, ident).id = 4
            db.flush()
            for i, state in ((1, 'queued'), (2, 'queued'), (3, 'draft')):
                db.add(MarketingCampaign(id=i, campaign_name='Historical', target_tier='member',
                    coupon_id=1, subject='Historical', content='Never send', status=state, created_by=3))
            db.flush()
            db.add(CampaignRecipient(campaign_id=1, user_id=1, delivery_status='pending', attempt_count=0))
        self.queue_campaign(4)
        return 4

    def batch(self, folder, transport, **kwargs):
        with patch.dict(os.environ, {'MARKETING_PUBLIC_BASE_URL': 'https://shop.example.com',
                                    'SMTP_FROM': 'test@example.com', 'MARKETING_EMAIL_ENABLED': 'false'}):
            return run_batch(self.engine, [4], folder, apply=True, transport=transport, **kwargs)

    def test_worker_excludes_old_campaigns_even_when_explicitly_requested(self):
        self.new_campaign()
        for ids in ([], [1], [2], [3], [4, 1], [0], [-1]):
            with self.subTest(ids=ids), self.assertRaises(ValueError): reviewed_ids(ids)
        with TemporaryDirectory() as folder:
            transport = Mock()
            self.assertEqual(self.batch(folder, transport, limit=1)['processed'], 1)
            self.assertEqual(transport.call_count, 1)
        from app.models import MarketingCampaign, CampaignRecipient
        with Session(self.engine) as db:
            self.assertEqual([(c.id,c.status) for c in db.scalars(sa.select(MarketingCampaign).where(
                MarketingCampaign.id <= 3).order_by(MarketingCampaign.id))], [(1,'queued'),(2,'queued'),(3,'draft')])
            old = db.scalar(sa.select(CampaignRecipient).where(CampaignRecipient.campaign_id==1))
            self.assertEqual((old.delivery_status,old.attempt_count),('pending',0))

    def test_worker_restart_does_not_repeat_sent_or_unknown(self):
        self.new_campaign()
        from app.models import CampaignRecipient
        with TemporaryDirectory() as folder:
            first = Mock(side_effect=TimeoutError('secret-not-for-log'))
            self.batch(folder, first, limit=1)
            with patch('marketing_worker.INTERVAL_SECONDS',0):
                again = Mock(); self.batch(folder, again, limit=1); again.assert_not_called()
            with Session(self.engine) as db:
                row=db.scalar(sa.select(CampaignRecipient).where(CampaignRecipient.campaign_id==4))
                self.assertEqual((row.delivery_status,row.attempt_count),('unknown',1))

    def test_worker_sending_claim_is_not_retried_after_crash(self):
        self.new_campaign()
        from app.models import CampaignRecipient
        with Session(self.engine) as db, db.begin():
            row=db.scalar(sa.select(CampaignRecipient).where(CampaignRecipient.campaign_id==4))
            row.delivery_status='sending'; row.attempt_count=1
        with TemporaryDirectory() as folder:
            transport=Mock(); self.batch(folder,transport,limit=1); transport.assert_not_called()

    def test_worker_restart_does_not_repeat_successful_delivery(self):
        self.new_campaign()
        with TemporaryDirectory() as folder:
            transport=Mock(); self.batch(folder,transport,limit=1)
            with patch('marketing_worker.INTERVAL_SECONDS',0):
                result=self.batch(folder,transport,limit=1)
            self.assertEqual(transport.call_count,1)
            self.assertEqual(result['reason'],'no_pending_recipients')
        from app.models import MarketingCampaign
        with Session(self.engine) as db:
            self.assertEqual(db.get(MarketingCampaign,4).status,'completed')

    def test_worker_explicit_smtp_rejection_fails_without_retry_or_secret_log(self):
        import contextlib,io,smtplib
        self.new_campaign()
        transport=Mock(side_effect=smtplib.SMTPRecipientsRefused({'synthetic@example.com':(550,b'synthetic-secret')}))
        with TemporaryDirectory() as folder,contextlib.redirect_stdout(io.StringIO()) as output:
            self.batch(folder,transport,limit=1)
            with patch('marketing_worker.INTERVAL_SECONDS',0):self.batch(folder,transport,limit=1)
            self.assertEqual(transport.call_count,1)
            self.assertNotIn('synthetic-secret',output.getvalue())
            self.assertNotIn('synthetic@example.com',output.getvalue())
        from app.models import CampaignRecipient
        with Session(self.engine) as db:
            row=db.scalar(sa.select(CampaignRecipient).where(CampaignRecipient.campaign_id==4))
            self.assertEqual((row.delivery_status,row.attempt_count),('failed',1))

    def test_worker_stop_budget_and_pacing_survive_restart(self):
        self.new_campaign()
        with TemporaryDirectory() as folder:
            p=Path(folder); transport=Mock(); (p/'STOP').touch()
            self.assertEqual(self.batch(p,transport)['reason'],'stop_requested')
            (p/'STOP').unlink()
            reserve(p,[1000]*100)
            self.assertEqual(self.batch(p,transport,clock=lambda:1001)['reason'],'rolling_24h_budget')
            reserve(p,[1000])
            stop=Mock(); stop.is_set.side_effect=[False,True]; stop.wait.return_value=False
            self.assertEqual(self.batch(p,transport,clock=lambda:1001,stop=stop)['reason'],'stop_requested')
            stop.wait.assert_called_once_with(1)
            transport.assert_not_called()

    def test_worker_single_instance_and_invalid_state_fail_closed(self):
        self.new_campaign()
        with TemporaryDirectory() as folder:
            p=Path(folder)
            with state_lock(p):
                with self.assertRaises(OSError):
                    with state_lock(p): pass
            (p/'reservations.json').write_text('{broken',encoding='utf-8')
            transport=Mock()
            with self.assertRaises(ValueError): self.batch(p,transport)
            transport.assert_not_called()

    def test_worker_disabled_and_dry_run_never_send(self):
        self.new_campaign()
        with TemporaryDirectory() as folder, patch.dict(os.environ,{'MARKETING_EMAIL_ENABLED':'false'}):
            with self.assertRaises(RuntimeError):run_batch(self.engine,[4],folder,apply=True)
            result=run_batch(self.engine,[4],folder)
            self.assertTrue(result['dry_run'])
            self.assertFalse((Path(folder)/'reservations.json').exists())

    def test_reset_origin_ignores_untrusted_host_headers(self):
        import httpx
        async def request():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),
                base_url='http://attacker.invalid') as client:
                return await client.post('/auth/forgot-password',json={'email':'alice@example.com'},
                    headers={'Host':'attacker.invalid','X-Forwarded-Host':'attacker.invalid',
                             'X-Forwarded-Proto':'http'})
        with patch.dict(os.environ,{'PASSWORD_RESET_BASE_URL':'https://shop.example.com',
            'PASSWORD_RESET_DEMO_MODE':'false'}),patch('app.routers.password_reset._send_email',return_value=True) as send:
            self.assertEqual(asyncio.run(request()).status_code,200)
            self.assertTrue(send.call_args.args[1].startswith('https://shop.example.com/pages/reset-password.html?token='))
            self.assertNotIn('attacker',send.call_args.args[1])

    def test_worker_requires_separate_tier_approval(self):
        self.new_campaign()
        from app.models import MarketingCampaign
        with Session(self.engine) as db,db.begin():
            c=db.get(MarketingCampaign,4);c.automatic_tier='vip';c.target_tier='vip';c.coupon_id=None
        with TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):run_batch(self.engine,[4],folder)
