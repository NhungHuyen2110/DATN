"""Email-only fallback configuration for runtimes deployed without recreation.

Nonempty process settings take precedence. The private file survives container
restart, but operators must provision it again after an approved recreation.
Never load database settings or interpolate secrets from this file.
"""
import os
from pathlib import Path
from email.utils import formataddr
from urllib.parse import urlsplit

from dotenv import dotenv_values

KEYS = frozenset(('SMTP_HOST', 'SMTP_PORT', 'SMTP_USER', 'SMTP_PASSWORD',
    'SMTP_FROM', 'SMTP_FROM_NAME', 'PASSWORD_RESET_BASE_URL',
    'PASSWORD_RESET_DEMO_MODE', 'MARKETING_EMAIL_ENABLED', 'MARKETING_PUBLIC_BASE_URL'))


def setting(key, default=''):
    if key not in KEYS:
        raise ValueError('Unsupported email setting')
    value = os.getenv(key)
    if value is not None and value.strip():
        return value
    path = Path(os.getenv('SMTP_CONFIG_FILE', '/srv/backend/.smtp.env'))
    if path.is_file():
        value = dotenv_values(path, interpolate=False).get(key)
        if value is not None and value.strip():
            return value
    return default


def sender():
    address = setting('SMTP_FROM').strip() or setting('SMTP_USER').strip()
    name = setting('SMTP_FROM_NAME', 'LUMIÈRE Fine Jewelry').strip()
    if not address or any(c in address + name for c in '\r\n'):
        raise RuntimeError('Configure SMTP_FROM')
    # Preserve an explicitly configured display name.
    return address if '<' in address else formataddr((name, address))


def origin(value, *, allow_local=False):
    """Validate a configured origin, never a request Host header."""
    try:
        parsed = urlsplit(value)
        port = parsed.port  # Reject malformed/out-of-range ports too.
        if (not parsed.hostname or parsed.path or parsed.query or parsed.fragment
                or parsed.username or parsed.password or any(c.isspace() for c in value)
                or '\\' in value or '%' in parsed.netloc or '?' in value or '#' in value):
            raise ValueError
        if parsed.scheme != 'https' and not (allow_local and parsed.scheme == 'http'
                and parsed.hostname in {'localhost', '127.0.0.1', '::1'}):
            raise ValueError
    except ValueError:
        raise ValueError('Configure a trusted email origin') from None
    return value
