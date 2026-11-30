"""Shared authenticated STARTTLS transport; never log credentials or links."""
import smtplib
import ssl
from app.services.email_settings import setting


def configured():
    return all(setting(k).strip() for k in ('SMTP_HOST', 'SMTP_USER', 'SMTP_PASSWORD')) and bool(
        setting('SMTP_FROM').strip() or setting('SMTP_USER').strip())


def send(message):
    if not configured():
        raise RuntimeError('SMTP unavailable')
    with smtplib.SMTP(setting('SMTP_HOST').strip(), int(setting('SMTP_PORT', '587')), timeout=10) as client:
        client.starttls(context=ssl.create_default_context())
        client.login(setting('SMTP_USER').strip(), setting('SMTP_PASSWORD'))
        refused = client.send_message(message)
        if refused:
            raise smtplib.SMTPRecipientsRefused(refused)
