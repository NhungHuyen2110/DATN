"""Actual deployed Backend -> AI -> Qdrant/Neo4j using restored PG, rollback all fixtures."""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
import secrets
import sys
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.core.database import engine, get_db
from app.main import app
from app.models import UserSession, Product
from app.models.personalization import PreferenceProfile
from app.services.design_intent import binding, write
from app.schemas.design_brief import IntentWrite
from app.routers.auth import hash_session_token


async def call(cookie, body):
    messages = []; sent = False
    async def receive():
        nonlocal sent
        if sent: await asyncio.Future()
        sent = True
        return {'type': 'http.request', 'body': json.dumps(body).encode(), 'more_body': False}
    async def send(message): messages.append(message)
    await app({'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'POST',
        'path': '/atelier/recommendations', 'raw_path': b'/atelier/recommendations', 'root_path': '',
        'scheme': 'http', 'query_string': b'', 'headers': [(b'content-type', b'application/json'),
        (b'cookie', ('lumiere_session=' + cookie).encode())], 'client': ('127.0.0.1', 1234), 'server': ('test', 80)}, receive, send)
    status = next(m['status'] for m in messages if m['type'] == 'http.response.start')
    raw = b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body')
    return status, json.loads(raw)


def main():
    assert os.environ['POSTGRES_DB'] == 'atelier32a_restore_20261201', 'Restored scratch database only'
    with engine.connect() as connection:
        outer = connection.begin()
        try:
            with Session(bind=connection, join_transaction_mode='create_savepoint') as db:
                profiles = list(db.scalars(select(PreferenceProfile).where(PreferenceProfile.user_id.is_not(None))))
                profile = max(profiles, key=lambda p: len([e for e in p.payload['evidence'] if 'product_id' in e]))
                anchor = next(e for e in profile.payload['evidence'] if 'product_id' in e)
                product = db.get(Product, anchor['product_id'])
                cookie = secrets.token_urlsafe(32)
                db.add(UserSession(user_id=profile.user_id, token_hash=hash_session_token(cookie), expires_at=datetime.now(timezone.utc) + timedelta(minutes=10)))
                db.commit()
                from app.models.design_intent import DesignIntent
                previous = db.get(DesignIntent, profile.user_id)
                saved = write(db, profile.user_id, cookie, IntentWrite(brief={'category': str(product.category_id)},
                              expected_revision=previous.revision if previous else 0, session_binding=binding(cookie)))
                def override(): yield db
                app.dependency_overrides[get_db] = override
                status, result = asyncio.run(call(cookie, {'expected_revision': saved['revision'], 'session_binding': binding(cookie)}))
                assert status == 200, 'Actual Backend recommendation request failed'
                assert 3 <= result['returned'] <= 5 and result['business_revalidated'] and not result['constraints_relaxed']
                assert result['component_status']['semantic'] == 'available'
                assert result['component_status']['kg'] == 'available'
                assert all(row['product']['stock'] > 0 and row['product']['is_visible'] and 0 <= row['score'] <= 1 for row in result['items'])
                assert all(row['evidence_paths'] for row in result['items'])
                assert all(not ({p['token'] for p in row['evidence_paths']} & {e['token'] for e in row['behavioral_evidence']}) for row in result['items'])
                print(json.dumps({'actual_backend_ai_qdrant_neo4j': True, 'returned': result['returned'],
                    'component_status': result['component_status'], 'effective_weights': result['items'][0]['effective_weights'],
                    'business_revalidated': True, 'shared_evidence_not_counted_twice': True, 'scratch_fixtures_rolled_back': True}))
        finally:
            app.dependency_overrides.pop(get_db, None)
            outer.rollback()


if __name__ == '__main__': main()
