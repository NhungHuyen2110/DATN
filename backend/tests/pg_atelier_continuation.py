"""Selected committed PostgreSQL continuation tests in guarded random schemas."""
import contextlib,copy,hashlib,json,os,sys,unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID,uuid4
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend/tests'),str(ROOT/'backend'),str(ROOT/'AI'),str(ROOT)]
import sqlalchemy as sa
from pg_atelier_enabled_acceptance import LocalEnabled,COUNTERS,models,Run,Usage,admission,ledger,images,local
from shared.atelier_local_campaign import Campaign,PREFIX
from backend.scripts import run_atelier_local_acceptance as controller
from app.core import database


class ContinuationPG(LocalEnabled):
 def setUp(self):
  super().setUp();self.old=self.c
  self.stack.enter_context(patch.dict(os.environ,{PREFIX+'ROOT':self.temp.name}))
  self.oldpath=Path(self.temp.name)/self.old.campaign_id;self.oldpath.mkdir(mode=0o700)
  self.content0=self.content(0);self.next();self.ring=self.image(self.content0,'old-ring-image');self.next()
  content=self.content(1);self.next();neck=self.image(content,'old-neck-image');self.next()
  self.invalid_semantics=True
  with self.assertRaises(Exception):self.content(2)
  self.invalid_semantics=False;self.next()
  with self.factory.begin() as db:
   ring=db.get(Run,UUID(self.ring['run']['id']));ring.rating=5;ring.feedback_comment='SYNTHETIC fixture feedback';ring.feedback_at=self.clock
  review={'accepted':True,'reviewed_by':'SYNTHETIC FIXTURE ONLY','image_sha256':self.get_run({'run_id':UUID(self.ring['run']['id'])}).image_sha256}
  controller.write_once(self.oldpath/('human-'+self.ring['run']['id']+'.json'),review)
  controller.write_once(self.oldpath/'CLOSED',{'outcome':'STOP_NO_REPLAY','step':4})
  controller.write_once(self.oldpath/'campaign.pending',{'fixture':'unresolved local CLI marker retained'})
  with self.factory() as db:
   r=db.get(Run,UUID(self.ring['run']['id']));d=db.get(models.AtelierDesign,r.design_id)
   anchor={'source_campaign_id':self.old.campaign_id,'source_policy_sha256':self.old.scope()['policy_sha256'],
    'design_id':str(d.id),'content_run_id':str(r.parent_run_id),'image_run_id':str(r.id),'proposal_sha256':d.proposal_sha256,
    'prompt_sha256':r.prompt_sha256,'image_sha256':r.image_sha256,
    'human_review_sha256':hashlib.sha256((self.oldpath/('human-'+str(r.id)+'.json')).read_bytes()).hexdigest(),
    'closed_sha256':hashlib.sha256((self.oldpath/'CLOSED').read_bytes()).hexdigest()}
  values=self.old.model_dump(mode='json');values.update(campaign_id='local-ai-'+'e'*32,
   protocol_version='local-persistent-continuation-v2',max_groq_posts=2,max_flux_posts=3,
   continuation={'anchor':anchor,'approval_evidence_ref':'synthetic://new-continuation','approval_evidence_sha256':'7'*64})
  self.c=Campaign.model_validate_json(json.dumps(values));self.install(self.c)
  self.path=Path(self.temp.name)/self.c.campaign_id;self.path.mkdir(mode=0o700);controller.write_once(self.path/'scope.json',self.c.scope())
  self.old_count=len(self.posts);self.old_rows=self.old_usage()

 def old_usage(self):
  with self.factory() as db:
   return [(str(u.id),u.invocation_state,u.total_tokens,u.reservation_units,u.reservation_settled_at,u.usage_details)
    for u in db.scalars(sa.select(Usage).where(Usage.usage_details['acceptance']['scope']['campaign_id'].astext==self.old.campaign_id).order_by(Usage.id))]

 def test_five_steps_old_ring_reuse_feedback_human_pause_and_closed_idempotency(self):
  with patch.object(controller,'preflight',return_value=None),patch.object(database,'SessionLocal',self.factory),patch.dict(os.environ,{PREFIX+'SESSION_COOKIE':'cookie-1'}):
   for index in range(5):
    retrieval=self.retrieval.call_count;posts=len(self.posts)
    state=controller.execute_step(self.c,self.path,'cookie-1',index,self.factory)
    self.assertEqual(state['status'],'succeeded')
    if index==4:
     self.assertEqual(self.retrieval.call_count,retrieval)
     self.assertEqual([p[0] for p in self.posts[posts:]],['cloudflare'])
    if index in (1,3,4):
     with patch('builtins.print'):controller.main(['--review',state['run_id'],'--reviewer','SYNTHETIC FIXTURE ONLY','--visual-result','pass'])
    self.next()
   with self.assertRaises(ValueError):controller.execute_step(self.c,self.path,'cookie-1',4,self.factory)
  self.assertEqual([p[0] for p in self.posts[self.old_count:]].count('groq'),2)
  self.assertEqual([p[0] for p in self.posts[self.old_count:]].count('cloudflare'),3)
  self.assertTrue((self.path/'CLOSED').exists());self.assertEqual(self.old_usage(),self.old_rows)
  with self.factory() as db:
   ring=db.get(Run,UUID(self.ring['run']['id']));regenerated=db.get(Run,UUID(state['run_id']))
   self.assertEqual((ring.rating,ring.feedback_comment),(5,'SYNTHETIC fixture feedback'))
   self.assertEqual(regenerated.parent_run_id,ring.id);self.assertEqual(regenerated.validated_prompt,ring.validated_prompt)
   self.assertEqual(regenerated.proposal_sha256,ring.proposal_sha256)
   usage=db.scalars(sa.select(Usage).where(Usage.provider=='cloudflare')).all()
   self.assertEqual(len(usage),5);self.assertEqual(sum(u.reservation_units['neurons'] for u in usage),300)
   self.assertTrue(all(u.reservation_settled_at is None for u in usage))
   original_bytes,_=images.deliver(db,self.user,ring.id);self.assertEqual(hashlib.sha256(original_bytes).hexdigest(),ring.image_sha256)
  posts=len(self.posts)
  replay=images.regenerate(self.user,UUID(self.ring['run']['id']),self.c.campaign_id+':4',factory=self.factory,acceptance=True)
  self.assertEqual(replay['run']['id'],state['run_id']);self.assertEqual(len(self.posts),posts)

 def test_wrong_owner_source_scope_prompt_image_and_human_digest_rejected(self):
  for field,value in (('source_policy_sha256','0'*64),('prompt_sha256','0'*64),('image_sha256','0'*64),
                      ('human_review_sha256','0'*64),('image_run_id',str(uuid4()))):
   values=self.c.model_dump(mode='json');values['continuation']['anchor'][field]=value
   candidate=Campaign.model_validate_json(json.dumps(values))
   with self.subTest(field=field),self.factory() as db,self.assertRaises(Exception):local.regeneration_anchor(db,candidate)
  wrong=self.c.model_copy(update={'owner_id':2})
  with self.factory() as db,self.assertRaises(Exception):local.regeneration_anchor(db,wrong)
  self.assertEqual(len(self.posts),self.old_count);self.assertEqual(self.old_usage(),self.old_rows)

 def test_cumulative_old_calls_and_holds_count_against_old_and_new_caps(self):
  content=self.content(2,'new-earrings');self.next();self.image(content,'new-earrings-image');self.next()
  p=local.provider_policy('groq');low=p.model_copy(update={field:getattr(p,field).model_copy(update={'calls':4}) for field in ('global_budget','provider_budget','account_budget')})
  with self.factory() as db:
   with self.assertRaises(Exception) as caught:admission.check_capacity(db,low,1,self.clock)
   self.assertEqual(caught.exception.status_code,429)
   admission.check_capacity(db,p,1,self.clock)
   calls,tokens,_=admission.totals(db,p,self.clock)
   self.assertEqual(calls,4);self.assertEqual(tokens,1200)
  self.assertEqual(self.old_usage(),self.old_rows)

 def test_old_closure_and_new_failure_are_permanent_across_policy_changes(self):
  self.install(self.old);new=self.c;self.c=self.old
  with self.assertRaises(Exception):self.content(0,'old-rearm')
  self.c=new;self.install(new);self.invalid_semantics=True
  with patch.object(controller,'preflight',return_value=None),self.assertRaises(Exception):controller.execute_step(new,self.path,'cookie-1',0,self.factory)
  self.assertTrue((self.path/'CLOSED').exists());self.assertTrue((self.path/'campaign.pending').exists())
  posted=len(self.posts);self.invalid_semantics=False
  changed=new.model_copy(update={'evidence_ref':'synthetic://changed-approval'});self.install(changed)
  with patch.object(controller,'preflight',return_value=None),self.assertRaises(ValueError):controller.execute_step(changed,self.path,'cookie-1',0,self.factory)
  self.assertEqual(len(self.posts),posted);self.assertEqual(self.old_usage(),self.old_rows)

 def test_one_use_claim_and_concurrent_cross_campaign_capacity(self):
  p=local.provider_policy('groq');req={'intent':local.normalized_case(2),'intent_revision':1,'strategy':'hybrid','variation':0}
  results=self.race(lambda i:admission.reserve(self.factory,p,1,'new-reserve-'+str(i),1,req,'hybrid',0))
  reservations=[r for r in results if isinstance(r,dict)];self.assertEqual(len(reservations),1)
  signed=ledger.bind_input(self.factory,reservations[0],{'synthetic':'fixture'})
  first=ledger.claim(self.factory,signed,100,p);self.assertTrue(first['claimed'])
  with self.assertRaises(Exception):ledger.claim(self.factory,signed,100,p)
  self.assertEqual(len(self.posts),self.old_count)


