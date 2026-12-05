"""Offline approval/controller safety. No serving DB or external requests."""
from datetime import datetime,timedelta,timezone
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend'),str(ROOT/'AI'),str(ROOT)]
os.environ.update(LUMIERE_LOAD_DOTENV='false',POSTGRES_DB='unused',POSTGRES_PASSWORD='unused')
from shared.atelier_local_campaign import Campaign,PREFIX,configured,authorized_invocation,session_hash,CASES
from shared.atelier_dispatch import ticket,verify
from app.services import atelier_local_acceptance as local,atelier_admission as admission
from backend.scripts import run_atelier_local_acceptance as controller


def campaign(**changes):
    now=datetime.now(timezone.utc)
    values=dict(approved=True,campaign_id='local-ai-'+'a'*32,approved_by='SYNTHETIC OPERATOR',
        approved_at=now-timedelta(seconds=1),valid_until=now+timedelta(seconds=3599),owner_id=1,
        expected_database='synthetic_test',expected_database_role='synthetic_role',
        session_token_sha256=session_hash('synthetic-cookie'),groq_credential_sha256=session_hash('synthetic-groq'),
        cloudflare_account_sha256=session_hash('a'*32),cloudflare_credential_sha256=session_hash('synthetic-flux'),
        evidence_ref='synthetic://local-fixture',evidence_sha256='b'*64,groq_allocation_id='SYNTHETIC_GROQ',
        cloudflare_allocation_id='SYNTHETIC_CF',risk_acknowledged=True,production_bounds_verified=False)
    values.update(changes)
    return Campaign(**values)


