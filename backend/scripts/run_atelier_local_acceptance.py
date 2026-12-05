"""Operator-controlled local acceptance. Default/schema mode performs no I/O.

Run inside Business after the separately approved deployment/configuration delta.
Every step is explicit; images require human review before the next step.
There is no retry, resume-pending, reset, public endpoint, metadata probe or arm.
"""
import argparse
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import sys
import time
from uuid import UUID

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend'),str(ROOT)]
from shared.atelier_local_campaign import Campaign,configured,PREFIX,CASES,STEPS,session_hash
from shared.atelier_acceptance import PipelineLatch
from shared.atelier_dispatch import digest


def write_once(path,value):
    data=json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False).encode()
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
    with os.fdopen(fd,'wb') as stream:
        stream.write(data);stream.flush();os.fsync(stream.fileno())
    if os.name!='nt':
        fd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)


def directory(c):
    from app.services.atelier_image_storage import PrivateImages
    # Reuse the private-storage root/ancestor/ownership/reparse checks. This root
    # is separately approved; never point it at the historical acceptance root.
    root=PrivateImages(os.environ[PREFIX+'ROOT'],persistent=True).root
    if root.name in ('atelier-acceptance','shared') or root==Path('/atelier-acceptance'):
        raise ValueError('Dedicated new campaign namespace required')
    return root/c.campaign_id


def verify_directory(path,c):
    from app.services.atelier_image_storage import PrivateImages
    PrivateImages(path,persistent=True)
    if json.loads((path/'scope.json').read_text(encoding='utf-8')) != c.scope():
        raise ValueError('Campaign directory approval mismatch')
    if (path/'CLOSED').exists() or (path/'campaign.pending').exists():
        raise ValueError('Campaign is closed or has an unresolved attempt')


def preflight(c,cookie,factory):
    from sqlalchemy import text,select
    from app.models import User
    from app.routers.auth import get_current_user
    from app.services import atelier_images as images,atelier_local_acceptance as local,design_intent
    if os.getenv('LUMIERE_ATELIER_PERSISTENCE_ENABLED')!='true':
        raise ValueError('Explicit persistence opt-in required')
    from app.services import atelier_recovery as recovery
    if not recovery.enabled() or recovery.Settings.load()!=recovery.Settings(30,25,5):
        raise ValueError('Explicit recovery opt-in at 30s/25/5 is required')
    for key in ('PERSISTENT_GENERATION','IMAGE_GENERATION','PERSISTENT_DISPATCH','CUSTOM_ORDER'):
        if os.getenv('LUMIERE_ATELIER_'+key+'_ENABLED','false')!='false':
            raise ValueError('Public production generation/commerce must stay disabled')
    for provider in ('groq','cloudflare'):local.provider_policy(provider,owner_id=c.owner_id,cookie=cookie)
    images.storage.configured()
    with factory() as db:
        if tuple(db.execute(text('SELECT current_database(),current_user')).one())!=(c.expected_database,c.expected_database_role):
            raise ValueError('Campaign DB/role mismatch')
        if db.scalar(text('SELECT version_num FROM alembic_version'))!='20261203_0020':
            raise ValueError('Expected deployed schema0020')
        user=get_current_user(lumiere_session=cookie,db=db)
        if user.id!=c.owner_id or user.role.name!='customer' or not user.is_active:
            raise ValueError('Approved Customer/session required')
        if c.continuation:local.regeneration_anchor(db,c)
        for field,(model,_,_,expected) in design_intent.TAXONOMY.items():
            for ident,name in expected.items():
                row=db.get(model,ident)
                if row is None or row.name!=name:raise ValueError('Campaign taxonomy mismatch: '+field)
    import httpx
    from urllib.parse import urlsplit
    bases=('http://127.0.0.1:8001',os.getenv('LUMIERE_AI_INTERNAL_URL','http://ai-api:8000'))
    with httpx.Client(trust_env=False,follow_redirects=False,timeout=10) as client:
        for base in bases:
            parsed=urlsplit(base)
            if parsed.scheme not in ('http','https') or parsed.hostname not in ('127.0.0.1','ai-api','business-api') or any((parsed.username,parsed.password,parsed.query,parsed.fragment)) or parsed.path not in ('','/'):
                raise ValueError('Approved internal readiness destination required')
            response=client.get(base.rstrip('/')+'/health/ready');response.raise_for_status()
            if response.json().get('status') not in ('healthy','ready'):raise ValueError('Readiness rejected')
        response=client.get(bases[1].rstrip('/')+'/internal/atelier/local-acceptance-status',
            headers={'Authorization':'Bearer '+os.environ['LUMIERE_AI_DIAGNOSTICS_TOKEN']})
        response.raise_for_status()
        if response.json().get('enabled') is not True or response.json().get('scope')!=c.scope():
            raise ValueError('Deployed AI campaign scope is unavailable')


