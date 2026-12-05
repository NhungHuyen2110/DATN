"""Exact approved Delta3-v3 only; one deployment restart and at most one rollback.

No provider I/O, configuration, database/schema writes or archive reconstruction.
"""
from datetime import datetime,timezone,timedelta
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import time
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import deploy_atelier_business_delta6 as old
import verify_atelier_cold_start_rollover as audit
from seal_atelier_continuation import ASSETS

OUT=ROOT/'.local-tmp/atelier-prompt07'
SEAL=ROOT/'.local-tmp/atelier-continuation-20261204/sealed-delta3-v3'
APPROVAL=Path('C:/Users/ADMIN/.codex/attachments/8bc76944-73e4-48b1-917a-5784f39b02b8/Pasted text.txt')
EXPECTED={'manifest.json':'9a962d2bd409df2ac7838d095046cc624e3fa702add752e3c610b90fca8cd9cb',
          'source3.tar':'65ce674834e86f1329aba869074ec441a52278564061272828c3a03fab6e26a4',
          'rollback3.tar':'297f6bc805b7e21e1033d6fa67f94d5d8acb955383e822466bff2cc424552717'}
FILES={'backend/app/services/atelier_orders.py':'47a2dc234411572017947f17e82c94c49c5f7c3637c41720997e577b9ced0eaf',
       'backend/app/services/sepay.py':'fc2684c18b63ddfe1299d051b7ae88b591e74d5181a6f4a5f19909d15203a6f9',
       'backend/app/services/atelier_pricing.py':'c48d2a310a42c94731142fa177b1ec515714a638820ca9bcf81d3cc74740f110'}
B=audit.IDENTITIES['Business']


def stamp():return datetime.now(timezone(timedelta(hours=7))).isoformat()
def save(name,value):
    OUT.mkdir(exist_ok=True,parents=True)
    with (OUT/name).open('x',encoding='utf-8') as stream:json.dump(value,stream,ensure_ascii=False,indent=2)


def sealed():
    for name,digest in EXPECTED.items():assert old.sha((SEAL/name).read_bytes())==digest,name+' hash mismatch'
    manifest=old.read(SEAL/'manifest.json')
    assert {f['path']:f['sha256'] for f in manifest['files']}==FILES
    for archive_name,field in (('source3.tar','sha256'),('rollback3.tar','rollback_sha256')):
        with tarfile.open(SEAL/archive_name) as archive:
            members=archive.getmembers()
            assert len(members)==3 and {m.name for m in members}=={f['destination'].lstrip('/') for f in manifest['files']}
            for member in members:
                assert member.isfile() and not member.issym() and not member.islnk()
                f=next(f for f in manifest['files'] if f['destination'].lstrip('/')==member.name)
                assert f['destination']=='/srv/'+f['path']
                assert old.sha(archive.extractfile(member).read())==f[field]
                assert all(getattr(member,key)==value for key,value in f['metadata'].items())
    for f in manifest['files']:assert old.sha((ROOT/f['path']).read_bytes())==f['sha256']
    return manifest


def actual_file(f):
    raw=audit.docker('cp',B+':'+f['destination'],'-')
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        members=archive.getmembers();assert len(members)==1 and members[0].isfile()
        member=members[0]
        return {'sha256':old.sha(archive.extractfile(member).read()),
                'metadata':{key:getattr(member,key) for key in ('uid','gid','mode','mtime')}}


def source_parity(manifest,field):
    result={f['path']:actual_file(f) for f in manifest['files']}
    for f in manifest['files']:
        assert result[f['path']]['sha256']==f[field],f['path']+' byte mismatch'
        assert result[f['path']]['metadata']==f['metadata'],f['path']+' metadata mismatch'
    return result


def states():
    running=audit.docker('ps','-q','--no-trunc').decode().split()
    assert len(running)==7 and all(any(i.startswith(expected) for i in running) for expected in audit.IDENTITIES.values())
    result={}
    for role,ident in audit.IDENTITIES.items():
        value=old.inspect(ident)
        assert value['State']['Running'] and not value['State']['Restarting']
        assert value['State'].get('Health',{}).get('Status') in (None,'healthy')
        result[role]=old.seal(value)
    return result


def contained():
    result={}
    for role in ('Business','AI'):
        result[role]=audit.probe(audit.IDENTITIES[role],r'''
import os,json
from pathlib import Path
root=os.getenv('LUMIERE_ATELIER_LOCAL_ACCEPTANCE_ROOT')
campaigns=[p for p in Path(root).iterdir() if p.is_dir() and p.name.startswith('local-ai-')] if root else []
if root:assert len(campaigns)==2 and all((p/'CLOSED').exists() for p in campaigns)
assert not Path(os.environ['LUMIERE_ATELIER_LOCAL_ACCEPTANCE_POLICY_FILE']).exists()
print(json.dumps({'closed_campaigns':len(campaigns),'effective_policy_absent':True}))
''')
    return result


