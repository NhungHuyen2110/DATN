"""Seal reviewable Business-only delta3 and final read-only serving evidence."""
from datetime import datetime, timezone, timedelta
import io
import json
from pathlib import Path
import sys
import tarfile
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import verify_atelier_cold_start_rollover as audit
import deploy_atelier_business_delta6 as previous

OUT=ROOT/'.local-tmp/atelier-continuation-20261204/sealed-delta3-v3'
FILES=['backend/app/services/atelier_orders.py','backend/app/services/sepay.py','backend/app/services/atelier_pricing.py']

ASSETS=r'''
import hashlib,json
from sqlalchemy import select,text
from sqlalchemy.orm import Session
from app.core.database import engine
from app.models import AtelierDesign as D,AtelierGenerationRun as R
from app.services.atelier_images import read_asset
with engine.connect() as conn:
 conn.execute(text('SET TRANSACTION READ ONLY'))
 with Session(bind=conn) as db:
  all_designs=list(db.scalars(select(D).where(D.user_id==13)))
  designs=[d for d in all_designs if d.status in ('ready','submitted')]
  assert len(designs)==4
  assert len(all_designs)==5 and sum(d.status=='failed' for d in all_designs)==1
  images=list(db.scalars(select(R).where(R.user_id==13,R.kind=='image',R.status=='succeeded')))
  assert len(images)==5
  assets=[]
  for image in images:
   raw,mime=read_asset(image)
   assert hashlib.sha256(raw).hexdigest()==image.image_sha256
   assets.append({'run_id':str(image.id),'sha256':image.image_sha256,'bytes':len(raw),'mime':mime})
  ring=next(d for d in designs if str(d.id)=='ce4d2f1b-4136-4781-bc5e-1e61ab4ed830')
  assert ring.status=='submitted' and ring.submission_revision==1 and ring.confirmed_price_vnd is None
  assert str(ring.selected_generation_id)=='cdce36da-d2cc-4685-9f89-722ea7a0574b'
  assert all(d.status=='ready' and d.submission_revision==0 for d in designs if d.id!=ring.id)
  print(json.dumps({'images':assets,'ring_status':ring.status,'revision':1,'official_quote':None,
    'selected_image':str(ring.selected_generation_id),'automatic_estimate':None if ring.estimated_price_vnd is None else str(ring.estimated_price_vnd),
    'other_three_ready_unsubmitted':True,'historical_failed_design_preserved':True}))
'''


