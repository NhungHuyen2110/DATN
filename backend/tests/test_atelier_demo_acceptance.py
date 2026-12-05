"""Focused v4 admission contracts, no DB/provider access."""
import copy,json,unittest
from datetime import datetime,timezone
from types import SimpleNamespace as NS
from unittest.mock import patch
from uuid import uuid4
from fastapi import HTTPException
from test_atelier_local_acceptance import campaign,CampaignSafety
from shared.atelier_local_campaign import Campaign,DEMO_PROTOCOL,DEMO_SCOPE_SHA256,PREFIX
from shared.atelier_dispatch import digest
from app.schemas.design_brief import normalize
from app.services import atelier_demo_acceptance as demo,atelier_local_acceptance as local,atelier_browser_acceptance as browser
from shared.atelier_image_prompt import build

def policy(**changes):
    values=campaign(owner_id=13).model_dump(mode='json')
    values.update(protocol_version=DEMO_PROTOCOL,case_pack_sha256=DEMO_SCOPE_SHA256,max_groq_posts=2,max_flux_posts=4,
      demo_allocation=dict(historical_groq_calls=7,historical_groq_tokens=7534,historical_flux_calls=6,historical_flux_holds=360,
        cumulative_groq_calls=9,cumulative_groq_tokens=19534,cumulative_flux_calls=10,cumulative_flux_neurons=600))
    values.update(changes)
    return Campaign.model_validate_json(json.dumps(values))

def row(c,provider='groq',status='succeeded',state='response_received',settled=True):
    u=NS(id=uuid4(),user_id=13,provider=provider,invocation_state=state,reservation_settled_at=object() if settled else None,
      design_id=uuid4(),usage_details={'acceptance':{'scope':c.scope(),'step':0}})
    return u,NS(id=uuid4(),user_id=13,status=status)

class Memory:
    def __init__(self,objects):self.objects=objects
    def get(self,cls,ident,**kwargs):return self.objects.get((cls,ident))
    def scalar(self,*args):return None

