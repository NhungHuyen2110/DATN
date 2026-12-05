"""Authenticated Business-owned invocation tickets; no database/provider access."""
import hashlib
import hmac
import json
import os
import time
from uuid import UUID

VERSION = 'atelier-persistent-v1'
MODEL = 'openai/gpt-oss-120b'
IMAGE_MODEL = '@cf/black-forest-labs/flux-1-schnell'
METRICS = ('input_tokens', 'output_tokens', 'total_tokens', 'reasoning_tokens', 'neurons')


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def secret():
    value = os.getenv('LUMIERE_ATELIER_DISPATCH_SECRET', '')
    if len(value) < 32:
        raise ValueError('Persistent dispatch is not configured')
    return value


def sign(payload):
    return hmac.new(secret().encode(), canonical(payload).encode(), hashlib.sha256).hexdigest()


def ticket(run_id, usage_id, user_id, input_sha256, request_sha256, expires, *, provider='groq', model=MODEL, acceptance=None, operations=None):
    if (provider, model) not in (('groq', MODEL), ('cloudflare', IMAGE_MODEL)):
        raise ValueError('Invalid invocation identity')
    value = dict(version=VERSION, run_id=str(run_id), usage_id=str(usage_id), user_id=user_id,
                 provider=provider, model=model, input_sha256=input_sha256,
                 request_sha256=request_sha256, expires=int(expires))
    if acceptance is not None:
        value['acceptance'] = acceptance
    if operations is not None:
        value['operations'] = operations
    return {'invocation': value, 'signature': sign(value)}


def verify(value, *, expiry=True):
    body = value['invocation']
    expected = {'version','run_id','usage_id','user_id','provider','model','input_sha256','request_sha256','expires'}
    if (set(body) not in (expected, expected | {'acceptance'}, expected | {'operations'}) or body['version'] != VERSION or
            (body['provider'], body['model']) not in (('groq', MODEL), ('cloudflare', IMAGE_MODEL))):
        raise ValueError('Invalid invocation identity')
    if not hmac.compare_digest(sign(body), value.get('signature', '')):
        raise ValueError('Invalid invocation authentication')
    UUID(body['run_id']); UUID(body['usage_id'])
    if type(body['user_id']) is not int or type(body['expires']) is not int or (expiry and body['expires'] < time.time()):
        raise ValueError('Expired invocation')
    return body


def authenticate_callback(authorization):
    return hmac.compare_digest((authorization or '').encode(), ('Bearer ' + secret()).encode())