class CampaignSafety(unittest.TestCase):
    def setUp(self):
        self.c=campaign()
        self.env={PREFIX+'ENABLED':'true',PREFIX+'REVOKED':'false',PREFIX+'POLICY':self.c.model_dump_json(),
            PREFIX+'SHA256':self.c.scope()['policy_sha256'],'GROQ_API_KEY':'synthetic-groq',
            'CLOUDFLARE_ACCOUNT_ID':'a'*32,'CLOUDFLARE_API_TOKEN':'synthetic-flux',
            'LUMIERE_ATELIER_GROQ_ALLOCATION_ID':'SYNTHETIC_GROQ','LUMIERE_ATELIER_CLOUDFLARE_ALLOCATION_ID':'SYNTHETIC_CF',
            'LUMIERE_ATELIER_GROQ_EVIDENCE_SHA256':'b'*64,'LUMIERE_ATELIER_CLOUDFLARE_EVIDENCE_SHA256':'b'*64,
            'LUMIERE_ATELIER_PERSISTENCE_ENABLED':'true',
            'LUMIERE_ATELIER_PERSISTENT_GENERATION_ENABLED':'false','LUMIERE_ATELIER_IMAGE_GENERATION_ENABLED':'false',
            'LUMIERE_ATELIER_PERSISTENT_DISPATCH_ENABLED':'false','LUMIERE_ATELIER_DISPATCH_SECRET':'SYNTHETIC-SECRET-FOR-OFFLINE-TEST-ONLY'}
        env=patch.dict(os.environ,self.env,clear=True);env.start();self.addCleanup(env.stop)

    def test_exact_caps_and_risk_scope_cannot_be_relaxed(self):
        for changes in ({'max_groq_posts':5},{'max_flux_posts':6},{'metadata_gets':1},{'concurrency':2},
                {'risk_acknowledged':False},{'approved':False},{'production_bounds_verified':True},
                {'per_design_image_attempts':4},{'owner_lifetime_image_attempts':13},
                {'valid_until':self.c.approved_at+timedelta(seconds=3601)}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):campaign(**changes)

    def test_expiry_clock_fingerprint_revocation_missing_policy_fail_closed(self):
        for env in ({PREFIX+'ENABLED':'false'},{PREFIX+'REVOKED':'true'},
                    {PREFIX+'SHA256':'c'*64},{PREFIX+'POLICY':'{}'}):
            with patch.dict(os.environ,env),self.assertRaises((ValueError,KeyError)):configured()
        for when in (self.c.approved_at-timedelta(seconds=1),self.c.valid_until):
            with self.assertRaises(ValueError):configured(when)

    def test_local_policy_is_not_installable_as_production_bound(self):
        for provider,cls in (('groq',admission.Policy),('cloudflare',admission.ImagePolicy)):
            p=local.provider_policy(provider,owner_id=1,cookie='synthetic-cookie')
            self.assertFalse(p.atelier_allocation_with_external_headroom)
            self.assertIn('local_',p.bound_method)
            with self.assertRaises(ValueError):cls.model_validate_json(p.model_dump_json())
        for fn in (admission.load_policy,admission.load_image_policy):
            with self.assertRaises(Exception):fn()

    def test_provider_credential_owner_and_approval_bind_signed_invocation(self):
        from uuid import uuid4
        signed=ticket(uuid4(),uuid4(),1,'a'*64,'b'*64,self.c.valid_until.timestamp(),acceptance=self.c.scope())
        self.assertTrue(authorized_invocation(verify(signed)))
        with patch.dict(os.environ,{'GROQ_API_KEY':'another-key'}):self.assertFalse(authorized_invocation(verify(signed)))
        signed['invocation']['user_id']=2
        with self.assertRaises(ValueError):verify(signed)

    def test_directory_fsync_latch_and_scope_never_reset(self):
        from shared.atelier_acceptance import PipelineLatch
        with tempfile.TemporaryDirectory() as root:
            os.chmod(root,0o700);path=Path(root)/self.c.campaign_id;path.mkdir(mode=0o700)
            controller.write_once(path/'scope.json',self.c.scope());controller.verify_directory(path,self.c)
            latch=PipelineLatch(path/'campaign.pending');latch.begin()
            with self.assertRaises(ValueError):controller.verify_directory(path,self.c)
            with self.assertRaises(RuntimeError):PipelineLatch(path/'campaign.pending').begin()
            latch.complete();controller.write_once(path/'CLOSED',{'reason':'SYNTHETIC STOP'})
            with self.assertRaises(ValueError):controller.verify_directory(path,self.c)
            with self.assertRaises(FileExistsError):controller.write_once(path/'scope.json',self.c.scope())

    def test_symlink_and_historical_namespace_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            os.chmod(root,0o700);path=Path(root)/'atelier-acceptance';path.mkdir(mode=0o700)
            with patch.dict(os.environ,{PREFIX+'ROOT':str(path)}),self.assertRaises(ValueError):controller.directory(self.c)

    def test_schema_mode_does_not_import_database_or_make_network_calls(self):
        import socket
        with patch.object(socket.socket,'connect',side_effect=AssertionError('NETWORK_FORBIDDEN')),patch('builtins.print') as output:
            controller.main(['--schema'])
        schema=json.loads(output.call_args.args[0]);self.assertIn('approved_by',schema['required'])
        self.assertIn('session_token_sha256',schema['required'])

    def test_case_taxonomy_and_plain_ring_contract(self):
        self.assertEqual([int(c['category']) for c in CASES],[1,2,3,4])
        self.assertEqual(local.normalized_case(0)['stone_policy'],'without_stones')
        self.assertEqual(CASES[1]['color'],'red');self.assertEqual(CASES[2]['earring-symmetry'],'symmetric')

    def test_persistent_internal_transport_no_proxy_redirect_or_replay(self):
        from unittest.mock import MagicMock
        from app.services import atelier_generation as generation
        for status in (200,302,429,500):
            session=MagicMock();session.__enter__.return_value=session
            response=session.post.return_value.__enter__.return_value
            response.status_code=status;response.iter_content.return_value=[b'{"synthetic":true}']
            with patch.dict(os.environ,{'LUMIERE_AI_DIAGNOSTICS_TOKEN':'synthetic-token'}),patch.object(generation.requests,'Session',return_value=session):
                if status==200:self.assertEqual(generation.ai_request('persistent-generate',{'synthetic':'fixture'}),{'synthetic':True})
                else:
                    with self.assertRaises(Exception):generation.ai_request('persistent-generate',{'synthetic':'fixture'})
            self.assertFalse(session.trust_env);self.assertEqual(session.post.call_count,1)
            self.assertFalse(session.post.call_args.kwargs['allow_redirects'])

    def test_internal_campaign_readiness_is_private_and_checks_credential_scope(self):
        import atelier_persistence as ai
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        app=FastAPI();app.include_router(ai.router)
        with patch.dict(os.environ,{'LUMIERE_AI_DIAGNOSTICS_TOKEN':'synthetic-diag'}),TestClient(app) as client:
            url='/internal/atelier/local-acceptance-status'
            self.assertNotIn(url,app.openapi()['paths']);self.assertEqual(client.get(url).status_code,404)
            headers={'Authorization':'Bearer synthetic-diag'}
            reply=client.get(url,headers=headers);self.assertEqual(reply.status_code,200,reply.text)
            self.assertEqual(reply.json()['scope'],self.c.scope());self.assertEqual(reply.headers['cache-control'],'no-store, private')
            with patch.dict(os.environ,{'CLOUDFLARE_API_TOKEN':'another-key'}):self.assertEqual(client.get(url,headers=headers).status_code,503)

    def test_campaign_preflight_requires_approved_recovery_before_any_io(self):
        for env in ({'LUMIERE_ATELIER_RECOVERY_ENABLED':'false'},
                {'LUMIERE_ATELIER_RECOVERY_ENABLED':'true','LUMIERE_ATELIER_RECOVERY_INTERVAL_SECONDS':'31'},
                {'LUMIERE_ATELIER_RECOVERY_ENABLED':'true','LUMIERE_ATELIER_RECOVERY_INTERVAL_SECONDS':'30',
                 'LUMIERE_ATELIER_PERSISTENT_GENERATION_ENABLED':'true'}):
            with patch.dict(os.environ,env),self.assertRaises(ValueError):controller.preflight(self.c,'synthetic-cookie',None)


if __name__=='__main__':unittest.main(verbosity=2)
