"""Exact user-approved in-place delta6, data seals and source-only rollback."""
from datetime import datetime, timedelta, timezone
import hashlib, io, json, os
from pathlib import Path
import subprocess, sys, tarfile, time, urllib.request, urllib.error, zipfile

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'.local-tmp/atelier-business-serving'
OUT.mkdir(exist_ok=True)
BASE=ROOT/'.local-tmp/atelier-business-e2e'
PROMPT=Path('C:/Users/ADMIN/.codex/attachments/f007c920-034d-4f98-a165-31b79aa578d4/Pasted text.txt')
EXPECTED={'runtime-delta.json':'744b636b651c00363a23346ad9c57fddc546425b3452a4f045cb9b2ae32903ae',
'source-delta6.zip':'8aded696765237e622350599ef14f84c31f220180184e4445a488a18c5675ea9',
'source-rollback5.zip':'be87a535a167881d5cc37715c01a86b5a8d8388c68e5589d524369d19b0cae87'}
B='lumiere-business-atelier-images-20261203';A='lumiere-ai-a1-scope-rebind-20261202'
F='lumiere-rebuild-test-frontend-1'
NAMES={'Business':B,'AI':A,'Frontend':F}


def stamp():return datetime.now(timezone(timedelta(hours=7))).isoformat()
def sha(raw):return hashlib.sha256(raw).hexdigest()
def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))
def save(name,data):
    with (OUT/name).open('x',encoding='utf-8') as f:json.dump(data,f,ensure_ascii=False,indent=2)
def run(args,payload=None,timeout=35):
    p=subprocess.run(['docker',*args],input=payload,capture_output=True,timeout=timeout)
    if p.returncode:
        raise RuntimeError('Docker operation failed: '+args[0]+'; no secrets logged')
    return p.stdout
def inspect(name):return json.loads(run(['inspect',name]))[0]
def seal(d):
    return dict(id=d['Id'],image=d['Image'],config_sha256=sha(json.dumps(d['Config'],sort_keys=True).encode()),
        host_config_sha256=sha(json.dumps(d['HostConfig'],sort_keys=True).encode()),
        mounts_sha256=sha(json.dumps(d['Mounts'],sort_keys=True).encode()),
        networks={k:{x:v.get(x) for x in ('NetworkID','Aliases','IPAMConfig')} for k,v in d['NetworkSettings']['Networks'].items()},
        started_at=d['State']['StartedAt'],running=d['State']['Running'])
def probe(code,container=B):
    p=subprocess.run(['docker','exec','-i',container,'python','-B','-'],
        input=("import sys;sys.path[:0]=['/srv','/srv/backend','/srv/AI']\n"+code).encode(),capture_output=True,timeout=35)
    if p.returncode:
        (OUT/'last-probe-error.private.txt').write_bytes(p.stderr)
        raise RuntimeError('Runtime probe failed; private error retained')
    return json.loads(p.stdout.splitlines()[-1])
def file_bytes(container,path,absent=False):
    p=subprocess.run(['docker','cp',container+':'+path,'-'],capture_output=True,timeout=15)
    if p.returncode:
        assert absent
        probe('from pathlib import Path;import json;assert not Path('+repr(path)+').exists();print(json.dumps({"absent":True}))',container)
        return None,None
    with tarfile.open(fileobj=io.BytesIO(p.stdout)) as archive:
        members=archive.getmembers();assert len(members)==1 and members[0].isfile()
        member=members[0]
        return archive.extractfile(member).read(),dict(uid=member.uid,gid=member.gid,mode=member.mode)