class DemoContract(unittest.TestCase):
    def test_exact_remaining_caps_and_no_pack(self):
        c=policy();self.assertIsNone(c.browser_briefs);self.assertEqual((c.max_groq_posts,c.max_flux_posts),(2,4))
        for change in ({'owner_id':1},{'max_groq_posts':4},{'max_flux_posts':5},{'demo_allocation':None},{'browser_briefs':[]},{'case_pack_sha256':'b'*64}):
            with self.subTest(change=change),self.assertRaises(ValueError):policy(**change)

    def test_cumulative_allocation_cannot_replenish_history(self):
        c=policy();v=c.model_dump(mode='json');v['demo_allocation']['cumulative_flux_neurons']+=1
        with self.assertRaises(ValueError):Campaign.model_validate_json(json.dumps(v))
        self.assertFalse(c.production_bounds_verified)

    def test_provider_policies_use_remaining_not_full_original_budget(self):
        f=CampaignSafety();f.setUp()
        try:
            c=policy()
            with patch.dict(__import__('os').environ,{PREFIX+'POLICY':c.model_dump_json(),PREFIX+'SHA256':c.scope()['policy_sha256']}):
                p=local.provider_policy('groq',owner_id=13,cookie='synthetic-cookie');q=local.provider_policy('cloudflare',owner_id=13,cookie='synthetic-cookie')
            self.assertEqual((p.global_budget.calls,p.global_budget.tokens),(9,19534));self.assertEqual(int(q.global_budget.neurons),600)
        finally:f.doCleanups()

    def test_known_failed_call_is_consumed_but_not_automatically_retried(self):
        c=policy();rows=[row(c,status='failed')]
        self.assertEqual(demo.inspect_history(c,rows),{'groq':1,'cloudflare':0})
        self.assertEqual(rows[0][1].status,'failed')

    def test_pending_unknown_unsettled_and_overbound_fail_closed(self):
        c=policy()
        for kwargs in ({'status':'reserved','state':'not_attempted'},{'status':'unknown','state':'outcome_unknown'},{'settled':False}):
            with self.subTest(kwargs=kwargs),self.assertRaises(HTTPException):demo.inspect_history(c,[row(c,**kwargs)])
        u,r=row(c);u.usage_details['bound_exceeded']=True
        with self.assertRaises(HTTPException):demo.inspect_history(c,[(u,r)])

    def test_successful_estimated_image_holds_are_kept(self):
        c=policy();u,r=row(c,'cloudflare',settled=False)
        self.assertEqual(demo.inspect_history(c,[(u,r)])['cloudflare'],1);self.assertIsNone(u.reservation_settled_at)

    def test_foreign_owner_or_scope_rejected(self):
        c=policy()
        for field in ('owner','scope'):
            u,r=row(c)
            if field=='owner':r.user_id=14
            else:u.usage_details['acceptance']['scope']['owner_id']=14
            with self.assertRaises(HTTPException):demo.inspect_history(c,[(u,r)])

    def test_every_category_and_changed_brief_admitted_without_manual_token(self):
        c=policy();now=datetime.now(timezone.utc)
        for category in ('4','2','1','3'):
            intent={k:v for k,v in normalize({'category':category,'color':'blue','material':'5','gemstone':'1'}).items() if k!='ignored_fields'}
            current=NS(document=intent,revision=10,reference_product_id=None)
            db=Memory({(demo.DesignIntent,13):current})
            requirements={'intent':intent,'intent_revision':10,'strategy':'hybrid','variation':0}
            with patch.object(browser,'directory'):
                admitted=demo.admit(db,c,[],13,now,'content_generate',requirements=requirements)
            self.assertEqual(admitted['demo']['intent_sha256'],digest(intent));self.assertNotIn('browser',admitted)

    def test_stale_revision_and_foreign_user_rejected(self):
        c=policy();current=NS(document={'form':{'category':'2'}},revision=4,reference_product_id=None)
        db=Memory({(demo.DesignIntent,13):current});req={'intent':current.document,'intent_revision':3,'strategy':'hybrid','variation':0}
        with patch.object(browser,'directory'):
            with self.assertRaises(HTTPException):demo.admit(db,c,[],13,datetime.now(timezone.utc),'content_generate',requirements=req)
            with self.assertRaises(HTTPException):demo.admit(db,c,[],14,datetime.now(timezone.utc),'content_generate',requirements=req)

    def test_consumed_attempts_cannot_exceed_campaign_ceiling(self):
        c=policy();rows=[row(c,status='failed'),row(c)]
        with patch.object(browser,'directory'),self.assertRaises(HTTPException):demo.admit(Memory({}),c,rows,13,datetime.now(timezone.utc),'content_generate')

    def test_existing_historical_ready_design_is_not_repurposed(self):
        c=policy();design=NS(id=uuid4(),user_id=13,status='ready',pricing_snapshot=None,validated_proposal={'x':1},proposal_sha256=digest({'x':1}))
        parent=NS(id=uuid4(),user_id=13,design_id=design.id,status='succeeded',kind='content')
        with patch.object(browser,'directory'),self.assertRaises(HTTPException):demo.admit(Memory({}),c,[],13,datetime.now(timezone.utc),'image_generate',design=design,parent=parent)

    def test_same_demo_ready_design_is_eligible_and_lineage_bound(self):
        c=policy();u,r=row(c);design=NS(id=u.design_id,user_id=13,status='ready',pricing_snapshot=None,validated_proposal={'x':1},proposal_sha256=digest({'x':1}))
        parent=NS(id=uuid4(),user_id=13,design_id=design.id,status='succeeded',kind='image',prompt_sha256='b'*64,image_sha256='c'*64)
        with patch.object(browser,'directory'):
            value=demo.admit(Memory({}),c,[(u,r)],13,datetime.now(timezone.utc),'image_regenerate',design=design,parent=parent)
        self.assertEqual(value['demo']['image_sha256'],'c'*64);self.assertEqual(value['demo']['parent_run_id'],str(parent.id))

    def test_claim_rechecks_current_intent_before_provider_dispatch(self):
        c=policy();intent={'form':{'category':'3'}};current=NS(document=intent,revision=4,reference_product_id=None)
        req={'intent':intent,'intent_revision':4,'strategy':'hybrid','variation':0};design=NS(user_id=13,requirements_snapshot=req)
        u,r=row(c,status='reserved',state='not_attempted',settled=False)
        u.usage_details['acceptance']['demo']={'operation':'content_generate','intent_sha256':digest(intent),'intent_revision':4,'reference_product_id':None}
        db=Memory({(demo.Design,u.design_id):design,(demo.DesignIntent,13):current})
        with patch.object(browser,'directory'):
            demo.admit(db,c,[(u,r)],13,datetime.now(timezone.utc),'content_generate',claiming=u)
            current.revision=5
            with self.assertRaises(HTTPException):demo.admit(db,c,[(u,r)],13,datetime.now(timezone.utc),'content_generate',claiming=u)

    def test_color_prompt_targets_jewelry_not_background_and_regeneration_unchanged(self):
        proposal={'category_id':2,'material':{'id':5},'gemstone':{'id':1},'specifications':{'customer_form':{'category':'2','material':'5','gemstone':'1','color':'pink'}}}
        intent={'form':proposal['specifications']['customer_form'],'stone_policy':'unspecified_or_requested'}
        prompt=build(proposal,{'intent':intent},digest(proposal))
        self.assertIn('pink color accents on the jewelry itself',prompt);self.assertIn('neutral background',prompt)
        self.assertIn('18 karat white gold',prompt);self.assertIn('diamond',prompt)
        self.assertLess(len(prompt),2048)