def campaign_rows(factory,c):
    from sqlalchemy import select,Integer,cast
    from app.models import AtelierAIUsage as Usage,AtelierGenerationRun as Run
    with factory() as db:
        return db.execute(select(Usage,Run).join(Run,Run.id==Usage.run_id).where(
            Usage.usage_details['acceptance']['scope']['campaign_id'].astext==c.campaign_id)
            .order_by(cast(Usage.usage_details['acceptance']['step'].astext,Integer))).all()


def assert_evidence(factory,c,state,index):
    from sqlalchemy import select
    from app.models import AtelierAIUsage as Usage,AtelierGenerationRun as Run,AtelierDesign as Design
    from app.services import atelier_images as images,atelier_local_acceptance as local
    from shared.atelier_image import inspect_image
    with factory() as db:
        r=db.get(Run,UUID(state['run']['id']));u=db.scalar(select(Usage).where(Usage.run_id==r.id));d=db.get(Design,r.design_id)
        if (r.status!='succeeded' or u.invocation_state!='response_received' or u.usage_details.get('bound_exceeded') or
                u.usage_details.get('acceptance')!={'scope':c.scope(),'step':index}):
            raise ValueError('Unsuccessful/unknown/unaccounted campaign result')
        case_index=c.steps()[index][1];form=CASES[case_index];p=d.validated_proposal
        if (d.requirements_snapshot['intent']!=local.normalized_case(case_index) or digest(p)!=d.proposal_sha256 or
                p['specifications']['customer_form']!=form or p['category_id']!=int(form['category']) or
                p['material']['id']!=int(form['material']) or p['gemstone']['id']!=(int(form['gemstone']) if form.get('gemstone') else None) or
                not p['generation']['llm_generated'] or not p['evidence_citations'] or
                p['provider'].get('billing')!='account_cost_unknown_explicit_risk_acceptance' or
                p['personalization']['classification']!='grounded_requirements_not_human_relevance'):
            raise ValueError('Exact semantic/grounding evidence failed')
        e=dict(step=index,case=case_index,run_id=str(r.id),usage_id=str(u.id),design_id=str(d.id),
            status=r.status,invocation_state=u.invocation_state,category=p['category_id'],material=p['material'],
            gemstone=p['gemstone'],requirements=d.requirements_snapshot,proposal_sha256=d.proposal_sha256,
            source_status=p['source_status'],source_references=p['source_references'],evidence_citations=p['evidence_citations'],
            input_tokens=u.input_tokens,output_tokens=u.output_tokens,total_tokens=u.total_tokens,reasoning_tokens=u.reasoning_tokens,
            neurons=str(u.neurons) if u.neurons is not None else None,usage_basis=u.usage_basis,
            reservation_units=u.reservation_units,reservation_settled_at=str(u.reservation_settled_at),
            actual_cost=str(u.actual_cost) if u.actual_cost is not None else None,
            estimated_cost=str(u.estimated_cost) if u.estimated_cost is not None else None,
            provider_billing_basis=p['provider']['billing'],
            provider_latency_ms=u.latency_ms,run_latency_ms=r.latency_ms,human_visual_assessment='NOT_PERFORMED')
        if u.provider=='groq':
            if u.total_tokens is None or u.usage_basis['total_tokens']!='provider_reported' or u.total_tokens>6000 or u.reservation_settled_at is None:
                raise ValueError('Groq actual accounting absent/exceeded/unsettled')
        else:
            raw,mime=images.deliver(db,db.get(__import__('app.models',fromlist=['User']).User,c.owner_id),r.id)
            expected_phrases=(('ring','925 silver','stone-free jewelry','plain band'),
                ('necklace','14 karat gold','red ruby','teardrop motif'),
                ('earrings','18 karat white gold','sapphire','blue visual palette','symmetric pair'),
                ('bracelet','925 silver','cubic zirconia','flower motif'))[case_index]
            if any(phrase not in r.validated_prompt for phrase in expected_phrases):
                raise ValueError('Frozen image prompt omitted an approved visual requirement')
            metadata=inspect_image(raw,perceptual_hash=False)
            if mime!='image/webp' or metadata['width']>512 or metadata['height']>512 or u.usage_basis['neurons']!='estimated' or u.actual_cost is not None or u.reservation_settled_at is not None:
                raise ValueError('Private image/storage/accounting assertion failed')
            if u.neurons is None or u.neurons>Decimal('60'):raise ValueError('FLUX estimate stop threshold exceeded')
            if c.steps()[index][0]=='image_regenerate':
                parent=db.get(Run,r.parent_run_id)
                if r.validated_prompt!=parent.validated_prompt or r.proposal_sha256!=parent.proposal_sha256:
                    raise ValueError('Regeneration changed frozen content')
                if c.continuation:
                    _,_,anchor=local.regeneration_anchor(db,c)
                    if parent.id!=anchor.id:raise ValueError('Regeneration differs from approved old image')
            e.update(image_sha256=r.image_sha256,image_bytes=r.image_bytes,width=r.width,height=r.height,
                original_image=u.usage_details.get('original_image'),private_delivery='owner_authenticated_only',
                visual_requirements_automated='frozen_prompt_and_exact_specification_only',
                delivery_path='/atelier/v1/runs/'+str(r.id)+'/image',similarity=r.similarity_result)
        return e