DATA=r'''
import json,os,hashlib
from sqlalchemy import text
from app.core.database import engine
from pathlib import Path
with engine.connect() as db:
 db.execute(text('SET TRANSACTION READ ONLY'))
 assert tuple(db.execute(text('SELECT current_database(),current_user')).one())==('lumiere_test_original_data','lumiere_test')
 assert db.scalar(text('SELECT version_num FROM alembic_version'))=='20261203_0020'
 tables=db.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")).scalars().all()
 seals={}
 for table in tables:
  assert table.replace('_','').isalnum()
  hashes=db.execute(text('SELECT md5(to_jsonb(t)::text) FROM "'+table+'" t ORDER BY md5(to_jsonb(t)::text)')).scalars().all()
  seals[table]={'rows':len(hashes),'sha256':hashlib.sha256('|'.join(hashes).encode()).hexdigest()}
 active=db.scalar(text("SELECT count(*) FROM atelier_generation_runs WHERE status IN ('queued','reserved','running','unknown')"))
 assert active==0
 designs=[dict(id=str(r[0]),status=r[1],selected=str(r[2]),revision=r[3],sha256=r[4]) for r in db.execute(text('SELECT id,status,selected_generation_id,submission_revision,md5(to_jsonb(t)::text) FROM atelier_designs t ORDER BY id'))]
 flags={k:os.getenv('LUMIERE_ATELIER_'+k+'_ENABLED','false') for k in ('PERSISTENCE','RECOVERY','PERSISTENT_GENERATION','IMAGE_GENERATION','PERSISTENT_DISPATCH','CUSTOM_ORDER')}
 assert flags['PERSISTENCE']==flags['RECOVERY']=='true'
 assert all(flags[k]=='false' for k in ('PERSISTENT_GENERATION','IMAGE_GENERATION','PERSISTENT_DISPATCH','CUSTOM_ORDER'))
 root=Path(os.environ['LUMIERE_ATELIER_LOCAL_ACCEPTANCE_ROOT'])
 campaigns=[p for p in root.iterdir() if p.is_dir() and p.name.startswith('local-ai-')]
 assert len(campaigns)==2 and all((p/'CLOSED').exists() for p in campaigns)
 assert not Path(os.environ['LUMIERE_ATELIER_LOCAL_ACCEPTANCE_POLICY_FILE']).exists()
 held=db.scalar(text("SELECT sum((reservation_units->>'neurons')::numeric) FROM atelier_ai_usage WHERE reservation_settled_at IS NULL"))
 assert held==300
 print(json.dumps({'at_utc':db.scalar(text('SELECT clock_timestamp()')).isoformat(),'seals':seals,'designs':designs,'active_runs':active,
 'flags':flags,'campaigns_closed':2,'outstanding_neurons':str(held),'database':'lumiere_test_original_data','schema':'20261203_0020'}))
'''


def preflight():
    assert not (OUT/'preflight.json').exists()
    for name,digest in EXPECTED.items():assert sha((BASE/name).read_bytes())==digest,name
    manifest=read(BASE/'runtime-delta.json');assert len(manifest['files'])==6
    assert sha(PROMPT.read_bytes())
    approval=dict(actor='authenticated user/operator in current conversation',display_name=None,
        observed_at=stamp(),source='User message containing attached request, sections 2A-C and 3',
        request_sha256=sha(PROMPT.read_bytes()),attachment_written_at_utc=datetime.fromtimestamp(PROMPT.stat().st_mtime,timezone.utc).isoformat(),
        timestamp_basis='Observed receipt time and attachment metadata; no separate human signature time or display name was supplied',
        scope='Exact sealed delta6 plus minimum Business restart; bounded Customer13 business UAT on one ring; manual Admin quote selected. No AI/provider/order/payment/fulfillment activation.')
    save('approval-receipt.json',approval)
    all_items=json.loads(run(['inspect',*run(['ps','-q']).decode().split()]))
    states={d['Name'].lstrip('/'):seal(d) for d in all_items}
    assert len(states)==7
    for role,name in NAMES.items():
        actual=states[name];expected=manifest['runtime'][role]
        assert all(actual[k]==expected[k] for k in expected),role+' baseline drift'
    records=probe(DATA)
    from verify_atelier_business_serving import SNAPSHOT
    accounting=probe(SNAPSHOT)
    baseline=read(BASE/'serving-final-readonly.json')
    assert accounting['seals']==baseline['seals'],'Serving records drifted since checkpoint'
    metadata={}
    with zipfile.ZipFile(BASE/'source-delta6.zip') as candidate,zipfile.ZipFile(BASE/'source-rollback5.zip') as rollback:
        assert set(candidate.namelist())=={f['path'] for f in manifest['files']}
        for f in manifest['files']:
            raw=candidate.read(f['path']);assert sha(raw)==f['sha256']==sha((ROOT/f['path']).read_bytes())
            old,meta=file_bytes(NAMES[f['role']],f['destination'],f['currently_absent'])
            assert (sha(old) if old is not None else None)==f['deployed_sha256']
            if old is not None:assert rollback.read(f['path'])==old
            metadata[f['path']]=meta or dict(uid=10001,gid=10001,mode=0o644)
    save('preflight.json',dict(at=stamp(),status='PASS',manifest_sha256=EXPECTED['runtime-delta.json'],
        states=states,data=records,accounting=accounting,metadata=metadata,provider_calls=0))
    print(json.dumps({'preflight':'PASS','protected_tables':len(records['seals']),'active_runs':0,'outstanding_neurons':300}))


