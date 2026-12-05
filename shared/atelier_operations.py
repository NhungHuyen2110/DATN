"""Persistent operator configuration; no sessions, provider calls or quota resets."""
from datetime import datetime, timezone
import json
import hashlib
import hmac
import os
from pathlib import Path

from shared.atelier_dispatch import digest


def path():
    return Path(os.getenv('LUMIERE_ATELIER_OPERATIONS_CONFIG',
                          str(Path(__file__).with_name('.atelier-operations.json'))))


def selected():
    # An invalid/revoked installed configuration must never fall back to a demo.
    return path().exists() or path().is_symlink()


def configured(now=None):
    raw = path().read_bytes()
    if len(raw) > 32768:
        raise ValueError('Oversized operations configuration')
    value = json.loads(raw)
    now = now or datetime.now(timezone.utc)
    approved_at = datetime.fromisoformat(value['approved_at'])
    if (value['schema_version'] != 'atelier-operations-v1' or value['enabled'] is not True
            or value['approved'] is not True or value['revoked'] is not False
            or value['estimated_cost_risk_accepted'] is not True
            or not value['approved_by'].strip() or approved_at.utcoffset() is None
            or approved_at > now or len(value['evidence_sha256']) != 64
            or set(value['providers']) != {'groq', 'cloudflare'}):
        raise ValueError('Operator-approved operations configuration required')
    return value


def scope(value):
    return {'schema_version': 'atelier-operations-v1', 'policy_sha256': digest(value)}


def authorized_invocation(body):
    """Caller verifies the HMAC first; Business claim rechecks owner and ledger."""
    if not body.get('operations'):
        return False
    try:
        value = configured()
        bindings = value['credential_bindings'][body['provider']]
        expected = {'GROQ_API_KEY'} if body['provider'] == 'groq' else {'CLOUDFLARE_ACCOUNT_ID', 'CLOUDFLARE_API_TOKEN'}
        return (body['operations'] == scope(value) and type(body.get('user_id')) is int
                and body['user_id'] > 0 and body.get('provider') in value['providers']
                and set(bindings) == expected and all(os.getenv(key) and hmac.compare_digest(
                    hashlib.sha256(os.environ[key].encode()).hexdigest(), fingerprint)
                    for key, fingerprint in bindings.items()))
    except (ValueError, KeyError, TypeError, OSError):
        return False