def execute_step(c,path,cookie,index,factory):
    from app.services import atelier_persistence as persistence,atelier_images as images,design_intent
    from app.models import User
    from app.schemas.design_brief import IntentWrite
    from app.routers.atelier_generation import GenerateRequest
    verify_directory(path,c)
    latch=PipelineLatch(path/'campaign.pending');latch.begin()
    started=time.monotonic()
    try:
        preflight(c,cookie,factory)
        rows=campaign_rows(factory,c)
        if index!=len(rows):raise ValueError('No replay or skipped campaign step permitted')
        if rows:
            previous_usage,previous=rows[-1]
            if previous.status!='succeeded':raise ValueError('Prior outcome is not successful')
            if previous.kind=='image':
                human=json.loads((path/('human-'+str(previous.id)+'.json')).read_text(encoding='utf-8'))
                if human.get('accepted') is not True or human.get('image_sha256')!=previous.image_sha256:
                    raise ValueError('Human visual acceptance is pending/rejected')
        operation,case_index=c.steps()[index]
        with factory() as db:
            user=db.get(User,c.owner_id);user.role.name;db.expunge(user)
        if operation=='content_generate':
            with factory() as db:
                saved=design_intent.read(db,c.owner_id,cookie)
                saved=design_intent.write(db,c.owner_id,cookie,IntentWrite(brief=CASES[case_index],expected_revision=saved['revision'],session_binding=saved['session_binding']))
                state=persistence.create(db,db.get(User,c.owner_id),cookie,GenerateRequest(expected_revision=saved['revision'],session_binding=saved['session_binding']),
                    c.campaign_id+':'+str(index),factory=factory,acceptance=True)
        elif operation=='image_generate':
            source=rows[-1][1]
            state=images.create(user,source.design_id,source.id,c.campaign_id+':'+str(index),factory=factory,acceptance=True)
        else:
            source=c.continuation.anchor.image_run_id if c.continuation else rows[1][1].id
            state=images.regenerate(user,source,c.campaign_id+':'+str(index),factory=factory,acceptance=True)
        evidence=assert_evidence(factory,c,state,index);evidence['wall_latency_ms']=int((time.monotonic()-started)*1000)
        evidence['observed_at']=datetime.now(timezone.utc).isoformat()
        write_once(path/('step-'+str(index)+'.json'),evidence)
        latch.complete()
        return evidence
    except BaseException as error:
        if not (path/'CLOSED').exists():write_once(path/'CLOSED',{'reason_type':type(error).__name__,'step':index,'outcome':'STOP_NO_REPLAY'})
        raise


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    group=parser.add_mutually_exclusive_group()
    group.add_argument('--schema',action='store_true');group.add_argument('--check',action='store_true')
    group.add_argument('--initialize',action='store_true');group.add_argument('--step',type=int,choices=range(9))
    group.add_argument('--review',type=UUID)
    parser.add_argument('--reviewer');parser.add_argument('--visual-result',choices=('pass','fail'))
    args=parser.parse_args(argv)
    if args.schema or not any((args.check,args.initialize,args.step is not None,args.review)):
        print(json.dumps(Campaign.model_json_schema(),indent=2));return
    from app.core.database import SessionLocal
    c=configured();path=directory(c)
    cookie=os.environ[PREFIX+'SESSION_COOKIE']
    if session_hash(cookie)!=c.session_token_sha256:raise ValueError('Wrong approved session')
    if args.check:
        preflight(c,cookie,SessionLocal);print(json.dumps({'ready':True,'scope':c.scope(),'provider_requests':0}));return
    if args.initialize:
        preflight(c,cookie,SessionLocal)
        if campaign_rows(SessionLocal,c):raise ValueError('Campaign already has durable usage; no reinitialization')
        path.mkdir(mode=0o700,exist_ok=False);write_once(path/'scope.json',c.scope())
        print(json.dumps({'initialized':str(path),'provider_requests':0}));return
    if args.review:
        verify_directory(path,c)
        if not args.reviewer or not args.reviewer.strip() or args.visual_result is None:raise ValueError('Explicit human reviewer and pass/fail required')
        rows=campaign_rows(SessionLocal,c)
        if not rows or rows[-1][1].id!=args.review or rows[-1][1].kind!='image' or rows[-1][1].status!='succeeded':raise ValueError('Only the latest successful campaign image can be assessed')
        run=rows[-1][1];accepted=args.visual_result=='pass'
        write_once(path/('human-'+str(run.id)+'.json'),dict(accepted=accepted,reviewed_by=args.reviewer,
            image_sha256=run.image_sha256,at=datetime.now(timezone.utc).isoformat(),
            rubric='category, material, stones/color, shape/symmetry/charm, grounding and visual usefulness'))
        if not accepted or len(rows)==len(c.steps()):write_once(path/'CLOSED',{'human_accepted':accepted,'completed_steps':len(rows)})
        print(json.dumps({'human_assessment_recorded':True,'accepted':accepted}));return
    print(json.dumps(execute_step(c,path,cookie,args.step,SessionLocal),ensure_ascii=False))


from decimal import Decimal
if __name__=='__main__':
    try:main()
    except Exception as error:
        print(json.dumps({'status':'STOP','error_type':type(error).__name__,'action':'Do not retry or delete pending/CLOSED markers'}))
        sys.exit(1)
