"""New isolated PostgreSQL fixture DB; no Docker creation/restart or live writes."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from email_runtime_acceptance import SNAPSHOT
OUT=ROOT/'output/local-e2e'
API='lumiere-rebuild-test-business-api-1'
PG='lumiere-rebuild-test-postgres-1'


def docker(*args,data=None):
    r=subprocess.run(['docker',*args],input=data,capture_output=True,encoding='utf-8')
    if r.returncode:raise RuntimeError('Docker operation failed; details suppressed')
    return r.stdout


def containers():
    ids=docker('ps','-aq').split()
    return {c['Id']:dict(name=c['Name'],started=c['State']['StartedAt'],
        status=c['State']['Status'],restarts=c['RestartCount'],
        config_sha256=hashlib.sha256(json.dumps(c['Config'],sort_keys=True).encode()).hexdigest())
        for c in json.loads(docker('inspect',*ids))}


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    before=json.loads(docker('exec','-i',API,'python','-',data=SNAPSHOT))
    baseline=containers()
    name='lumiere_marketing_concurrency_'+uuid4().hex[:12]+'_test'
    (OUT/'database-before.json').write_text(json.dumps(before,indent=2),encoding='utf-8')
    (OUT/'containers-before.json').write_text(json.dumps(baseline,indent=2),encoding='utf-8')
    info=json.loads(docker('inspect',PG))[0]
    env=dict(v.split('=',1) for v in info['Config']['Env'] if '=' in v)
    # A fresh database, not an existing QA or serving DB. No migration or reset.
    docker('exec',PG,'psql','-X','-U',env['POSTGRES_USER'],'-d','postgres',
        '-v','ON_ERROR_STOP=1','-c','CREATE DATABASE '+name)
    (OUT/'isolated-database.json').write_text(json.dumps({'database':name,'retained':True},indent=2))
    worker=(ROOT/'backend/marketing_worker.py').read_text(encoding='utf-8')
    tests=(ROOT/'backend/tests/pg_marketing_concurrency.py').read_text(encoding='utf-8')
    remote="import sys,types,os,hashlib,json; from pathlib import Path\n"
    remote+="os.environ['MARKETING_CONCURRENCY_DATABASE']="+repr(name)+"\n"
    remote+="m=types.ModuleType('marketing_worker');m.__file__='/srv/backend/marketing_worker.py';sys.modules[m.__name__]=m\n"
    remote+="exec(compile("+repr(worker)+",m.__file__,'exec'),m.__dict__)\n"
    remote+="t=types.ModuleType('pg_marketing_concurrency');t.__file__='/srv/backend/tests/pg_marketing_concurrency.py';sys.modules[t.__name__]=t\n"
    remote+="exec(compile("+repr(tests)+",t.__file__,'exec'),t.__dict__)\n"
    remote+="raise SystemExit(t.main())\n"
    r=subprocess.run(['docker','exec','-i',API,'python','-'],input=remote,capture_output=True,encoding='utf-8')
    try:result=json.loads(r.stdout)
    except ValueError:raise RuntimeError('Isolated runner did not produce structured evidence') from None
    (OUT/'postgres-concurrency.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    after=json.loads(docker('exec','-i',API,'python','-',data=SNAPSHOT))
    (OUT/'database-after.json').write_text(json.dumps(after,indent=2),encoding='utf-8')
    current=containers()
    unchanged=baseline==current
    settings=json.loads(docker('exec',API,'python','-c',
        "import json;from app.services.email_settings import setting;print(json.dumps({k:setting(k) for k in ['PASSWORD_RESET_BASE_URL','MARKETING_PUBLIC_BASE_URL','MARKETING_EMAIL_ENABLED']}))"))
    changed=[t for t in before['tables'] if before['tables'][t]!=after['tables'].get(t)]
    summary=dict(success=r.returncode==0 and result['success'] and not changed and unchanged,
        postgres_tests={k:v for k,v in result.items() if k not in ('test_log','evidence')},
        live_database_unchanged=not changed,live_tables_checked=len(after['tables']),changed_tables=changed,
        all_containers_unchanged=unchanged,revision=after['revision'],campaigns=after['campaigns'],
        email_settings=settings,public_website_opened=False,real_email_sent=False,
        worker_activated=False,live_orders_created=0,isolated_fixture_orders_created=0)
    (OUT/'verification.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False))
    if not summary['success']:
        print(result.get('test_log','No test log'))
        raise SystemExit(1)


if __name__=='__main__':main()
