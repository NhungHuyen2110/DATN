"""Offline versioned approval/allocation contracts, synthetic values only."""
import json,os,unittest
from unittest.mock import patch
from test_atelier_local_acceptance import campaign,CampaignSafety
from shared.atelier_local_campaign import Campaign,CASES,PREFIX
from shared.atelier_dispatch import digest
from app.schemas.design_brief import normalize
from app.services import atelier_local_acceptance as local,atelier_admission as admission


def browser_campaign(**changes):
    briefs=[]
    for i,form in enumerate(CASES):
        document={k:v for k,v in normalize({**form,'notes':'SYNTHETIC operator-specific text '+str(i)}).items() if k!='ignored_fields'}
        briefs.append({'intent':document,'intent_sha256':digest(document),'prepared_revision':i+1,'reference_product_id':None})
    values=campaign(owner_id=13).model_dump(mode='json')
    values.update(protocol_version='local-browser-acceptance-v3',browser_briefs=briefs,case_pack_sha256=digest(briefs),browser_allocation={
        'historical_groq_calls':5,'historical_groq_tokens':5303,'historical_flux_calls':5,'historical_flux_holds':300,
        'cumulative_groq_calls':9,'cumulative_groq_tokens':29303,'cumulative_flux_calls':10,'cumulative_flux_neurons':600})
    values.update(changes)
    return Campaign.model_validate_json(json.dumps(values))


class BrowserContract(unittest.TestCase):
    def test_legacy_approved_scope_digest_stays_byte_contract_compatible(self):
        old=campaign();values=old.model_dump(mode='json');values.pop('browser_briefs');values.pop('browser_allocation')
        self.assertEqual(old.scope()['policy_sha256'],digest(values))

    def test_browser_requires_exact_owner_order_four_briefs_and_fixed_new_allowance(self):
        c=browser_campaign()
        for changes in ({'owner_id':1},{'browser_briefs':None},{'browser_allocation':None},{'max_groq_posts':5},{'max_flux_posts':6},{'metadata_gets':1},{'approved':False},{'risk_acknowledged':False}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):browser_campaign(**changes)
        values=c.model_dump(mode='json');values['browser_briefs'].reverse()
        with self.assertRaises(ValueError):Campaign.model_validate_json(json.dumps(values))

    def test_normalized_brief_fingerprint_and_scope_are_bound(self):
        c=browser_campaign();values=c.model_dump(mode='json');values['browser_briefs'][0]['intent']['form']['notes']='Changed'
        with self.assertRaises(ValueError):Campaign.model_validate_json(json.dumps(values))
        values['browser_briefs'][0]['intent_sha256']=digest(values['browser_briefs'][0]['intent'])
        values['case_pack_sha256']=digest(values['browser_briefs'])
        self.assertNotEqual(Campaign.model_validate_json(json.dumps(values)).scope(),c.scope())

    def test_additive_cumulative_allocation_never_replaces_campaign_allowance(self):
        c=browser_campaign()
        self.assertEqual((c.max_groq_posts,c.max_flux_posts),(4,5))
        for field in ('cumulative_groq_calls','cumulative_groq_tokens','cumulative_flux_calls','cumulative_flux_neurons'):
            values=c.model_dump(mode='json');values['browser_allocation'][field]+=1
            with self.subTest(field=field),self.assertRaises(ValueError):Campaign.model_validate_json(json.dumps(values))

    def test_local_cumulative_policies_stay_invalid_as_production_bounds(self):
        fixture=CampaignSafety();fixture.setUp()
        try:
            c=browser_campaign();os.environ.update({PREFIX+'POLICY':c.model_dump_json(),PREFIX+'SHA256':c.scope()['policy_sha256']})
            p=local.provider_policy('groq',owner_id=13,cookie='synthetic-cookie')
            q=local.provider_policy('cloudflare',owner_id=13,cookie='synthetic-cookie')
            self.assertEqual((p.global_budget.calls,p.global_budget.tokens),(9,29303))
            self.assertEqual((q.short_window_budget.calls,int(q.long_window_budget.neurons)),(10,600))
            for cls,value in ((admission.Policy,p),(admission.ImagePolicy,q)):
                with self.assertRaises(ValueError):cls.model_validate_json(value.model_dump_json())
        finally:fixture.doCleanups()