def copy_files(manifest,archive,metadata,roles=None):
    # Docker CLI cp -a rewrites Business archive ownership to Config.User.
    # Reuse the established raw archive transport to preserve the sealed UID/GID.
    sys.path.insert(0,str(ROOT/'.local-tmp/docker-controlled-deployment-step4'))
    import safe_docker
    for f in manifest['files']:
        if roles and f['role'] not in roles:continue
        if f['path'] not in archive.namelist():continue
        raw=archive.read(f['path']);info=tarfile.TarInfo(f['destination'].lstrip('/'))
        for key,value in metadata[f['path']].items():setattr(info,key,value)
        info.size=len(raw);info.mtime=int(time.time())
        buffer=io.BytesIO()
        with tarfile.open(fileobj=buffer,mode='w') as tar:tar.addfile(info,io.BytesIO(raw))
        safe_docker.api('PUT','/containers/'+NAMES[f['role']]+'/archive?path=/&copyUIDGID=false&noOverwriteDirNonDir=true',buffer.getvalue(),binary_tar=True)


def ready():
    for attempt in range(25):
        try:
            status=probe("import httpx,json;r=httpx.get('http://127.0.0.1:8001/health/ready',trust_env=False,timeout=3);print(json.dumps({'status':r.status_code}))")
            if status['status']==200:return
        except RuntimeError:pass
        time.sleep(1)
    raise RuntimeError('Business readiness timeout')


def verify():
    baseline=read(OUT/'preflight.json');manifest=read(BASE/'runtime-delta.json')
    current={n:seal(inspect(n)) for n in baseline['states']}
    for name,before in baseline['states'].items():
        if name!=B:assert current[name]==before,name+' unrelated drift'
        else:assert {k:v for k,v in current[name].items() if k!='started_at'}=={k:v for k,v in before.items() if k!='started_at'}
    for f in manifest['files']:
        raw,meta=file_bytes(NAMES[f['role']],f['destination'])
        assert sha(raw)==f['sha256'] and meta==baseline['metadata'][f['path']]
    data=probe(DATA);assert data['seals']==baseline['data']['seals']
    loaded=probe("import json,httpx,os;r=httpx.get('http://127.0.0.1:8001/internal/atelier/v1/runtime-acceptance-status',headers={'Authorization':'Bearer '+os.environ['LUMIERE_ATELIER_DISPATCH_SECRET']},trust_env=False);assert r.status_code==200;print(json.dumps(r.json()))")
    assert loaded['pid']==1 and all(x['loaded_parity'] for x in loaded['loaded_sources'])
    for x in loaded['loaded_sources']:
        f=next((f for f in manifest['files'] if f['destination']==x['path']),None)
        if f:assert x['sha256']==f['sha256']
    assert loaded['recovery_state']['status']=='ok'
    public=[]
    for path in ('/','/api/health/ready','/ai/health/ready','/assets/js/atelier-management.js?v=20261203payments1'):
        with urllib.request.urlopen('http://127.0.0.1:18080'+path,timeout=15) as response:
            raw=response.read();assert response.status==200
        if path.startswith('/assets/'):
            assert sha(raw)==next(f['sha256'] for f in manifest['files'] if f['role']=='Frontend')
        public.append({'path':path,'status':200})
    ai=probe("import httpx,json,os;from pathlib import Path;r=httpx.get('http://127.0.0.1:8000/internal/atelier/local-acceptance-status',headers={'Authorization':'Bearer '+os.environ['LUMIERE_AI_DIAGNOSTICS_TOKEN']},trust_env=False);assert r.status_code==503;assert not Path(os.environ['LUMIERE_ATELIER_LOCAL_ACCEPTANCE_POLICY_FILE']).exists();print(json.dumps({'local_campaign':503,'effective_policy_absent':True}))",A)
    return dict(at=stamp(),status='PASS_DELTA6_DEPLOYED_DATA_UNCHANGED',states=current,loaded_runtime=loaded,
        file_parity=manifest['files'],public=public,ai_containment=ai,protected_tables_unchanged=len(data['seals']),
        data_after=data,loaded_source_scope='Actual PID1 diagnostic covers its declared modules; other changed modules have verified disk bytes before a fresh worker start plus targeted serving behavior checks. No separate-process import is represented as PID1 memory proof.',
        provider_requests=0,custom_order_enabled=False,frontend_restarted=False,business_restarts=1)


