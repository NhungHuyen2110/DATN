"""Deployed Backend -> AI -> graph/vector probe; all PG fixtures in restored DB.

This script refuses the serving database. Scratch sessions/briefs roll back in an
outer transaction; graph/Qdrant are read only and no profile refresh is called.
"""
import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
import secrets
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
from shared.atelier_rag_contract import GroundedDesignContext


async def call(cookie, body):
    messages, sent = [], False
    async def receive():
        nonlocal sent
        if sent: await asyncio.Future()
        sent = True
        return {'type': 'http.request', 'body': json.dumps(body).encode(), 'more_body': False}
    async def send(message): messages.append(message)
    path = '/atelier/rag-context'
    await app({'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'POST',
        'path': path, 'raw_path': path.encode(), 'root_path': '', 'scheme': 'http', 'query_string': b'',
        'headers': [(b'content-type', b'application/json'), (b'cookie', ('lumiere_session=' + cookie).encode())],
        'client': ('127.0.0.1', 1234), 'server': ('test', 80)}, receive, send)
    status = next(m['status'] for m in messages if m['type'] == 'http.response.start')
    return status, json.loads(b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body'))


def main():
    assert os.environ['POSTGRES_DB'] == 'atelier32a_restore_20261201', 'Restored scratch database only'
    checks, example = [], None
    with engine.connect() as connection:
        outer = connection.begin()
        try:
            with Session(bind=connection, join_transaction_mode='create_savepoint') as db:
                profiles = list(db.scalars(select(PreferenceProfile).where(PreferenceProfile.user_id.is_not(None))))
                profile = max(profiles, key=lambda p: len([e for e in p.payload['evidence'] if 'product_id' in e]))
                user_id = profile.user_id
                cookie = secrets.token_urlsafe(32)
                db.add(UserSession(user_id=user_id, token_hash=hash_session_token(cookie),
                                   expires_at=datetime.now(timezone.utc) + timedelta(minutes=10)))
                db.commit()
                def override(): yield db
                app.dependency_overrides[get_db] = override

                def retrieve(form, **options):
                    previous = db.get(DesignIntent, user_id)
                    saved = write(db, user_id, cookie, IntentWrite(brief=form,
                        expected_revision=previous.revision if previous else 0, session_binding=binding(cookie)))
                    status, context = asyncio.run(call(cookie, {'expected_revision': saved['revision'],
                        'session_binding': binding(cookie), 'limit': 3, **options}))
                    assert status == 200, (status, context)
                    GroundedDesignContext.model_validate(context)
                    assert len(json.dumps(context, ensure_ascii=False).encode()) <= 48000
                    assert all(r['manufacturing_feasibility'] == 'not_assessed' for r in context['inspiration_references'])
                    text = json.dumps(context)
                    assert cookie not in text and 'graph_key' not in text and 'evidence_key' not in text
                    checks.append({'category': form['category'], 'mode': context['mode'], 'strategy': context['strategy'],
                        'returned': len(context['inspiration_references']), 'source_status': context['source_status'],
                        'evidence_kinds': sorted({e['kind'] for e in context['evidence']}),
                        'source_degradation_observed': any(s not in ('available', 'disabled', 'no_candidates') for s in context['source_status'].values()),
                        'business_revalidated': context['diagnostics']['business_revalidated']})
                    return context

                for category in ('1', '2', '4', '3'):
                    result = retrieve({'category': category}, mode='design_inspiration')
                    assert len(result['inspiration_references']) == 3
                    # Optional-source failures are part of the contract. Verify
                    # fallback without retrying until every source looks healthy.
                    if result['source_status']['semantic'] == 'available':
                        assert any(e['kind'] == 'semantic_reference' for e in result['evidence'])
                    if result['source_status']['catalog_graph'] == 'available':
                        assert any(e['kind'] == 'graph_path' for e in result['evidence'])
                    assert all(e['facts']['taxonomy_ids']['category'] == int(category) for e in result['verified_facts'])
                    if category == '1': example = result
                vector = retrieve({'category': '1'}, strategy='vector_only')
                assert vector['source_status']['catalog_graph'] == 'disabled'
                assert bool(vector['inspiration_references']) == (vector['source_status']['semantic'] in ('available', 'partial_evidence'))
                kg = retrieve({'category': '1'}, strategy='kg_only')
                assert kg['source_status']['semantic'] == 'disabled'
                if kg['source_status']['kg'] == 'available' or kg['source_status']['catalog_graph'] == 'available':
                    assert kg['inspiration_references']
                purchase = retrieve({'category': '1'}, mode='available_products')
                assert purchase['inspiration_references'] and all(r['available_for_purchase_under_brief'] for r in purchase['inspiration_references'])
                unsupported = {'category': '1', 'ring-width': '2', 'budget': '0', 'notes': 'PRIVATE PROBE TEXT'}
                inspiration = retrieve(unsupported)
                assert inspiration['inspiration_references'] and all('ring-width' in r['unknowns'] for r in inspiration['inspiration_references'])
                assert all('catalog_price_vs_budget' in r['differences'] for r in inspiration['inspiration_references'])
                abstain = retrieve(unsupported, mode='available_products')
                assert not abstain['inspiration_references'] and 'ring-width' in abstain['unknowns']
                assert 'PRIVATE PROBE TEXT' not in json.dumps(inspiration)
        finally:
            app.dependency_overrides.pop(get_db, None)
            outer.rollback()
    # Explicitly redact short-lived account binding, context hash and timestamps.
    example['session_binding'] = '0' * 64
    example['context_id'] = '0' * 64
    example['diagnostics']['issued_at_utc'] = 'REDACTED'
    example['diagnostics']['elapsed_seconds'] = 0
    print(json.dumps({'actual_backend_ai_qdrant_neo4j': True, 'checks': checks,
                      'degraded_checks': sum(c['source_degradation_observed'] for c in checks),
                      'scratch_fixtures_rolled_back': True, 'redacted_example': example}, ensure_ascii=False))


if __name__ == '__main__': main()
