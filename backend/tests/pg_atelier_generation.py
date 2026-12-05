"""One actual local-LLM proposal in restored PG, with rollback; no serving fixtures."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
import secrets
import time
from contextlib import ExitStack
from unittest.mock import patch
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.database import engine, get_db
from app.main import app
from app.models import UserSession
from app.models.personalization import PreferenceProfile
from app.models.design_intent import DesignIntent
from app.services.design_intent import binding, write
from app.schemas.design_brief import IntentWrite
from app.routers.auth import hash_session_token
from shared.atelier_generation_contract import DesignProposal
from app.services import atelier_generation as service


async def call(cookie, body):
    messages, sent = [], False
    async def receive():
        nonlocal sent
        if sent: await asyncio.Future()
        sent = True
        return {'type': 'http.request', 'body': json.dumps(body).encode(), 'more_body': False}
    async def send(message): messages.append(message)
    path = '/atelier/design-proposals'
    await app({'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'POST',
        'path': path, 'raw_path': path.encode(), 'root_path': '', 'scheme': 'http', 'query_string': b'',
        'headers': [(b'content-type', b'application/json'), (b'cookie', ('lumiere_session=' + cookie).encode())],
        'client': ('127.0.0.1', 1234), 'server': ('test', 80)}, receive, send)
    status = next(m['status'] for m in messages if m['type'] == 'http.response.start')
    return status, json.loads(b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body'))


def main():
    assert os.environ['POSTGRES_DB'] == 'atelier32a_restore_20261201', 'Restored scratch only'
    category = os.environ.get('ATELIER_PROBE_CATEGORY', '1')
    assert category in {'1', '2', '3', '4'}
    form = {'category': category, 'material': '1', 'gemstone': '1'}
    form.update({'1': {'ring-size-1': '14', 'notes': 'PRIVATE_PROBE_NOT_SENT'},
                 '2': {'necklace-length': 'custom', 'necklace-length-custom': '42.5'},
                 '3': {'earring-lock': 'Móc'}, '4': {'wrist-size': '15'}}[category])
    start = time.monotonic()
    with engine.connect() as connection:
        outer = connection.begin()
        try:
            with Session(bind=connection, join_transaction_mode='create_savepoint') as db:
                profiles = list(db.scalars(select(PreferenceProfile).where(PreferenceProfile.user_id.is_not(None))))
                profile = max(profiles, key=lambda p: len([e for e in p.payload['evidence'] if 'product_id' in e]))
                cookie = secrets.token_urlsafe(32)
                db.add(UserSession(user_id=profile.user_id, token_hash=hash_session_token(cookie),
                                   expires_at=datetime.now(timezone.utc) + timedelta(minutes=10))); db.commit()
                old = db.get(DesignIntent, profile.user_id)
                saved = write(db, profile.user_id, cookie, IntentWrite(brief=form, expected_revision=old.revision if old else 0,
                              session_binding=binding(cookie)))
                def override(): yield db
                app.dependency_overrides[get_db] = override
                blocked = os.environ.get('ATELIER_EXPECT_BLOCKED') == '1'
                with ExitStack() as stack:
                    if blocked:
                        tracked = stack.enter_context(patch.object(service, 'ai_request', wraps=service.ai_request))
                        retrieval = stack.enter_context(patch.object(service.rag, 'retrieve', side_effect=AssertionError('Blocked request retrieved evidence')))
                    status, response = asyncio.run(call(cookie, {'expected_revision': saved['revision'],
                        'session_binding': binding(cookie), 'strategy': 'hybrid', 'variation': 0}))
                    if blocked:
                        assert status == 503 and 'design_name' not in response
                        assert [c.args[0] for c in tracked.call_args_list] == ['generation-status']
                        retrieval.assert_not_called()
                summary = {'category_id': int(category), 'http_status': status,
                    'ai_generation_route_invoked': not blocked,
                    'elapsed_seconds': round(time.monotonic() - start, 3), 'scratch_fixtures_rolled_back': True}
                if blocked:
                    summary.update(blocker_verified=True, retrieval_called=False, model_inference_called=False)
                if status == 200:
                    DesignProposal.model_validate(response)
                    assert response['generation']['llm_generated'] is True
                    assert response['material']['id'] == 1 and response['gemstone']['id'] == 1
                    assert response['category_id'] == int(category)
                    assert response['manufacturing_price']['amount_vnd'] is None and not response['image']['generated']
                    for field, value in form.items(): assert response['specifications']['customer_form'][field] == value
                    if category == '1':
                        assert response['private_requirements'][0]['value'] == form['notes']
                        # Do not publish the private fixture; exact preservation was checked above.
                        response['specifications']['customer_form']['notes'] = '[REDACTED]'
                        for item in response['private_requirements']: item['value'] = '[REDACTED]'
                    response['session_binding'] = '0' * 64; response['context_id'] = '0' * 64
                    summary.update(model=response['provider']['model'], output_tokens=response['generation']['output_tokens'],
                        reference_count=len(response['reference_products']), citation_count=len(response['evidence_citations']),
                        source_status=response['source_status'], redacted_proposal=response)
                else:
                    summary['error'] = response.get('detail', 'unknown')
                    assert 'design_name' not in response, 'No fake fallback proposal'
        finally:
            app.dependency_overrides.pop(get_db, None); outer.rollback()
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__': main()
