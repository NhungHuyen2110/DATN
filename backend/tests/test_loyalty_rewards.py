"""Phase 2 business/API coverage. Isolated memory DB and mock SMTP only."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import os
from unittest.mock import Mock, patch
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from sqlalchemy.exc import SQLAlchemyError
from test_coupons_api import CouponTests


class RewardTests(CouponTests):
    def earn(self, points, *, notify=False):
        from app.services.loyalty import reconcile_order
        with Session(self.engine) as db, db.begin():
            order = self.Order(code='EARN-' + str(db.scalar(select(func.count()).select_from(self.Order))),
                user_id=1, recipient_name='Fixture', phone='0912345678', address='Test address',
                status='delivered', payment_status='paid', payment_method='cod', stock_restored=False,
                subtotal_vnd=Decimal(points)*10000, discount_vnd=0, shipping_vnd=0, total_vnd=Decimal(points)*10000,
                earned_points=points)
            db.add(order); db.flush()
            reconcile_order(db, order, notify=notify)
            return order.id

    def benefits(self):
        from app.services.coupons import provision_member_benefits
        with Session(self.engine) as db, db.begin():
            provision_member_benefits(db, apply=True, activate=True)

    def me(self):
        return self.cart_call(path='/loyalty/me')[1]

    def point_order(self, points=1, **changes):
        return self.checkout(dict(self.shipping(), redeemed_points=points, **changes))

    def test_reward_member_spend_keeps_tier_cancel_once(self):
        self.earn(499); self.coupon_cart(price='1000000')
        status, order, _ = self.point_order(100)
        self.assertEqual(status, 201, order)
        self.assertEqual(Decimal(order['points_discount_vnd']), 10000)
        self.assertEqual(order['earned_points'], 99)
        self.assertEqual((self.me()['qualifying_points'],self.me()['available_points'],self.me()['tier']), (499,399,'member'))
        self.assertEqual(self.status(order['id'],'cancelled')[0],200)
        self.assertEqual(self.status(order['id'],'cancelled')[0],200)
        self.assertEqual(self.me()['available_points'],499)
        events=self.cart_call(path='/loyalty/transactions')[1]['items']
        self.assertEqual(sorted(e['event_type'] for e in events), ['earn','redeem','release'])
        self.assertEqual(sum(e['available_delta'] for e in events),499)
        self.assertEqual(sum(e['qualifying_delta'] for e in events),499)

    def test_reward_quote_pro_coupon_official_example_and_earn(self):
        self.earn(3558); self.benefits(); self.coupon_cart(price='5000000')
        request=dict(coupon_code='PRO10',redeemed_points=1000,
                     cart_item_ids=[i['id'] for i in self.cart_call()[1]['items']])
        status, quote, _=self.cart_call('POST','/checkout/quote',request)
        self.assertEqual(status,200,quote)
        for key in ('subtotal_vnd','coupon_discount_vnd','points_discount_vnd','total_vnd'):
            self.assertIsInstance(quote[key],str)
        self.assertEqual(quote['max_redeemable_points'],9000)
        self.assertEqual(quote['max_usable_points'],3558)
        self.assertEqual(Decimal(str(quote['total_vnd'])),4400000)
        self.assertEqual(quote['earned_points'],440)
        self.assertEqual(self.me()['available_points'],3558)
        status, order, _=self.point_order(**dict(points=1000,coupon_code='PRO10'))
        self.assertEqual(status,201,order)
        self.assertEqual(Decimal(order['total_vnd']),4400000)
        self.assertEqual(Decimal(order['coupon_discount_vnd']),500000)
        self.assertEqual(self.checkout(dict(self.shipping(),**request))[0],409)
        with Session(self.engine) as db, db.begin():
            from app.services.loyalty import reconcile_order
            row=db.get(self.Order,order['id']); row.status='delivered'; row.payment_status='paid'
            reconcile_order(db,row); reconcile_order(db,row)
        self.assertEqual((self.me()['qualifying_points'],self.me()['available_points']), (3998,2998))

    def test_reward_validation_strict_and_server_authoritative(self):
        self.earn(10); self.coupon_cart()
        for value in (-1,1.5,True,'1',None,10**36):
            with self.subTest(value=value): self.assertEqual(self.point_order(value)[0],422)
        self.assertEqual(self.point_order(11)[0],409)
        self.assertEqual(self.point_order(1,total_vnd=1)[0],422)
        self.assertEqual(self.point_order(1,points_discount_vnd=900000)[0],422)
        self.assertEqual(self.me()['available_points'],10)

    def test_reward_cap_floor_shipping_and_boundary(self):
        self.earn(5000); self.coupon_cart(price='100499')
        with patch.dict(os.environ, {'SHIPPING_FLAT_VND':'30000'}):
            status, quote, _=self.cart_call('POST','/checkout/quote',dict(redeemed_points=200))
        self.assertEqual(status,200)
        self.assertEqual(quote['max_redeemable_points'],200)
        self.assertEqual(Decimal(str(quote['shipping_vnd'])),30000)
        self.assertEqual(quote['earned_points'],8)
        self.assertEqual(Decimal(str(quote['total_vnd'])),110499)
        self.assertEqual(self.point_order(201)[0],409)
        self.assertEqual(self.point_order(200)[0],201)

    def test_reward_transaction_rollback_keeps_cart_coupon_stock_and_ledger(self):
        self.earn(1500); self.benefits(); self.coupon_cart()
        stock=self.stock()
        with patch.object(Session,'commit',side_effect=SQLAlchemyError('private')):
            self.assertEqual(self.point_order(100,coupon_code='PRO10')[0],500)
        self.assertEqual(self.me()['available_points'],1500)
        self.assertEqual(self.stock(),stock)
        self.assertEqual(self.cart_call()[1]['total_quantity'],1)
        self.assertFalse(self.cart_call(path='/loyalty/member-benefits')[1]['used_today'])
        self.assertEqual(len(self.cart_call(path='/loyalty/transactions')[1]['items']),1)

    def test_reward_vip_pro_exact_tier_and_thresholds(self):
        from app.core.loyalty_policy import tier
        for points, expected in [(499,'member'),(500,'vip'),(1499,'vip'),(1500,'pro')]:
            self.assertEqual(tier(points),expected)
        self.benefits(); self.coupon_cart()
        for code in ('VIP05','PRO10'):
            self.assertEqual(self.validate_coupon(code)[1]['reason'],'tier_mismatch')
            self.assertEqual(self.coupon_order(code)[0],409)
        self.earn(500)
        self.assertTrue(self.validate_coupon('VIP05')[1]['valid'])
        self.assertEqual(self.validate_coupon('PRO10')[1]['reason'],'tier_mismatch')
        status,order,_=self.point_order(1,coupon_code='VIP05')
        self.assertEqual(status,201)
        self.assertEqual(self.me()['tier'],'vip')
        self.earn(1000)
        self.coupon_cart()
        self.assertEqual(self.validate_coupon('PRO10')[1]['reason'],'daily_benefit_used')
        self.assertEqual(self.coupon_order('PRO10')[0],409)
        self.assertEqual(self.validate_coupon('VIP05')[1]['reason'],'tier_mismatch')
        self.assertEqual(self.status(order['id'],'cancelled')[0],200)
        self.assertTrue(self.validate_coupon('PRO10')[1]['valid'])

    def test_reward_daily_midnight_and_return_original_day(self):
        from app.core.loyalty_policy import benefit_day
        before=datetime(2026,11,30,16,59,59,tzinfo=timezone.utc)
        after=before+timedelta(seconds=1)
        self.assertNotEqual(benefit_day(before),benefit_day(after))
        self.earn(500); self.benefits(); self.coupon_cart()
        with patch('app.services.coupons.datetime') as clock:
            clock.now.return_value=before
            status,first,_=self.coupon_order('VIP05')
            self.assertEqual(status,201,first)
            self.coupon_cart()
            self.assertEqual(self.coupon_order('VIP05')[0],409)
            clock.now.return_value=after
            status,second,_=self.coupon_order('VIP05')
            self.assertEqual(status,201,second)
            self.assertEqual(self.status(first['id'],'cancelled')[0],200)
            self.coupon_cart()
            self.assertEqual(self.coupon_order('VIP05')[0],409)
            self.assertEqual(self.status(second['id'],'cancelled')[0],200)
            self.assertEqual(self.coupon_order('VIP05')[0],201)

    def test_reward_provision_idempotent_inactive_conflict_no_partial(self):
        from app.services.coupons import provision_member_benefits
        from app.models import Coupon
        from fastapi import HTTPException
        with Session(self.engine) as db:
            self.assertEqual(len(provision_member_benefits(db)['create']),2)
            self.assertEqual(db.scalar(select(func.count()).select_from(Coupon)),0)
            provision_member_benefits(db,apply=True); db.commit()
            self.assertEqual(provision_member_benefits(db,apply=True)['create'],[]); db.commit()
            self.assertTrue(all(not c.is_active for c in db.scalars(select(Coupon))))
            db.scalar(select(Coupon).where(Coupon.code=='PRO10')).discount_value=9; db.commit()
            with self.assertRaises(HTTPException): provision_member_benefits(db,apply=True,activate=True)
            db.rollback()
            self.assertTrue(all(not c.is_active for c in db.scalars(select(Coupon))))

    def test_reward_refund_shortfall_blocks_without_losing_debt(self):
        from app.services.loyalty import reconcile_order
        from fastapi import HTTPException
        original=self.earn(500); self.coupon_cart(); self.point_order(100)
        with Session(self.engine) as db:
            order=db.get(self.Order,original); order.payment_status='refunded'
            with self.assertRaises(HTTPException) as error: reconcile_order(db,order)
            self.assertEqual(error.exception.detail['shortfall_points'],100)
            db.rollback()
            self.assertEqual(db.get(self.Order,original).payment_status,'paid')
        self.assertEqual((self.me()['qualifying_points'],self.me()['available_points']),(500,400))

    def test_reward_upgrade_consent_once_mock_delivery_no_history_spam(self):
        from app.models import MarketingCampaign,CampaignRecipient,LoyaltyTierMilestone
        from app.services.marketing import process_one
        self.benefits(); self.earn(499)
        self.cart_call('PATCH','/loyalty/preferences',{'marketing_opt_in':True})
        self.earn(1,notify=True); self.earn(10,notify=True)
        with Session(self.engine) as db:
            c=db.scalar(select(MarketingCampaign))
            self.assertEqual(c.automatic_tier,'vip')
            self.assertEqual(db.scalar(select(func.count()).select_from(CampaignRecipient)),1)
            transport=Mock()
            with patch.dict(os.environ,{'MARKETING_PUBLIC_BASE_URL':'https://example.com','SMTP_FROM':'test@example.com'}):
                process_one(db,c.id,dry_run=False,transport=transport)
                process_one(db,c.id,dry_run=False,transport=transport)
            self.assertEqual(transport.call_count,1)
            self.assertIn('VIP05',transport.call_args.args[0].get_content())
            self.assertIn('5%',transport.call_args.args[0].get_content())
            self.assertIn('Customer 1',transport.call_args.args[0].get_content())
            self.assertIn('Hủy đăng ký',transport.call_args.args[0].get_content())
            self.assertEqual(db.scalar(select(func.count()).select_from(LoyaltyTierMilestone)),1)

    def test_reward_pro_upgrade_template_once(self):
        from app.models import MarketingCampaign,CampaignRecipient,LoyaltyTierMilestone
        from app.services.marketing import process_one
        self.benefits(); self.earn(1499)
        self.cart_call('PATCH','/loyalty/preferences',{'marketing_opt_in':True})
        self.earn(1,notify=True); self.earn(1,notify=True)
        with Session(self.engine) as db:
            c=db.scalar(select(MarketingCampaign))
            self.assertEqual(c.automatic_tier,'pro')
            self.assertEqual(db.scalar(select(func.count()).select_from(CampaignRecipient)),1)
            transport=Mock()
            with patch.dict(os.environ,{'MARKETING_PUBLIC_BASE_URL':'https://example.com','SMTP_FROM':'test@example.com'}):
                process_one(db,c.id,dry_run=False,transport=transport)
                process_one(db,c.id,dry_run=False,transport=transport)
            self.assertEqual(transport.call_count,1)
            message=transport.call_args.args[0]
            self.assertIn('PRO',str(message['Subject']))
            for text in ('PRO10','10%','Customer 1','Hủy đăng ký'):
                self.assertIn(text,message.get_content())
            self.assertEqual(db.scalar(select(func.count()).select_from(LoyaltyTierMilestone)),2)

    def test_reward_upgrade_without_consent_not_sent_later(self):
        from app.models import CampaignRecipient
        self.benefits(); self.earn(500,notify=True)
        self.cart_call('PATCH','/loyalty/preferences',{'marketing_opt_in':True})
        self.earn(1,notify=True)
        with Session(self.engine) as db:
            self.assertEqual(db.scalar(select(func.count()).select_from(CampaignRecipient)),0)
        self.coupon_cart()
        self.assertEqual(self.coupon_order('VIP05')[0],201)

    def test_reward_upgrade_optout_before_worker_skipped(self):
        from app.models import MarketingCampaign,CampaignRecipient
        from app.services.marketing import process_one
        self.benefits(); self.cart_call('PATCH','/loyalty/preferences',{'marketing_opt_in':True})
        self.earn(500,notify=True)
        self.cart_call('PATCH','/loyalty/preferences',{'marketing_opt_in':False})
        with Session(self.engine) as db, patch.dict(os.environ,{'MARKETING_PUBLIC_BASE_URL':'https://example.com','SMTP_FROM':'test@example.com'}):
            transport=Mock(); c=db.scalar(select(MarketingCampaign))
            process_one(db,c.id,dry_run=False,transport=transport)
            transport.assert_not_called()
            self.assertEqual(db.scalar(select(CampaignRecipient)).delivery_status,'skipped')

    def test_reward_selective_checkout_points_only_selected(self):
        self.earn(500); self.coupon_cart(); self.add(product_id=2)
        items=self.cart_call()[1]['items']; selected=items[0]['id']
        status,order,_=self.point_order(1,cart_item_ids=[selected])
        self.assertEqual(status,201)
        self.assertEqual(len(order['items']),1)
        self.assertEqual(len(self.cart_call()[1]['items']),1)
        self.assertEqual(self.me()['available_points'],499)

    def test_reward_cod_vnpay_sepay_payment_amounts(self):
        from app.services.payments import confirm_cod, create_vnpay_url
        from app.models import PaymentTransaction
        self.earn(500)
        earned=0
        for method in ('cod','vnpay','sepay'):
            with self.subTest(method=method):
                self.coupon_cart()
                config={'VNPAY_ENABLED':'true','VNPAY_TMN_CODE':'TESTCODE','VNPAY_HASH_SECRET':'synthetic-key',
                    'VNPAY_RETURN_URL':'https://example.com/payments/vnpay/return','SEPAY_ENABLED':'true','SEPAY_BANK_CODE':'VietinBank',
                    'SEPAY_ACCOUNT_NUMBER':'123456789','SEPAY_ACCOUNT_NAME':'FIXTURE','SEPAY_WEBHOOK_API_KEY':'synthetic-key-at-least-16'}
                with patch.dict(os.environ,config):
                    status,order,_=self.point_order(10,payment_method=method)
                    self.assertEqual(status,201,order)
                    if method=='cod':
                        with Session(self.engine) as db, db.begin():db.get(self.Order,order['id']).status='delivered'
                    with Session(self.engine) as db:
                        if method=='cod': confirm_cod(db,3,order['id'],'COD-'+str(order['id']))
                        elif method=='vnpay': create_vnpay_url(db,1,order['id'],'127.0.0.1')
                        row=db.scalar(select(PaymentTransaction).where(PaymentTransaction.order_id==order['id']))
                        self.assertEqual(row.amount_vnd,Decimal(order['total_vnd']))
                if method=='cod':earned=order['earned_points']
                self.assertEqual(self.me()['available_points'],500+earned-10*('cod','vnpay','sepay').index(method)-10)

    def test_reward_failed_payment_holds_points_until_valid_cancellation(self):
        self.earn(500); self.coupon_cart()
        status,order,_=self.point_order(100,payment_method='vnpay')
        self.assertEqual(status,201)
        status,result,_=self.cart_call('POST',f"/orders/{order['id']}/payments/vnpay")
        self.assertEqual(status,200)
        self.callback(self.callback_params(result,vnp_ResponseCode='24',vnp_TransactionStatus='02',vnp_TransactionNo='0'))
        self.assertEqual(self.me()['available_points'],400)
        self.assertEqual(self.cart_call('POST',f"/orders/{order['id']}/payments/vnpay")[0],409)
        self.assertEqual(self.me()['available_points'],400)
        self.assertEqual(self.status(order['id'],'cancelled')[0],200)
        self.assertEqual(self.me()['available_points'],500)

    def test_reward_admin_staff_dashboard_and_chatbot_compatibility(self):
        from app.services.payments import confirm_cod
        from app.services.ai_order_tools import get_order_statistics
        self.earn(500); self.create_coupon(); self.coupon_cart()
        status,order,_=self.point_order(100,coupon_code='SAVE10')
        self.assertEqual(status,201)
        with Session(self.engine) as db, db.begin():db.get(self.Order,order['id']).status='delivered'
        with Session(self.engine) as db:confirm_cod(db,3,order['id'],'REWARD-REPORT')
        for path,staff in [(f"/orders/{order['id']}",False),(f"/staff/orders/{order['id']}",True)]:
            status,body,_=self.admin_call(path=path,staff=staff)
            self.assertEqual(status,200,body)
            self.assertEqual(body['redeemed_points'],100)
            self.assertEqual(body['total_vnd'],order['total_vnd'])
        report=self.admin_call(path='/admin/dashboard')[1]
        self.assertEqual(Decimal(report['confirmed_payment_amount_vnd']),Decimal(order['total_vnd']))
        self.assertEqual(report['reconciliation_order_count'],1) # Earn fixture has no payment transaction.
        with Session(self.engine) as db:self.assertEqual(get_order_statistics(db)['total_orders'],2)

    def test_reward_reset_password_mock_tls_one_use_expiry_and_generic_response(self):
        from app.routers.password_reset import PasswordResetToken, _token_hash
        from urllib.parse import urlsplit,parse_qs
        config={'SMTP_HOST':'mock.invalid','SMTP_PORT':'587','SMTP_USER':'test@example.com',
            'SMTP_PASSWORD':'synthetic','SMTP_FROM':'test@example.com','PASSWORD_RESET_BASE_URL':'https://example.com',
            'PASSWORD_RESET_DEMO_MODE':'false'}
        with patch.dict(os.environ,config),patch('smtplib.SMTP') as smtp:
            smtp.return_value.__enter__.return_value.send_message.return_value = {}
            known=self.call('POST','/auth/forgot-password',{'email':'alice@example.com'})
            unknown=self.call('POST','/auth/forgot-password',{'email':'absent@example.com'})
            self.assertEqual(known[:2],unknown[:2])
            client=smtp.return_value.__enter__.return_value
            client.send_message.assert_called_once()
            context=client.starttls.call_args.kwargs['context']; self.assertTrue(context.check_hostname)
            content=client.send_message.call_args.args[0].get_content()
            link=next(line for line in content.splitlines() if line.startswith('https://'))
            self.assertEqual(urlsplit(link).path,'/pages/reset-password.html')
            token=parse_qs(urlsplit(link).query)['token'][0]
        body={'token':token,'new_password':'New-password-123!'}
        self.assertEqual(self.call('POST','/auth/reset-password',body)[0],200)
        self.assertEqual(self.call('POST','/auth/reset-password',body)[0],400)
        with Session(self.engine) as db,db.begin():
            db.add(PasswordResetToken(user_id=1,token_hash=_token_hash('e'*32),expires_at=datetime.now(timezone.utc)-timedelta(seconds=1)))
        self.assertEqual(self.call('POST','/auth/reset-password',dict(body,token='e'*32))[0],400)

    def test_reward_reset_invalid_origin_stays_generic_and_never_logs_token(self):
        import io
        for base in ('https://[','http://example.com','https://example.com/subpath'):
            with self.subTest(base=base),patch.dict(os.environ,{'PASSWORD_RESET_BASE_URL':base}),patch(
                'app.routers.password_reset.secrets.token_urlsafe',return_value='s'*43),patch(
                'app.routers.password_reset._send_email') as send,patch('sys.stdout',new_callable=io.StringIO) as output:
                known=self.call('POST','/auth/forgot-password',{'email':'alice@example.com'})
                unknown=self.call('POST','/auth/forgot-password',{'email':'absent@example.com'})
                self.assertEqual(known[:2],unknown[:2])
                send.assert_not_called()
                self.assertNotIn('s'*43,output.getvalue())