def main():
 names=['test_five_steps_old_ring_reuse_feedback_human_pause_and_closed_idempotency',
  'test_wrong_owner_source_scope_prompt_image_and_human_digest_rejected',
  'test_cumulative_old_calls_and_holds_count_against_old_and_new_caps',
  'test_old_closure_and_new_failure_are_permanent_across_policy_changes',
  'test_one_use_claim_and_concurrent_cross_campaign_capacity']
 suite=unittest.TestSuite(ContinuationPG(n) for n in names)
 if os.getenv('ATELIER_CONTINUATION_RECHECK_ONLY')!='true':
  suite.addTest(LocalEnabled('test_executable_controller_all_steps_human_pauses_and_closed_replay'))
 out=Path(__file__).resolve().parents[2]/'.local-tmp/atelier-continuation'
 suffix='-anchor-fix' if os.getenv('ATELIER_CONTINUATION_RECHECK_ONLY')=='true' else ''
 with (out/('pg-output'+suffix+'.txt')).open('w',encoding='utf-8') as stream,contextlib.redirect_stdout(stream),contextlib.redirect_stderr(stream):
  result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
 report={'tests':result.testsRun,'errors':len(result.errors),'failures':len(result.failures),
  'failed_cases':[t.id() for t,_ in result.failures+result.errors],'guarded_database_counters':COUNTERS,'real_provider_requests':0}
 (out/('pg-result'+suffix+'.json')).write_text(json.dumps(report,indent=2));print(json.dumps(report));sys.exit(not result.wasSuccessful())

if __name__=='__main__':main()
