"""Email acceptance against isolated fixtures; all SMTP calls are mocked."""
import contextlib
import io
import os
from pathlib import Path
import smtplib
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, Mock, patch

from sqlalchemy.orm import Session
from test_loyalty_marketing import LoyaltyMarketingTests


class EmailIntegrationTests(LoyaltyMarketingTests):
    def test_private_config_only_email_keys_and_environment_precedence(self):
        from app.services.email_settings import setting
        with TemporaryDirectory() as folder:
            config = Path(folder) / 'smtp.env'
            config.write_text("SMTP_HOST=smtp.fixture.invalid\nSMTP_PASSWORD='literal${SECRET}'\nPOSTGRES_DB=forbidden\nMARKETING_EMAIL_ENABLED=true\n", encoding='utf-8')
            with patch.dict(os.environ, {'SMTP_CONFIG_FILE': str(config), 'SMTP_HOST': '',
                    'SMTP_PASSWORD': '', 'MARKETING_EMAIL_ENABLED': 'false'}):
                self.assertEqual(setting('SMTP_HOST'), 'smtp.fixture.invalid')
                self.assertEqual(setting('SMTP_PASSWORD'), 'literal${SECRET}')
                self.assertEqual(setting('MARKETING_EMAIL_ENABLED'), 'false')
                with self.assertRaises(ValueError):
                    setting('POSTGRES_DB')
            with patch.dict(os.environ, {'SMTP_CONFIG_FILE': str(config), 'SMTP_HOST': 'process.invalid'}):
                self.assertEqual(setting('SMTP_HOST'), 'process.invalid')

    def test_transport_utf8_sender_and_gmail_sequence(self):
        from app.routers.password_reset import _send_email
        from email.utils import parseaddr
        client = MagicMock()
        client.send_message.return_value = {}
        config = {'SMTP_HOST':'smtp.fixture.invalid', 'SMTP_PORT':'587',
            'SMTP_USER':'sender@example.com', 'SMTP_PASSWORD':'synthetic-secret',
            'SMTP_FROM':'sender@example.com', 'SMTP_FROM_NAME':'LUMIÈRE Fine Jewelry'}
        with patch.dict(os.environ, config), patch('smtplib.SMTP') as smtp:
            smtp.return_value.__enter__.return_value = client
            self.assertTrue(_send_email('recipient@example.com', 'http://localhost:18080/pages/reset-password.html?token=synthetic'))
            smtp.assert_called_once_with('smtp.fixture.invalid', 587, timeout=10)
        self.assertEqual([c[0] for c in client.method_calls], ['starttls','login','send_message'])
        message = client.send_message.call_args.args[0]
        self.assertEqual(parseaddr(str(message['From'])), ('LUMIÈRE Fine Jewelry','sender@example.com'))
        self.assertEqual(str(message['To']), 'recipient@example.com')
        self.assertIn('Đặt lại mật khẩu', str(message['Subject']))
        self.assertEqual(message.get_content_charset(), 'utf-8')
        self.assertIn('15 phút', message.get_content())

    def test_transport_rejections_and_timeout_do_not_log_secrets(self):
        from app.services.email_transport import send
        from email.message import EmailMessage
        message = EmailMessage(); message['To']='test@example.com'; message.set_content('Test')
        errors = [smtplib.SMTPAuthenticationError(535,b'synthetic-secret'),
            smtplib.SMTPDataError(451,b'synthetic-secret'),
            smtplib.SMTPDataError(550,b'synthetic-secret'), TimeoutError('synthetic-secret')]
        config = {'SMTP_HOST':'smtp.fixture.invalid','SMTP_USER':'test','SMTP_PASSWORD':'synthetic-secret'}
        for error in errors:
            client = MagicMock(); client.send_message.side_effect=error
            with self.subTest(error=type(error).__name__), patch.dict(os.environ,config), patch('smtplib.SMTP') as smtp, contextlib.redirect_stdout(io.StringIO()) as output:
                smtp.return_value.__enter__.return_value=client
                with self.assertRaises(type(error)): send(message)
                self.assertNotIn('synthetic-secret',output.getvalue())

    def test_nonempty_refusal_map_is_never_success(self):
        from app.services.email_transport import send
        from email.message import EmailMessage
        client = MagicMock(); client.send_message.return_value={'test@example.com':(550,b'rejected')}
        with patch.dict(os.environ, {'SMTP_HOST':'fixture.invalid','SMTP_USER':'test','SMTP_PASSWORD':'synthetic'}), patch('smtplib.SMTP') as smtp:
            smtp.return_value.__enter__.return_value=client
            with self.assertRaises(smtplib.SMTPRecipientsRefused): send(EmailMessage())

    def test_no_audience_remains_draft_and_empty(self):
        ident = self.campaign_setup(target='vip')
        self.assertEqual(self.admin_call('POST',f'/admin/marketing/campaigns/{ident}/send',{'confirm':True})[0],409)
        self.assertEqual(self.admin_call(path=f'/admin/marketing/campaigns/{ident}')[1]['status'],'draft')
        self.assertEqual(self.admin_call(path=f'/admin/marketing/campaigns/{ident}/recipients')[1]['total'],0)

    def test_smtp_temporary_permanent_errors_remain_unknown_without_retry(self):
        from app.models import CampaignRecipient
        first=self.campaign_setup()
        for code in (451,550):
            if code == 451:
                ident=first
            else:
                from app.routers.loyalty import CampaignInput
                from app.services.marketing import save
                with Session(self.engine) as db:
                    ident=save(db,3,CampaignInput(campaign_name='Second',target_tier='member',coupon_id=1,subject='Test',content='Test'))['id']
            self.queue_campaign(ident)
            self.process(ident,Mock(side_effect=smtplib.SMTPDataError(code,b'synthetic-secret')))
            transport=Mock(); self.process(ident,transport); transport.assert_not_called()
            with Session(self.engine) as db:
                import sqlalchemy as sa
                row=db.scalar(sa.select(CampaignRecipient).where(CampaignRecipient.campaign_id==ident))
                self.assertEqual((row.delivery_status,row.attempt_count),('unknown',1))
                self.assertNotIn('synthetic-secret',row.last_error)

    def test_campaign_pacing_does_not_claim_next_recipient_early(self):
        from app.models import CampaignRecipient
        ident=self.campaign_setup(); self.queue_campaign(ident)
        with Session(self.engine) as db,db.begin():
            user=db.get(self.User,2); user.marketing_opt_in=True; user.marketing_token='b'*43
            db.add(CampaignRecipient(campaign_id=ident,user_id=2,delivery_status='pending',attempt_count=0))
        transport=Mock(); self.process(ident,transport)
        self.assertFalse(self.process(ident,transport)['processed'])
        self.assertEqual(transport.call_count,1)

    def test_reset_local_origin_new_login_old_password_invalid_and_sessions_revoked(self):
        from app.routers.password_reset import PasswordResetToken, _token_hash
        from app.core.security import verify_password
        from urllib.parse import urlsplit,parse_qs
        from datetime import datetime,timezone,timedelta
        with patch.dict(os.environ,{'PASSWORD_RESET_BASE_URL':'http://localhost:18080',
                'PASSWORD_RESET_DEMO_MODE':'false','MARKETING_EMAIL_ENABLED':'false'}), patch('app.routers.password_reset._send_email',return_value=True) as send:
            self.assertEqual(self.call('POST','/auth/forgot-password',{'email':'alice@example.com'})[0],200)
            url=send.call_args.args[1]
            self.assertTrue(url.startswith('http://localhost:18080/pages/reset-password.html?token='))
            token=parse_qs(urlsplit(url).query)['token'][0]
        with Session(self.engine) as db:
            row=db.query(PasswordResetToken).one()
            self.assertEqual(row.token_hash,_token_hash(token)); self.assertNotEqual(row.token_hash,token)
            self.assertLess(abs((row.expires_at.replace(tzinfo=timezone.utc)-datetime.now(timezone.utc)).total_seconds()-900),5)
        self.assertEqual(self.call('POST','/auth/reset-password',{'token':'z'*43,'new_password':'New-password-123!'})[0],400)
        self.assertEqual(self.call('POST','/auth/reset-password',{'token':token,'new_password':'New-password-123!'})[0],200)
        self.assertEqual(self.call('GET','/auth/me')[0],401)
        with Session(self.engine) as db:
            user=db.get(self.User,1)
            self.assertTrue(verify_password('New-password-123!',user.password_hash))
            self.assertFalse(verify_password(self.password,user.password_hash))
        new=self.call('POST','/auth/login',{'email':'alice@example.com','password':'New-password-123!'})
        self.assertEqual(new[0],200,new[1])
        self.assertEqual(self.call('POST','/auth/login',{'email':'alice@example.com','password':self.password})[0],401)

    def test_origin_rejects_invalid_ports_credentials_and_host_injection(self):
        from app.services.email_settings import origin
        for base in ('https://[','https://example.com:invalid','https://example.com:99999',
                'https://user:pass@example.com','https://example.com/path','https://example.com?x=1',
                'https://example.com#fragment','https://example.com\\evil','http://example.com'):
            with self.subTest(base=base), self.assertRaises(ValueError): origin(base,allow_local=True)
        self.assertEqual(origin('http://localhost:18080',allow_local=True),'http://localhost:18080')
        with self.assertRaises(ValueError): origin('http://localhost:18080')

    def test_worker_live_apply_requires_reviewed_campaign_ids(self):
        path=Path(__file__).resolve().parents[1]/'loyalty_tasks.py'
        result=subprocess.run([sys.executable,str(path),'--database-url','sqlite:///:memory:',
            'worker','--apply'],capture_output=True,text=True)
        self.assertEqual(result.returncode,2)
        self.assertIn('requires reviewed --campaign-id',result.stderr)
