"""Local reset acceptance: isolated SQLite fixtures, mock SMTP, no live accounts."""
from datetime import datetime, timedelta, timezone
import os
import smtplib
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from sqlalchemy.orm import Session
from test_auth_profile import ProfileTests


class LocalPasswordResetTests(ProfileTests):
    def test_local_smtp_lifecycle_without_marketing_consent(self):
        from app.routers.password_reset import PasswordResetToken, _token_hash
        config = {
            'SMTP_HOST': 'smtp.gmail.com', 'SMTP_PORT': '587',
            'SMTP_USER': 'fixture@example.com', 'SMTP_PASSWORD': 'mock-only',
            'SMTP_FROM': 'fixture@example.com', 'PASSWORD_RESET_DEMO_MODE': 'false',
            'PASSWORD_RESET_BASE_URL': 'http://localhost:18080',
            'MARKETING_EMAIL_ENABLED': 'false',
        }
        client = MagicMock()
        client.send_message.return_value = {}
        with Session(self.engine) as db:
            self.assertFalse(db.get(self.User, 1).marketing_opt_in)
        with patch.dict(os.environ, config), patch('smtplib.SMTP') as smtp:
            smtp.return_value.__enter__.return_value = client
            known = self.call('POST', '/auth/forgot-password', {'email': 'alice@example.com'})
            unknown = self.call('POST', '/auth/forgot-password', {'email': 'absent@example.com'})
            self.assertEqual(known[:2], unknown[:2])
            self.assertEqual(known[0], 200)
            self.assertNotIn('token', known[1])
            smtp.assert_called_once_with('smtp.gmail.com', 587, timeout=10)
            client.login.assert_called_once_with('fixture@example.com', 'mock-only')
            client.send_message.assert_called_once()
            self.assertTrue(client.starttls.call_args.kwargs['context'].check_hostname)
            message = client.send_message.call_args.args[0]
            link = next(line for line in message.get_content().splitlines() if line.startswith('http://'))
            parsed = urlsplit(link)
            self.assertEqual(parsed.netloc, 'localhost:18080')
            self.assertEqual(parsed.path, '/pages/reset-password.html')
            token = parse_qs(parsed.query)['token'][0]
        with Session(self.engine) as db:
            record = db.query(PasswordResetToken).one()
            self.assertEqual(record.token_hash, _token_hash(token))
            self.assertNotEqual(record.token_hash, token)
            remaining = (record.expires_at.replace(tzinfo=timezone.utc) - datetime.now(timezone.utc)).total_seconds()
            self.assertTrue(890 < remaining <= 900)
        body = {'token': token, 'new_password': 'New-password-123!'}
        self.assertEqual(self.call('POST', '/auth/reset-password', body)[0], 200)
        self.assertEqual(self.call('GET', '/auth/me')[0], 401)
        self.assertEqual(self.call('POST', '/auth/reset-password', body)[0], 400)
        self.assertEqual(self.call('POST', '/auth/login', {'email': 'alice@example.com', 'password': body['new_password']})[0], 200)
        self.assertEqual(self.call('POST', '/auth/login', {'email': 'alice@example.com', 'password': self.password})[0], 401)
        with Session(self.engine) as db, db.begin():
            db.add(PasswordResetToken(user_id=1, token_hash=_token_hash('e' * 43),
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=1)))
        self.assertEqual(self.call('POST', '/auth/reset-password', dict(body, token='e' * 43))[0], 400)

    def test_delivery_failure_keeps_same_public_response(self):
        with patch.dict(os.environ, {'PASSWORD_RESET_DEMO_MODE': 'false',
                'PASSWORD_RESET_BASE_URL': 'http://localhost:18080'}), patch(
                'app.routers.password_reset._send_email', side_effect=smtplib.SMTPException('fixture')):
            known = self.call('POST', '/auth/forgot-password', {'email': 'alice@example.com'})
            unknown = self.call('POST', '/auth/forgot-password', {'email': 'absent@example.com'})
            self.assertEqual(known[:2], unknown[:2])
            self.assertEqual(known[0], 200)
