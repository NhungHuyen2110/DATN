"""Targeted approval tests; synthetic server configuration only, no I/O."""
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend/tests'),str(ROOT/'backend'),str(ROOT/'AI'),str(ROOT)]
os.environ.update(LUMIERE_LOAD_DOTENV='false',POSTGRES_DB='unused_synthetic',POSTGRES_PASSWORD='unused')
from pg_atelier_admission import policy, admission
from pg_atelier_flux_storage import image_policy
from app.services.atelier_policy import check_approval
from fastapi import HTTPException


def configuration(p):
    prefix='LUMIERE_ATELIER_'+p.provider.upper()
    name='LUMIERE_ATELIER_IMAGE_ADMISSION_POLICY' if p.provider=='cloudflare' else 'LUMIERE_ATELIER_ADMISSION_POLICY'
    return {'LUMIERE_ATELIER_PERSISTENCE_ENABLED':'true',
            'LUMIERE_ATELIER_PERSISTENT_GENERATION_ENABLED':'true',
            'LUMIERE_ATELIER_IMAGE_GENERATION_ENABLED':'true',name:p.model_dump_json(),
            prefix+'_ALLOCATION_ID':p.allocation_id,prefix+'_EVIDENCE_SHA256':p.evidence_sha256,
            prefix+'_POLICY_REVOKED':'false'}


class PolicyReadinessUnit(unittest.TestCase):
    def setUp(self): self.now=datetime.now(timezone.utc)

    def test_required_approval_identity_evidence_account_and_windows(self):
        for fn in (policy,image_policy):
            p=fn()
            for key in ('approved_by','approved_at','valid_until','evidence_ref','evidence_sha256','allocation_id',
                        'provider','model','short_window_seconds','short_window_budget','long_window_seconds','long_window_budget'):
                values=p.model_dump();values.pop(key)
                with self.subTest(provider=p.provider,key=key),self.assertRaises(ValueError):type(p).model_validate(values)

    def test_strict_types_blank_controls_unknown_fields(self):
        for fn in (policy,image_policy):
            for changes in ({'approved':1},{'approved_by':' '},{'approved_by':' operator '},{'evidence_ref':'line\nbreak'},
                            {'evidence_sha256':'no-digest'},{'allocation_id':'account secret spaces'},
                            {'valid_until':self.now.replace(tzinfo=None)},{'approved_at':self.now.replace(tzinfo=None)},
                            {'bound_evidence':' '},{'unexpected':True},{'short_window_seconds':1},{'long_window_seconds':60}):
                with self.subTest(changes=changes),self.assertRaises(ValueError):fn(**changes)

    def test_validity_exact_start_inclusive_end_exclusive_timezone(self):
        for fn in (policy,image_policy):
            p=fn(approved_at=self.now,valid_until=self.now+timedelta(seconds=30))
            with patch.dict(os.environ,configuration(p)):
                check_approval(p,self.now)
                check_approval(p,self.now.astimezone(timezone(timedelta(hours=7))))
                for when in (self.now-timedelta(microseconds=1),p.valid_until,p.valid_until+timedelta(seconds=1)):
                    with self.assertRaises(HTTPException):check_approval(p,when)

    def test_invalid_interval_future_expired_and_revoked_fail_closed(self):
        for fn in (policy,image_policy):
            with self.assertRaises(ValueError):fn(approved_at=self.now,valid_until=self.now)
            for p in (fn(approved_at=self.now+timedelta(days=1)),fn(valid_until=self.now-timedelta(seconds=1))):
                with patch.dict(os.environ,configuration(p)),self.assertRaises(HTTPException):
                    admission.load_provider_policy(p.provider)
            p=fn();env=configuration(p);env['LUMIERE_ATELIER_'+p.provider.upper()+'_POLICY_REVOKED']='true'
            with patch.dict(os.environ,env),self.assertRaises(HTTPException):admission.load_provider_policy(p.provider)

    def test_provider_model_account_and_evidence_mismatch(self):
        for fn in (policy,image_policy):
            for key,value in (('provider','wrong'),('model','other-model')):
                with self.assertRaises(ValueError):fn(**{key:value})
            p=fn()
            for suffix,value in (('_ALLOCATION_ID','other-account'),('_EVIDENCE_SHA256','c'*64),('_POLICY_REVOKED','False')):
                env=configuration(p);env['LUMIERE_ATELIER_'+p.provider.upper()+suffix]=value
                with patch.dict(os.environ,env),self.assertRaises(HTTPException):admission.load_provider_policy(p.provider)

    def test_fingerprint_includes_all_approval_and_window_fields(self):
        for fn in (policy,image_policy):
            p=fn();base=admission.policy_fingerprint(p)
            for key,value in (('approved_by','OTHER TEST OPERATOR'),('approved_at',self.now-timedelta(days=1)),
                              ('valid_until',self.now+timedelta(days=1)),('evidence_ref','synthetic://other'),
                              ('evidence_sha256','c'*64),('allocation_id','OTHER_TEST_ACCOUNT'),('version','CHANGED')):
                self.assertNotEqual(base,admission.policy_fingerprint(fn(**{key:value})),key)
            values=p.model_dump();values['short_window_budget']['calls']+=1
            self.assertNotEqual(base,admission.policy_fingerprint(type(p).model_validate(values)))

    def test_missing_configuration_disabled_flags_and_malformed_policy(self):
        for fn in (policy,image_policy):
            p=fn();env=configuration(p)
            for flag in ('LUMIERE_ATELIER_PERSISTENT_GENERATION_ENABLED',):
                with patch.dict(os.environ,{**env,flag:'false'}),self.assertRaises(HTTPException):admission.load_provider_policy(p.provider)
            for key in ('_ALLOCATION_ID','_EVIDENCE_SHA256'):
                with patch.dict(os.environ,env):
                    os.environ.pop('LUMIERE_ATELIER_'+p.provider.upper()+key,None)
                    with self.assertRaises(HTTPException):admission.load_provider_policy(p.provider)
            policy_key='LUMIERE_ATELIER_IMAGE_ADMISSION_POLICY' if p.provider=='cloudflare' else 'LUMIERE_ATELIER_ADMISSION_POLICY'
            for raw in ('{}','null','{bad'):
                with patch.dict(os.environ,{**env,policy_key:raw}),self.assertRaises(HTTPException):admission.load_provider_policy(p.provider)


if __name__=='__main__':unittest.main(verbosity=2)