def deploy():
    baseline=read(OUT/'preflight.json');manifest=read(BASE/'runtime-delta.json')
    assert not (OUT/'mutation-started.json').exists(),'Do not repeat a partially completed deployment'
    for name,digest in EXPECTED.items():assert sha((BASE/name).read_bytes())==digest
    assert probe(DATA)['seals']==baseline['data']['seals']
    save('mutation-started.json',{'at':stamp(),'approved_receipt':'approval-receipt.json'})
    try:
        run(['stop','-t','25',B],timeout=35)
        assert not inspect(B)['State']['Running']
        with zipfile.ZipFile(BASE/'source-delta6.zip') as archive:copy_files(manifest,archive,baseline['metadata'])
        run(['start',B]);ready()
        result=verify();save('deployment-result.json',result)
        print(json.dumps({'deployment':result['status'],'Business_restarts':1,'Frontend_restarts':0,'data_tables_unchanged':result['protected_tables_unchanged']}))
    except Exception as error:
        save('deployment-failure.json',{'at':stamp(),'error_type':type(error).__name__,'message':str(error)[:240]})
        if inspect(B)['State']['Running']:run(['stop','-t','25',B])
        with zipfile.ZipFile(BASE/'source-rollback5.zip') as archive:copy_files(manifest,archive,baseline['metadata'])
        run(['start',B]);ready()
        new=next(f for f in manifest['files'] if f['currently_absent'])
        remove_new_file(new)
        assert probe(DATA)['seals']==baseline['data']['seals']
        save('rollback-result.json',{'at':stamp(),'status':'PASS_SEALED_SOURCE_ROLLBACK_DATA_UNCHANGED','no_database_restore':True})
        raise


def remove_new_file(new):
    assert new['destination']=='/srv/backend/app/core/private_routes.py'
    code='from pathlib import Path;import hashlib;p=Path('+repr(new['destination'])+');assert p.is_file() and not p.is_symlink() and hashlib.sha256(p.read_bytes()).hexdigest()=='+repr(new['sha256'])+';p.unlink()'
    run(['exec','-u','0',B,'python','-B','-c',code])


def finish_rollback():
    assert (OUT/'deployment-failure.json').exists() and not (OUT/'rollback-result.json').exists()
    baseline=read(OUT/'preflight.json');manifest=read(BASE/'runtime-delta.json')
    # Restored source bytes are already running. Repair only their metadata and
    # remove the unused newly added file; no further rollback restart is needed.
    for f in manifest['files']:
        raw,_=file_bytes(NAMES[f['role']],f['destination'])
        assert sha(raw)==(f['sha256'] if f['currently_absent'] else f['deployed_sha256'])
    with zipfile.ZipFile(BASE/'source-rollback5.zip') as archive:copy_files(manifest,archive,baseline['metadata'])
    remove_new_file(next(f for f in manifest['files'] if f['currently_absent']))
    for f in manifest['files']:
        raw,meta=file_bytes(NAMES[f['role']],f['destination'],f['currently_absent'])
        assert (sha(raw) if raw else None)==f['deployed_sha256']
        if raw:assert meta==baseline['metadata'][f['path']]
    assert probe(DATA)['seals']==baseline['data']['seals'];ready()
    save('rollback-result.json',{'at':stamp(),'status':'PASS_SEALED_SOURCE_ROLLBACK_DATA_UNCHANGED',
        'source_and_metadata_restored':True,'new_file_removed':True,'no_database_restore':True,
        'cause':'CLI cp -a applied Config.User ownership; raw archive transport preserves original metadata',
        'Business_restarts':2,'Frontend_restarts':0})
    print(json.dumps({'rollback':'PASS','protected_data_unchanged':True,'new_file_absent':True}))


def retry():
    global OUT
    previous=OUT
    assert read(previous/'rollback-result.json')['status']=='PASS_SEALED_SOURCE_ROLLBACK_DATA_UNCHANGED'
    baseline=read(previous/'preflight.json')
    states={n:seal(inspect(n)) for n in baseline['states']}
    for name,old in baseline['states'].items():
        if name==B:assert {k:v for k,v in states[name].items() if k!='started_at'}=={k:v for k,v in old.items() if k!='started_at'}
        else:assert states[name]==old
    baseline['states']=states;baseline['at']=stamp()
    assert probe(DATA)['seals']==baseline['data']['seals']
    OUT=previous/'attempt-2';OUT.mkdir(exist_ok=True)
    save('preflight.json',baseline)
    save('approval-receipt.json',{'inherited_from':'../approval-receipt.json','same_exact_delta6':True,
        'correction':'Archive transport only; no source, destination, config or scope change','observed_at':stamp()})
    deploy()


if __name__=='__main__':
    if sys.argv[1:] == ['--preflight']:preflight()
    elif sys.argv[1:] == ['--deploy']:deploy()
    elif sys.argv[1:] == ['--finish-rollback']:finish_rollback()
    elif sys.argv[1:] == ['--retry-after-rollback']:retry()
    else:raise SystemExit('Specify --preflight or --deploy')