def main():
    OUT.mkdir(exist_ok=True,parents=True)
    assert not (OUT/'manifest.json').exists(),'Sealed evidence must not be overwritten'
    before=previous.read(audit.OUT/'runtime-before.json')
    admin=previous.read(ROOT/'.local-tmp/atelier-business-serving/uat/roles-partial-admin-result.json')
    baseline=previous.read(ROOT/'.local-tmp/atelier-business-e2e/serving-result.json')
    parity={}
    for role,ident in audit.IDENTITIES.items():
        actual=previous.seal(previous.inspect(ident))
        assert actual==before['seals'][role]
        accepted=admin['runtime_states'][before['states'][role]['name']]
        stable=lambda value:{k:v for k,v in value.items() if k!='started_at'}
        assert stable(actual)==stable(accepted),'Accepted configuration drift: '+role
        parity[role]={'configuration_matches_admin_checkpoint':True,'only_start_time_changed':True}
    current={role:audit.diagnostic(role) for role in ('Business','AI')}
    def sources(value):return {row['path']:row['sha256'] for row in value['loaded_sources']}
    assert sources(current['AI'])==sources(baseline['runtime']['AI'])
    assert current['AI']['production_source_flags']=={'content':False,'image':False}
    assert all(row['loaded_parity'] for value in current.values() for row in value['loaded_sources'])
    assert current['Business']['recovery_state']['status']=='ok'
    data=audit.probe(audit.IDENTITIES['Business'],previous.DATA)
    assert data['seals']==previous.read(audit.OUT/'data-before.json')['seals']==admin['after']['seals']
    assets=audit.probe(audit.IDENTITIES['Business'],ASSETS)
    accounting=audit.probe(audit.IDENTITIES['Business'],audit.ACCOUNTING)
    rows=[]
    with tarfile.open(OUT/'source3.tar','x') as source_tar, tarfile.open(OUT/'rollback3.tar','x') as rollback_tar, \
            zipfile.ZipFile(OUT/'source3.zip','x',compression=zipfile.ZIP_DEFLATED) as source_zip, \
            zipfile.ZipFile(OUT/'rollback3.zip','x',compression=zipfile.ZIP_DEFLATED) as rollback_zip:
        for path in FILES:
            destination='/srv/'+path
            transport=audit.docker('cp',audit.IDENTITIES['Business']+':'+destination,'-')
            with tarfile.open(fileobj=io.BytesIO(transport)) as archive:
                members=archive.getmembers();assert len(members)==1 and members[0].isfile()
                member=members[0];old=archive.extractfile(member).read()
            new=(ROOT/path).read_bytes()
            assert old!=new
            metadata={'uid':member.uid,'gid':member.gid,'mode':member.mode,'mtime':member.mtime}
            expected_mode=0o755 if path.endswith('/sepay.py') else 0o644
            assert (member.uid,member.gid,member.mode)==(0,0,expected_mode)
            for archive,raw in ((source_tar,new),(rollback_tar,old)):
                info=tarfile.TarInfo(destination.lstrip('/'));info.size=len(raw)
                for key,value in metadata.items():setattr(info,key,value)
                archive.addfile(info,io.BytesIO(raw))
            source_zip.writestr(path,new);rollback_zip.writestr(path,old)
            rows.append({'path':path,'destination':destination,'sha256':previous.sha(new),
                         'rollback_sha256':previous.sha(old),'metadata':metadata})
    artifacts={p.name:previous.sha(p.read_bytes()) for p in sorted(OUT.iterdir()) if p.is_file()}
    manifest={'at':datetime.now(timezone(timedelta(hours=7))).isoformat(),
        'status':'SEALED_SOURCE_DELTA3_NOT_DEPLOYED','approved':False,'files':rows,'artifacts':artifacts,
        'affected_services':['Business'],'ai_frontend_files':0,'configuration_changes':0,'schema_changes':0,
        'deployment_requires_separate_approval':True,'runtime_deployment_executed':False,
        'risk':['Custom frozen policy now expires during fulfillment and SePay renewal; operator review needed after expiry.',
                'Explicit false is the only nonrevoked switch value; malformed values fail closed.',
                'Incoming authenticated settlement and delivered COD receipt recording remain available; no refund execution.'],
        'plan':['Read-only verify exact current identities/configuration, disabled gates, no active runs and all 36 table seals.',
                'Verify source/rollback archive and each file SHA256; recheck exact per-file sealed UID/GID/mode/mtime (root:root; sepay0755, other two0644).',
                'Only after exact approval, install these three Business files using established raw archive transport preserving metadata; never Docker CLI cp -a.',
                'One Business restart in approved window, readiness/loaded-source/disabled-state and targeted read-only verification.',
                'On failure, restore exact rollback3.tar with preserved metadata and only the separately approved rollback restart; no schema/data restore.',
                'Keep campaigns CLOSED, policy absent, holds300, AI/commerce disabled, quote pending and other six containers untouched.'],
        'ownership_transport':'UID/GID/mode/mtime sealed into both tar archives; use reviewed raw Docker archive transport from accepted delta6, no source ZIP metadata assumptions.'}
    with (OUT/'manifest.json').open('x',encoding='utf-8') as stream:json.dump(manifest,stream,indent=2)
    final={'at':manifest['at'],'status':'PASS_FINAL_READONLY_NO_RUNTIME_DELTA','data':data,'assets':assets,
           'accounting':accounting,'loaded_runtime':current,'stable_configuration_parity':parity,
           'ai_sources_match_sealed_accepted_worker':True,'manifest_sha256':previous.sha((OUT/'manifest.json').read_bytes()),
           'all_36_tables_unchanged_since_admin_checkpoint':True,'provider_payment_webhook_calls':0,
           'runtime_mutations':0,'source_files_pending_deployment':3}
    with (OUT.parent/'final-readonly.json').open('x',encoding='utf-8') as stream:json.dump(final,stream,indent=2)
    print(json.dumps({'status':manifest['status'],'manifest_sha256':final['manifest_sha256'],
                      'protected_tables':len(data['seals']),'images_verified':len(assets['images']),
                      'provider_payment_webhook_calls':0,'runtime_mutations':0}))


if __name__=='__main__':main()
