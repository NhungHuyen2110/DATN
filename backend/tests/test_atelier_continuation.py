"""Targeted continuation/semantic regressions; no real database or provider I/O."""
import copy,json,os,sys,tempfile,unittest,importlib.util
from pathlib import Path
from unittest.mock import patch,Mock
from uuid import UUID
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend/tests'),str(ROOT/'backend'),str(ROOT/'AI'),str(ROOT)]
from test_atelier_local_acceptance import campaign as original_campaign
from shared.atelier_local_campaign import Campaign,CONTINUATION_STEPS,PREFIX,CASES
from shared.atelier_generation_contract import GenerationInput,validate_draft
from shared.atelier_generation_diagnostics import semantic_rejection_code,semantic_rejection_details,GenerationTrace
from app.services import atelier_local_acceptance as local
import atelier_groq as groq


def followup(**changes):
 values=original_campaign(campaign_id='local-ai-'+'b'*32).model_dump(mode='json')
 values.update(protocol_version='local-persistent-continuation-v2',max_groq_posts=2,max_flux_posts=3,
  continuation={'anchor':{'source_campaign_id':'local-ai-'+'a'*32,'source_policy_sha256':'1'*64,
   'design_id':str(UUID(int=1)),'content_run_id':str(UUID(int=2)),'image_run_id':str(UUID(int=3)),
   'proposal_sha256':'2'*64,'prompt_sha256':'3'*64,'image_sha256':'4'*64,'human_review_sha256':'5'*64,'closed_sha256':'6'*64},
   'approval_evidence_ref':'synthetic://continuation','approval_evidence_sha256':'7'*64})
 values.update(changes)
 return Campaign.model_validate_json(json.dumps(values))


def inputs(case=2):
 form=CASES[case]
 return GenerationInput(category_id=case+1,material_id=int(form['material']),gemstone_id=int(form['gemstone']) if form.get('gemstone') else None,
  stone_free=case==0,controls={k:v for k,v in form.items() if k not in ('category','material','gemstone')},
  private_fields_retained_locally=[],references=[{'product_id':10,'material_id':1,'gemstone_id':1,'citation':'E1'}],
  citations=[{'alias':'E0','kind':'requirement','summary':'current intent takes priority'},
   {'alias':'E1','kind':'catalog_fact','summary':'inspiration only; not full brief match'}],
  allowed_material_ids=[1,2,3,4,5],allowed_gemstone_ids=[1,2,3,4,5,6],variation=0)


def draft(case=2):
 i=inputs(case)
 return dict(category_id=i.category_id,material_id=i.material_id,gemstone_id=i.gemstone_id,
  design_name='Design concept',description=('Plain silver ring.','Gold necklace with red ruby.','Symmetric blue sapphire earrings in white gold.','Silver bracelet with CZ flower charm.')[case],
  visual_style='Balanced composition.',personalization_reason='Matches current requirements.',evidence_citations=['E0','E1'],
  reference_product_ids=[10],image_generation_prompt=('Plain silver ring.','Gold necklace with red ruby.','Symmetric blue sapphire earrings in white gold.','Silver bracelet with CZ flower charm.')[case])


class ContinuationSafety(unittest.TestCase):
 def test_exact_five_steps_and_2_3_caps_and_cumulative_allocation(self):
  c=followup();self.assertEqual(c.steps(),CONTINUATION_STEPS)
  self.assertEqual(c.continuation.cumulative_groq_calls,5);self.assertEqual(c.continuation.cumulative_flux_neurons,300)
  self.assertEqual([v for _,v in c.steps()],[2,2,3,3,0]);self.assertNotEqual(c.campaign_id,c.continuation.anchor.source_campaign_id)
 def test_no_higher_or_incoherent_limits_or_source_identity_rearm(self):
  for changes in ({'max_groq_posts':4},{'max_flux_posts':5},{'protocol_version':'local-persistent-acceptance-v1'},
                  {'continuation':None},{'campaign_id':'local-ai-'+'a'*32}):
   with self.subTest(changes=changes),self.assertRaises(ValueError):followup(**changes)
  for field,value in (('cumulative_groq_calls',6),('cumulative_flux_neurons',360)):
   c=followup().model_dump(mode='json');c['continuation'][field]=value
   with self.assertRaises(ValueError):Campaign.model_validate_json(json.dumps(c))
 def test_old_full_campaign_contract_keeps_4_5_no_continuation(self):
  c=original_campaign();self.assertEqual(len(c.steps()),9)
  with self.assertRaises(ValueError):original_campaign(max_groq_posts=2,max_flux_posts=3)
 def test_closed_receipt_prevents_direct_admission_even_before_database_io(self):
  c=followup()
  with tempfile.TemporaryDirectory() as directory:
   root=Path(directory)/c.campaign_id;root.mkdir();(root/'CLOSED').write_text('{}')
   with patch.object(local,'configured',return_value=c),patch.dict(os.environ,{PREFIX+'ROOT':directory}):
    with self.assertRaises(Exception) as caught:local.admit(None,None,c.owner_id,c.approved_at,'content_generate')
   self.assertEqual(caught.exception.status_code,409)
 def test_cumulative_policy_counts_old_rows_in_existing_capacity_functions(self):
  c=followup()
  env={PREFIX+'ENABLED':'true',PREFIX+'POLICY':c.model_dump_json(),PREFIX+'SHA256':c.scope()['policy_sha256'],
   'LUMIERE_ATELIER_GROQ_ALLOCATION_ID':c.groq_allocation_id,'LUMIERE_ATELIER_CLOUDFLARE_ALLOCATION_ID':c.cloudflare_allocation_id,
   'LUMIERE_ATELIER_GROQ_EVIDENCE_SHA256':c.evidence_sha256,'LUMIERE_ATELIER_CLOUDFLARE_EVIDENCE_SHA256':c.evidence_sha256}
  with patch.dict(os.environ,env,clear=True):
   g=local.provider_policy('groq');f=local.provider_policy('cloudflare')
  self.assertEqual((g.global_budget.calls,g.global_budget.tokens),(5,24000))
  self.assertEqual((f.global_budget.calls,int(f.global_budget.neurons)),(5,300))
  self.assertEqual((g.short_window_budget.calls,g.short_window_budget.tokens),(1,6000))