def delta6(field='rollback_sha256'):
    # Delta3 intentionally supersedes atelier_orders.py from Delta6. Preserve
    # the other five files exactly; do not compare this approved overlap to old bytes.
    assert field in ('sha256','rollback_sha256')
    manifest=old.read(ROOT/'.local-tmp/atelier-business-e2e/runtime-delta.json')
    metadata=old.read(ROOT/'.local-tmp/atelier-business-serving/preflight.json')['metadata']
    approved={f['path']:f for f in sealed()['files']}
    result=[]
    for f in manifest['files']:
        raw,actual=old.file_bytes(audit.IDENTITIES[f['role']],f['destination'])
        expected=approved[f['path']][field] if f['path'] in approved else f['sha256']
        assert old.sha(raw)==expected,f['path']+' Delta6/approved-overlap byte mismatch'
        assert actual==metadata[f['path']],f['path']+' Delta6 metadata mismatch'
        result.append({'path':f['path'],'sha256':old.sha(raw),'metadata':actual,
                       'approved_delta3_overlap':f['path'] in approved})
    return result


def public():
    result=[]
    for path in ('/','/api/health/ready','/ai/health/ready'):
        with urllib.request.urlopen('http://127.0.0.1:18080'+path,timeout=12) as response:
            assert response.status==200
        result.append({'path':path,'status':200})
    return result


def diagnostic_parity(baseline):
    value={role:audit.diagnostic(role) for role in ('Business','AI')}
    for role,status in value.items():
        assert status['pid']==1 and all(row['loaded_parity'] for row in status['loaded_sources'])
        assert status['loaded_sources']==baseline[role]['loaded_sources']
        assert status['flags']==baseline[role]['flags']
        assert all(status['flags'][key]=='false' for key in ('PERSISTENT_GENERATION','IMAGE_GENERATION','PERSISTENT_DISPATCH'))
    assert value['Business']['flags']['CUSTOM_ORDER']=='false'
    assert value['Business']['recovery_state']['status']=='ok'
    return value


def preflight():
    assert not (OUT/'preflight.json').exists()
    manifest=sealed()
    current=states()
    inherited=old.read(ROOT/'.local-tmp/atelier-continuation-20261204/attempt-2/runtime-before.json')['seals']
    assert current==inherited,'Runtime drift since Prompt06'
    source=source_parity(manifest,'rollback_sha256')
    data=audit.probe(B,old.DATA)
    previous=old.read(ROOT/'.local-tmp/atelier-continuation-20261204/final-readonly.json')['data']['seals']
    resolution=old.read(OUT/'session-drift-resolution.json')
    assert resolution['status']=='PASS_VALID_LOGOUT_LOGIN_SESSION_LIFECYCLE_CORROBORATED'
    assert resolution['exact_previous_checkpoint_reconstruction'] and resolution['52_other_sessions_exactly_unchanged']
    assert resolution['in_place_owner_role_token_expiry_updates']==0
    assert set(data['seals'])==set(previous) and len(previous)==36
    assert all(data['seals'][table]==previous[table] for table in previous if table!='user_sessions')
    session=data['seals']['user_sessions'];prior_session=previous['user_sessions']
    assert prior_session['sha256']==resolution['before_sha256']
    assert session['sha256']==resolution['accepted_current_sha256']
    assert session['rows']==prior_session['rows']==53
    assets=audit.probe(B,ASSETS)
    baseline={role:audit.diagnostic(role) for role in ('Business','AI')}
    loaded=diagnostic_parity(baseline)
    result={'at':stamp(),'status':'PASS_EXACT_DELTA3_PREFLIGHT','states':current,'source':source,'data':data,
            'assets':assets,'loaded':loaded,'delta6':delta6(),'public':public(),'containment':contained(),
            'accounting':audit.probe(B,audit.ACCOUNTING),
            'loaded_scope':'Existing PID1 diagnostic covers its declared modules, not the three Delta3 modules. Exact rollback disk bytes/metadata, unchanged start/config and read-only serving behavior establish the baseline within this explicit limitation.',
            'session_baseline_resolution':{'path':str((OUT/'session-drift-resolution.json').relative_to(ROOT)),
                'sha256':old.sha((OUT/'session-drift-resolution.json').read_bytes()),
                'scope':'user_sessions only; exact recovered logout/login delta; other35 tables match Prompt06'},
            'provider_payment_calls':0,'runtime_mutations':0}
    save('approval-receipt.json',{'at':stamp(),'actor':'authenticated operator in this conversation',
        'source':'Prompt07 attached request sectionIII','attachment_sha256':old.sha(APPROVAL.read_bytes()),
        'manifest_sha256':EXPECTED['manifest.json'],'deployment_restarts_allowed':1,'rollback_restarts_allowed':1,
        'configuration_schema_activation_approved':False})
    save('preflight.json',result)
    print(json.dumps({'preflight':result['status'],'protected_tables':len(data['seals']),'images':len(assets['images'])}))


