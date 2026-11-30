"""Offline real API/ledger tests with memory database and mock SMTP only."""
import asyncio
from datetime import timedelta
from decimal import Decimal
import os
import smtplib
from types import SimpleNamespace
from unittest.mock import Mock, patch
import sqlalchemy as sa
from sqlalchemy.orm import Session
from test_coupons_api import CouponTests


class LoyaltyMarketingTests(CouponTests):
    def prepare_order(self, price="5000000", discount="500000", method="cod"):
        self.create_coupon(discount_type="fixed", discount_value=discount, max_discount_vnd=None)
        self.coupon_cart(price=price)
        status, order, _ = self.coupon_order()
        self.assertEqual(status, 201)
        with Session(self.engine) as db, db.begin():
            db.get(self.Order, order['id']).payment_method = method
        return order['id']

    def set_order(self, ident, status, payment):
        from app.services.loyalty import reconcile_order
        with Session(self.engine) as db, db.begin():
            order = db.scalar(sa.select(self.Order).where(self.Order.id == ident).with_for_update())
            order.status, order.payment_status = status, payment
            order.stock_restored = status == 'cancelled'
            reconcile_order(db, order)

    def test_loyalty_precision_and_thresholds(self):
        from app.services.loyalty import points_for, tier
        self.assertEqual(points_for(SimpleNamespace(subtotal_vnd=Decimal('5000000'), discount_vnd=Decimal('500000'), shipping_vnd=Decimal('30000'))), 450)
        for value, expected in ((499,'member'),(500,'vip'),(1499,'vip'),(1500,'pro')):
            self.assertEqual(tier(value), expected)
        self.assertEqual(points_for(SimpleNamespace(subtotal_vnd=Decimal('9999.99'), discount_vnd=Decimal('0'))), 0)
        self.assertEqual(points_for(SimpleNamespace(subtotal_vnd=Decimal('999999999999999999999999999999999999.99'), discount_vnd=Decimal('0'))), 99999999999999999999999999999999)

    def test_loyalty_payment_status_matrix_and_repeated_requests(self):
        from app.services.loyalty import balance
        ident = self.prepare_order()
        for method in ('cod','vnpay','sepay'):
            with Session(self.engine) as db, db.begin():
                db.get(self.Order, ident).payment_method = method
            for status, payment in (('pending','unpaid'),('delivered','unpaid'),('shipping','paid'),('cancelled','unpaid')):
                self.set_order(ident, status, payment)
                with Session(self.engine) as db:
                    self.assertEqual(balance(db, 1), 0)
        self.set_order(ident, 'delivered', 'paid')
        self.set_order(ident, 'delivered', 'paid')
        with Session(self.engine) as db:
            self.assertEqual(balance(db, 1), 450)
        self.assertEqual(self.cart_call(path=f'/orders/{ident}/loyalty')[1]['status'], 'earned')
        self.assertEqual(self.cart_call(path=f'/orders/{ident}/loyalty',other=True)[0],404)

    def test_loyalty_cod_actual_confirmation_hook(self):
        ident = self.prepare_order()
        for state in ('confirmed','packing','shipping','delivered'):
            self.assertEqual(self.status(ident,state)[0],200)
        self.assertEqual(self.cart_call(path='/loyalty/me')[1]['total_points'],0)
        from app.services.payments import confirm_cod
        with Session(self.engine) as db:
            confirm_cod(db, 3, ident, 'LOYALTY-COD-1')
            confirm_cod(db, 3, ident, 'LOYALTY-COD-1')
        self.assertEqual(self.cart_call(path='/loyalty/me')[1]['total_points'],450)

    def test_loyalty_reversal_rollback_and_backfill(self):
        from app.services.loyalty import backfill, balance, reconcile_order
        ident = self.prepare_order()
        with Session(self.engine) as db, db.begin():
            order = db.get(self.Order,ident)
            order.status, order.payment_status = 'delivered','paid'
        with Session(self.engine) as db:
            self.assertEqual(backfill(db),dict(customers=1,eligible_orders=1,expected_points=450,dry_run=True))
            self.assertEqual(balance(db,1),0)
            self.assertEqual(backfill(db,apply=True)['expected_points'],450)
            self.assertEqual(backfill(db,apply=True)['expected_points'],0)
            order = db.scalar(sa.select(self.Order).where(self.Order.id==ident).with_for_update())
            order.payment_status = 'refunded'; reconcile_order(db,order); db.rollback()
            self.assertEqual(balance(db,1),450)
        self.set_order(ident,'delivered','refunded'); self.set_order(ident,'delivered','refunded')
        with Session(self.engine) as db:
            self.assertEqual(balance(db,1),0)
        self.assertEqual(self.cart_call(path=f'/orders/{ident}/loyalty')[1]['status'],'reversed')

    def test_loyalty_customer_isolation_and_admin_tier_pagination(self):
        from app.models import LoyaltyAccount
        with Session(self.engine) as db, db.begin():
            db.add(LoyaltyAccount(user_id=2,total_points=1500))
        self.assertEqual(self.cart_call(path='/loyalty/me')[1]['tier'],'member')
        self.assertEqual(self.cart_call(path='/loyalty/me',other=True)[1]['tier'],'pro')
        self.assertEqual(self.cart_call(path='/admin/customers/2/loyalty/transactions')[0],403)
        from app.services.admin_customers import list_customers
        with Session(self.engine) as db:
            result=list_customers(db,1,1,tier='pro')
            self.assertEqual(result['total'],1); self.assertEqual(result['items'][0]['id'],2)
            self.assertEqual(result['tier_counts']['pro'],1)

    def test_loyalty_tier_coupon_validate_and_checkout(self):
        self.create_coupon(target_tier='vip'); self.coupon_cart()
        self.assertEqual(self.validate_coupon()[1]['reason'],'tier_mismatch')
        self.assertEqual(self.coupon_order()[0],409)
        self.assertEqual(self.admin_call('PATCH','/admin/coupons/1',{'target_tier':'member'})[0],200)
        self.assertTrue(self.validate_coupon()[1]['valid'])
        self.assertEqual(self.coupon_order()[0],201)

    def campaign_setup(self, target='member'):
        self.create_coupon()
        self.assertFalse(self.cart_call(path='/loyalty/me')[1]['marketing_opt_in'])
        self.assertEqual(self.cart_call('PATCH','/loyalty/preferences',{'marketing_opt_in':True})[0],200)
        body=dict(campaign_name='Loyalty launch',target_tier=target,coupon_id=1,subject='Ưu đãi thành viên',content='Nội dung <script>không chạy</script>')
        result=self.admin_call('POST','/admin/marketing/campaigns',body)
        self.assertEqual(result[0],201,result[1])
        return result[1]['id']

    def test_marketing_draft_permissions_and_queue_idempotency(self):
        ident=self.campaign_setup()
        for path in ('/loyalty/me','/loyalty/transactions','/loyalty/offers'):
            self.assertEqual(self.admin_call(path=path,staff=True)[0],403)
        self.assertEqual(self.cart_call(path='/admin/marketing/campaigns')[0],403)
        self.assertEqual(self.admin_call(path='/admin/marketing/campaigns',staff=True)[0],403)
        self.assertEqual(self.admin_call(path=f'/admin/marketing/campaigns/{ident}/preview')[1]['eligible_recipients'],1)
        for _ in range(2):
            self.assertEqual(self.admin_call('POST',f'/admin/marketing/campaigns/{ident}/send',{'confirm':True})[0],200)
        self.assertEqual(self.admin_call(path=f'/admin/marketing/campaigns/{ident}/recipients')[1]['total'],1)

    def process(self, ident, transport):
        from app.services.marketing import process_one
        with patch.dict(os.environ,{'MARKETING_PUBLIC_BASE_URL':'https://example.com','SMTP_FROM':'test@example.com'}), Session(self.engine) as db:
            return process_one(db,ident,dry_run=False,transport=transport)

    def queue_campaign(self,ident):
        self.admin_call('POST',f'/admin/marketing/campaigns/{ident}/send',{'confirm':True})

    def test_marketing_sends_once_private_and_unsubscribe(self):
        ident=self.campaign_setup(); self.queue_campaign(ident)
        transport=Mock(); self.process(ident,transport); self.process(ident,transport)
        self.assertEqual(transport.call_count,1)
        message=transport.call_args.args[0]
        self.assertEqual(message['To'],'alice@example.com'); self.assertIsNone(message['Cc'])
        from urllib.parse import urlsplit, parse_qs
        link = urlsplit(str(message['List-Unsubscribe']).strip('<>'))
        self.assertEqual(link.path, '/api/marketing/unsubscribe')
        token = parse_qs(link.query)['token'][0]
        # nginx strips /api before forwarding to the backend route.
        import httpx
        async def through_proxy_path():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url='https://example.com') as client:
                return await client.get(link.path.removeprefix('/api'), params={'token': token})
        self.assertEqual(asyncio.run(through_proxy_path()).status_code, 200)
        self.assertIn('Hủy đăng ký',message.get_content())
        from app.services.marketing import unsubscribe
        with Session(self.engine) as db:
            token=db.get(self.User,1).marketing_token
            unsubscribe(db,token); unsubscribe(db,token)
            self.assertFalse(db.get(self.User,1).marketing_opt_in)

    def test_marketing_rechecks_optout_locked_and_tier(self):
        for condition in ('optout','locked','role','coupon','tier'):
            with self.subTest(condition=condition):
                if condition!='optout':
                    # Restore the one fixture customer, create a fresh campaign.
                    with Session(self.engine) as db, db.begin():
                        user=db.get(self.User,1); user.is_active=True; user.marketing_opt_in=True; user.role_id=1
                        db.get(self.Coupon,1).is_active=True
                if condition=='optout':
                    ident=self.campaign_setup()
                else:
                    from app.routers.loyalty import CampaignInput
                    from app.services.marketing import save
                    with Session(self.engine) as db:
                        ident=save(db,3,CampaignInput(campaign_name=condition,target_tier='member',coupon_id=1,subject='Test',content='Test'))['id']
                self.queue_campaign(ident)
                with Session(self.engine) as db, db.begin():
                    user=db.get(self.User,1)
                    if condition=='optout': user.marketing_opt_in=False
                    elif condition=='locked': user.is_active=False
                    elif condition=='role': user.role_id=4
                    elif condition=='coupon': db.get(self.Coupon,1).is_active=False
                    else:
                        from app.models import LoyaltyAccount
                        db.add(LoyaltyAccount(user_id=1,total_points=500))
                transport=Mock(); self.process(ident,transport); transport.assert_not_called()

    def test_marketing_smtp_errors_and_ambiguous_never_retry(self):
        ident=self.campaign_setup(); self.queue_campaign(ident)
        self.process(ident,Mock(side_effect=TimeoutError('sensitive@example.com password')))
        result=self.admin_call(path=f'/admin/marketing/campaigns/{ident}/recipients')[1]['items'][0]
        self.assertEqual(result['delivery_status'],'unknown'); self.assertNotIn('sensitive',result['last_error'])
        transport=Mock(); self.process(ident,transport); transport.assert_not_called()

    def test_marketing_dry_run_never_claims_or_sends(self):
        ident=self.campaign_setup(); self.queue_campaign(ident)
        from app.services.marketing import process_one
        with Session(self.engine) as db, patch('app.services.marketing.smtp_send') as transport:
            self.assertTrue(process_one(db,ident)['dry_run']); transport.assert_not_called()
        self.assertEqual(self.admin_call(path=f'/admin/marketing/campaigns/{ident}/recipients')[1]['items'][0]['attempt_count'],0)

    def test_marketing_public_base_requires_origin(self):
        ident=self.campaign_setup(); self.queue_campaign(ident)
        from app.services.marketing import process_one
        for base in ('https://example.com/api', 'http://example.com', 'https://user:pass@example.com', 'https://example.com?x=1'):
            with self.subTest(base=base), Session(self.engine) as db, patch.dict(os.environ, {'MARKETING_PUBLIC_BASE_URL':base}):
                transport=Mock()
                with self.assertRaises(RuntimeError): process_one(db,ident,dry_run=False,transport=transport)
                transport.assert_not_called()

    def test_marketing_smtp_uses_verified_tls_and_existing_configuration(self):
        from email.message import EmailMessage
        from app.services.marketing import smtp_send
        message=EmailMessage(); message['To']='fixture@example.com'; message.set_content('Test')
        config={'MARKETING_EMAIL_ENABLED':'true','SMTP_HOST':'mock.invalid','SMTP_PORT':'587',
                'SMTP_USER':'fixture','SMTP_PASSWORD':'fake-only','SMTP_FROM':'fixture@example.com'}
        with patch.dict(os.environ,config), patch('app.services.marketing.smtplib.SMTP') as smtp:
            smtp.return_value.__enter__.return_value.send_message.return_value = {}
            smtp_send(message)
            smtp.assert_called_once_with('mock.invalid',587,timeout=10)
            client=smtp.return_value.__enter__.return_value
            context=client.starttls.call_args.kwargs['context']
            self.assertTrue(context.check_hostname)
            import ssl
            self.assertEqual(context.verify_mode,ssl.CERT_REQUIRED)
            self.assertEqual([c[0] for c in client.method_calls],['starttls','login','send_message'])
            client.send_message.assert_called_once_with(message)

    def test_marketing_wrong_tier_nonconsenting_and_inactive_excluded(self):
        ident=self.campaign_setup(target='vip')
        self.assertEqual(self.admin_call(path=f'/admin/marketing/campaigns/{ident}/preview')[1]['eligible_recipients'],0)
        self.assertEqual(self.cart_call('PATCH','/loyalty/preferences',{'marketing_opt_in':False})[0],200)
        from app.routers.loyalty import CampaignInput
        from app.services.marketing import save, audience, campaign
        with Session(self.engine) as db:
            ident=save(db,3,CampaignInput(campaign_name='All',target_tier='all',coupon_id=1,subject='Test',content='Test'))['id']
            self.assertEqual(audience(db,campaign(db,ident)),[])
            user=db.get(self.User,1); user.marketing_opt_in=True; user.is_active=False; db.commit()
            self.assertEqual(audience(db,campaign(db,ident)),[])

    def test_marketing_rejection_crash_claim_and_default_disabled(self):
        ident=self.campaign_setup(); self.queue_campaign(ident)
        self.process(ident,Mock(side_effect=smtplib.SMTPAuthenticationError(535,b'sensitive')))
        result=self.admin_call(path=f'/admin/marketing/campaigns/{ident}/recipients')[1]['items'][0]
        self.assertEqual(result['delivery_status'],'failed')
        from app.models import CampaignRecipient
        from app.services.marketing import process_one
        with Session(self.engine) as db, db.begin():
            row=db.get(CampaignRecipient,result['id']); row.delivery_status='sending'
        transport=Mock(); self.process(ident,transport); transport.assert_not_called()
        with Session(self.engine) as db, patch.dict(os.environ,{'MARKETING_EMAIL_ENABLED':'false','MARKETING_PUBLIC_BASE_URL':'https://example.com'}):
            with self.assertRaises(RuntimeError): process_one(db,ident,dry_run=False)

    def test_loyalty_ledger_unique_and_inconsistent_balance_fail_closed(self):
        from app.models import LoyaltyAccount, LoyaltyTransaction
        from app.services.loyalty import reconcile_order
        from sqlalchemy.exc import IntegrityError
        ident=self.prepare_order(); self.set_order(ident,'delivered','paid')
        with Session(self.engine) as db:
            db.add(LoyaltyTransaction(user_id=1,order_id=ident,event_type='earn',points_delta=450))
            with self.assertRaises(IntegrityError): db.commit()
            db.rollback()
            db.get(LoyaltyAccount,1).total_points=0; db.commit()
            order=db.scalar(sa.select(self.Order).where(self.Order.id==ident).with_for_update())
            order.payment_status='refunded'
            from fastapi import HTTPException
            with self.assertRaises(HTTPException): reconcile_order(db,order)
            db.rollback()
            self.assertEqual(db.get(self.Order,ident).payment_status,'paid')

    def test_loyalty_reversal_survives_customer_role_change(self):
        ident=self.prepare_order(); self.set_order(ident,'delivered','paid')
        with Session(self.engine) as db, db.begin():
            db.get(self.User,1).role_id=4
        self.set_order(ident,'delivered','refunded')
        from app.services.loyalty import balance
        with Session(self.engine) as db:
            self.assertEqual(balance(db,1),0)

    def test_online_delivered_transition_awards_in_business_transaction(self):
        ident=self.prepare_order(method='vnpay')
        with Session(self.engine) as db, db.begin():
            order=db.get(self.Order,ident); order.payment_status='paid'; order.status='shipping'
        self.assertEqual(self.status(ident,'delivered')[0],200)
        self.assertEqual(self.status(ident,'delivered')[0],200)
        self.assertEqual(self.cart_call(path='/loyalty/me')[1]['total_points'],450)