class SemanticConsistency(unittest.TestCase):
 def test_current_constraint_prompt_all_categories_keeps_reference_provenance(self):
  for case in range(4):
   i=inputs(case);before=i.model_dump();text=groq.physical_instruction(i)
   self.assertIn(('ring','necklace','earrings','bracelet')[case],text)
   self.assertIn(('no stones','ruby','sapphire','CZ')[case],text)
   self.assertIn('source products only',text);self.assertEqual(i.model_dump(),before)
   validate_draft(draft(case),i)
 def test_valid_sapphire_and_same_six_contradictions_with_id_only_diagnostics(self):
  i=inputs();d=draft();validate_draft(d,i)
  descriptions=('Earrings with diamonds.','Earrings with ruby.','Earrings with emerald.','Earrings with moissanite.','Earrings with CZ.','Sapphire earrings without diamonds.')
  for prose,expected in zip(descriptions,(1,2,4,5,6,1)):
   with self.subTest(prose=prose),self.assertRaises(ValueError) as caught:validate_draft({**d,'description':prose},i)
   self.assertEqual(semantic_rejection_code(caught.exception),'semantic_gemstone_prose_conflict')
   self.assertEqual(semantic_rejection_details(caught.exception),{'field':'description','expected_taxonomy_id':3,'detected_taxonomy_ids':(expected,)})
 def test_unchanged_reject_decisions_unicode_negation_comparison_and_categories(self):
  import unicodedata
  spec=importlib.util.spec_from_file_location('old_generation_contract',ROOT/'.local-tmp/atelier-local-runtime/private/continuation/source-before/shared/atelier_generation_contract.py')
  old=importlib.util.module_from_spec(spec);spec.loader.exec_module(old)
  samples=['Bông tai sapphire xanh đối xứng bằng vàng trắng.','Earrings with DIAMONDS.','Sapphire earrings instead of ruby.','Earrings without diamonds.',
    'Necklace with blue sapphire.','Earrings with ruby-red background.','Earrings with sapphire-blue background.']
  for case in range(4):
   for prose in samples+[unicodedata.normalize('NFD',samples[0])]:
    results=[]
    for validator in (old.validate_draft,validate_draft):
     try:validator({**draft(case),'description':prose},inputs(case));results.append('pass')
     except ValueError as e:results.append(semantic_rejection_code(e))
    self.assertEqual(results[0],results[1],(case,prose))
 def test_diagnostics_do_not_log_text_or_accept_taxonomy_payloads(self):
  with patch('shared.atelier_generation_diagnostics.logger.warning') as output:
   GenerationTrace('groq','draft_semantics').record('semantic_gemstone_prose_conflict',field='description',expected_taxonomy_id=3,detected_taxonomy_ids=(1,))
  value=json.loads(output.call_args.args[0]);self.assertEqual(value['conflict_taxonomy'],{'family':'gemstone','expected_id':3,'detected_ids':[1]})
  with patch('shared.atelier_generation_diagnostics.logger.warning') as output:
   GenerationTrace('groq','draft_semantics').record('semantic_gemstone_prose_conflict',expected_taxonomy_id='SECRET',detected_taxonomy_ids=('PRIVATE TEXT',))
  self.assertNotIn('PRIVATE',output.call_args.args[0]);self.assertNotIn('SECRET',output.call_args.args[0])

if __name__=='__main__':unittest.main(verbosity=2)