def install(archive):
    assert archive in ('source3.tar','rollback3.tar')
    raw=(SEAL/archive).read_bytes();assert old.sha(raw)==EXPECTED[archive]
    sys.path.insert(0,str(ROOT/'.local-tmp/docker-controlled-deployment-step4'))
    import safe_docker
    safe_docker.api('PUT','/containers/'+B+'/archive?path=/&copyUIDGID=false&noOverwriteDirNonDir=true',raw,binary_tar=True)


def ready():
    for attempt in range(35):
        try:
            check=audit.probe(B,"import json,httpx;r=httpx.get('http://127.0.0.1:8001/health/ready',trust_env=False,timeout=2);print(json.dumps({'status':r.status_code}))")
            state=old.inspect(B)['State']
            if check['status']==200 and state.get('Health',{}).get('Status') in (None,'healthy'):return
        except (RuntimeError,ValueError):pass
        time.sleep(1)
    raise RuntimeError('Business readiness timeout')


def verify(field='sha256'):
    before=old.read(OUT/'preflight.json')
    manifest=sealed();sources=source_parity(manifest,field)
    current=states()
    for role,state in current.items():
        if role!='Business':assert state==before['states'][role],role+' drift'
        else:
            stable=lambda d:{k:v for k,v in d.items() if k!='started_at'}
            assert stable(state)==stable(before['states'][role]) and state['started_at']!=before['states'][role]['started_at']
    loaded=diagnostic_parity(before['loaded'])
    data=audit.probe(B,old.DATA);assert data['seals']==before['data']['seals']
    assets=audit.probe(B,ASSETS);assert assets==before['assets']
    return {'at':stamp(),'status':'PASS_EXACT_DELTA3_DEPLOYED_READONLY_SERVING' if field=='sha256' else 'PASS_EXACT_ROLLBACK',
            'states':current,'source':sources,'loaded':loaded,'data':data,'assets':assets,
            'delta6':delta6(field),'public':public(),'containment':contained(),'accounting':audit.probe(B,audit.ACCOUNTING),
            'source_load_evidence':'Verified exact files/metadata installed while stopped before fresh PID1 start. Existing PID1 diagnostic proves declared unchanged modules only; no separate-process import claimed as direct memory attestation for Delta3.',
            'all_36_tables_unchanged':len(data['seals'])==36,'provider_payment_webhook_calls':0,
            'new_order_or_payment_session':0,'configuration_schema_changes':0,'other_service_restarts':0}


def deploy():
    assert not (OUT/'mutation-started.json').exists(),'No retry after mutation/rollback'
    before=old.read(OUT/'preflight.json');manifest=sealed()
    assert states()==before['states']
    assert audit.probe(B,old.DATA)['seals']==before['data']['seals']
    source_parity(manifest,'rollback_sha256')
    save('mutation-started.json',{'at':stamp(),'source_archive_sha256':EXPECTED['source3.tar']})
    try:
        audit.docker('stop','-t','25',B)
        assert not old.inspect(B)['State']['Running']
        install('source3.tar')
        installed=source_parity(manifest,'sha256');save('installed-before-start.json',installed)
        audit.docker('start',B);ready()
        result=verify();result.update(deployment_restarts=1,rollback_restarts=0)
        save('deployment-result.json',result)
        print(json.dumps({'deployment':result['status'],'Business_restarts':1,'other_service_restarts':0,'data_unchanged':True}))
    except Exception as error:
        save('deployment-failure.json',{'at':stamp(),'error_type':type(error).__name__,'message':str(error)[:180],
                                       'automatic_deployment_retry_forbidden':True})
        try:
            if old.inspect(B)['State']['Running']:audit.docker('stop','-t','25',B)
            install('rollback3.tar');source_parity(manifest,'rollback_sha256')
            audit.docker('start',B);ready()
            rollback=verify('rollback_sha256');rollback.update(deployment_restarts=1,rollback_restarts=1)
            save('rollback-result.json',rollback)
        except Exception as rollback_error:
            save('rollback-failure.json',{'at':stamp(),'error_type':type(rollback_error).__name__,
                                         'message':str(rollback_error)[:180],'no_more_restarts':True})
        raise


if __name__=='__main__':
    if sys.argv[1:]==['--preflight']:preflight()
    elif sys.argv[1:]==['--deploy']:deploy()
    elif sys.argv[1:]==['--verify']:
        result=verify();save('post-acceptance-readonly.json',result);print(json.dumps({'verification':result['status']}))
    else:raise SystemExit('Use --preflight, --deploy or --verify')
