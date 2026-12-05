"""Operator-controlled 0018 -> corrected0019 window; no application deployment.

Requires passing combined test receipt with exact tested source hashes. Captures
a fresh native pg_dump, verifies its full decoding, and checks the existing
verified restore path for the same serving DB. Never restores into serving DB.
Runs only revision0019 through Alembic in a temporary migration directory;
bounded transactional DDL and Alembic metadata are the only production writes.
"""
import argparse
import base64
import hashlib
import json
from pathlib import Path
import subprocess
from datetime import datetime, timezone
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT/'docs/ATELIER_DATABASE_FOUNDATION_RESULT.json'
BUSINESS = 'lumiere-business-candidate-step4-20261202'
POSTGRES = 'lumiere-rebuild-test-postgres-1'
AI = 'lumiere-ai-a1-scope-rebind-20261202'
EXPECTED_DB = 'lumiere_test_original_data'
MIGRATION = ROOT/'backend/alembic/versions/20261203_0019_atelier_foundation.py'


def run(args, *, content=None, output=None, timeout=60):
    value = subprocess.run(args, input=content, stdout=output or subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if value.returncode:
        raise RuntimeError('Controlled operation rejected; no automatic retry')
    return value.stdout


def runtime(source, payload=None):
    return json.loads(run(['docker','exec','-i',BUSINESS,'python','-c',source],
                          content=json.dumps(payload).encode() if payload else None))


PREFLIGHT = r'''
import json
from sqlalchemy import text
from app.core.database import engine
with engine.connect() as c, c.begin():
    c.execute(text('SET TRANSACTION READ ONLY'))
    value = dict(database=c.scalar(text('SELECT current_database()')),
        revision=c.scalar(text('SELECT version_num FROM public.alembic_version')),
        schema=c.scalar(text('SELECT current_schema()')),
        version=c.scalar(text("SELECT current_setting('server_version_num')::int")),
        tables=c.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'")),
        existing_new_tables=c.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename IN ('atelier_designs','atelier_generation_runs','atelier_ai_usage')")))
print(json.dumps(value))
'''


UPGRADE = r'''
import base64,hashlib,json,pathlib,shutil,sys,tempfile
from alembic import command
from alembic.config import Config
from sqlalchemy import text
import app.core.database as database
body=json.load(sys.stdin)
source=base64.b64decode(body['source'])
assert hashlib.sha256(source).hexdigest()==body['sha256']
with tempfile.TemporaryDirectory(prefix='atelier-migration-0019-') as temporary:
    directory=pathlib.Path(temporary)/'alembic'
    shutil.copytree(pathlib.Path(database.__file__).resolve().parents[2]/'alembic',directory)
    (directory/'versions'/'20261203_0019_atelier_foundation.py').write_bytes(source)
    config=Config();config.set_main_option('script_location',str(directory))
    with database.engine.connect() as c:
        with c.begin():
            c.execute(text("SET LOCAL search_path TO public, pg_catalog"))
            c.execute(text("SET LOCAL lock_timeout TO '3s'"))
            c.execute(text("SET LOCAL statement_timeout TO '30s'"))
            c.execute(text("SET LOCAL idle_in_transaction_session_timeout TO '60s'"))
            c.execute(text('SELECT pg_advisory_xact_lock(202612030019)'))
            assert c.scalar(text('SELECT current_database()'))==body['database']
            assert c.scalar(text('SELECT current_schema()'))=='public'
            assert c.scalar(text('SELECT version_num FROM public.alembic_version'))=='20261201_0018'
            assert c.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'"))==33
            assert c.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public' AND tablename IN ('atelier_designs','atelier_generation_runs','atelier_ai_usage')"))==0
            config.attributes['connection']=c
            command.upgrade(config,'20261203_0019')
            assert c.scalar(text('SELECT version_num FROM public.alembic_version'))=='20261203_0019'
            assert c.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'"))==36
            names=c.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename IN ('atelier_designs','atelier_generation_runs','atelier_ai_usage') ORDER BY tablename")).all()
            assert len(names)==3
            triggers=c.scalar(text("SELECT count(*) FROM pg_trigger t JOIN pg_class r ON r.oid=t.tgrelid JOIN pg_namespace n ON n.oid=r.relnamespace WHERE n.nspname='public' AND r.relname IN ('atelier_designs','atelier_generation_runs','atelier_ai_usage') AND NOT t.tgisinternal"))
            assert triggers==6
            checks=c.scalars(text("SELECT conname FROM pg_constraint c JOIN pg_class r ON r.oid=c.conrelid JOIN pg_namespace n ON n.oid=r.relnamespace WHERE n.nspname='public' AND conname IN ('ck_atelier_official_price','ck_atelier_submission_complete','fk_atelier_selected_run','uq_atelier_usage_run','ck_atelier_unknown_hold','ck_atelier_dispatch_claim') ORDER BY conname")).all()
            assert len(checks)==6
            definition=c.scalar(text("SELECT pg_get_functiondef(p.oid) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname='atelier_design_guard'"))
            assert 'Official price is write-once at approval' in definition
            predicate=c.scalar(text("SELECT pg_get_expr(i.indpred,i.indrelid) FROM pg_index i JOIN pg_class r ON r.oid=i.indexrelid JOIN pg_namespace n ON n.oid=r.relnamespace WHERE n.nspname='public' AND r.relname='uq_atelier_active_run_user'"))
            assert 'unknown' in predicate
        # Re-read after the actual commit. No synthetic fixture DML is issued.
        with c.begin():
            c.execute(text('SET TRANSACTION READ ONLY'))
            assert c.scalar(text('SELECT version_num FROM public.alembic_version'))=='20261203_0019'
    print(json.dumps(dict(applied=True,revision='20261203_0019',tables=36,new_tables=names,
        targeted_constraints=checks,triggers=triggers,search_path='public, pg_catalog',
        lock_timeout_seconds=3,statement_timeout_seconds=30,application_deployed=False)))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply-approved-0019',action='store_true',required=True)
    args=parser.parse_args()
    report=json.loads(REPORT.read_text(encoding='utf-8'))
    tests=report['persistence_admission_checkpoint']
    if tests['tests_run']<14 or tests['errors'] or tests['failures'] or not tests['schema_cleanup_complete']:
        raise RuntimeError('Mandatory targeted test gate failed')
    for name, expected in tests['source_sha256'].items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=expected:
            raise RuntimeError('Tested source changed; migration window closed')
    before=runtime(PREFLIGHT)
    if before != {'database':EXPECTED_DB,'revision':'20261201_0018','schema':'public','version':170011,'tables':33,'existing_new_tables':0}:
        raise RuntimeError('Serving identity/revision/baseline preflight failed')
    disabled=json.loads(run(['docker','exec',AI,'python','-c',
        "import json,os,sys,pathlib; sys.path.insert(0,str(pathlib.Path.cwd().parent)); import atelier_generation as a; print(json.dumps({'live':a.LIVE_GENERATION_VALIDATED,'persistent':os.getenv('LUMIERE_ATELIER_PERSISTENT_DISPATCH_ENABLED')=='true'}))"]))
    if disabled['live'] or disabled['persistent']:
        raise RuntimeError('Production generation must remain disabled')
    archive=Path(json.loads((ROOT/'.local-tmp/loyalty-local-predeploy/active.json').read_text())['directory'])
    restore_manifest=json.loads((archive/'manifest.json').read_text())
    if not restore_manifest.get('restore_verified') or restore_manifest.get('database')!=EXPECTED_DB:
        raise RuntimeError('Verified recovery path for this database is missing')
    window=ROOT/'.local-tmp'/('atelier-migration-0019-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
    window.mkdir(exist_ok=False)
    backup=window/'pre-0019.dump'
    # Native local-socket authentication; no credentials printed or supplied to tests.
    role=run(['docker','exec',POSTGRES,'printenv','POSTGRES_USER']).decode().strip()
    with backup.open('xb') as output:
        run(['docker','exec',POSTGRES,'pg_dump','-U',role,'-d',EXPECTED_DB,'-Fc','--no-owner','--no-acl','--lock-wait-timeout=3000'],output=output,timeout=90)
    data=backup.read_bytes()
    toc=run(['docker','exec','-i',POSTGRES,'pg_restore','--list'],content=data).decode()
    if len([line for line in toc.splitlines() if ' TABLE public ' in line])!=33:
        raise RuntimeError('Backup table inventory does not match verified baseline')
    run(['docker','exec','-i',POSTGRES,'pg_restore','--file=/dev/null'],content=data,timeout=90)
    if runtime(PREFLIGHT)!=before:
        raise RuntimeError('Revision/schema drifted during backup')
    backup_evidence={'file':str(backup.relative_to(ROOT)),'sha256':hashlib.sha256(data).hexdigest(),
        'bytes':len(data),'native_pg_dump_custom':True,'full_archive_decode_verified':True,'table_entries':33,
        'existing_actual_restore_path_verified':True,'restore_manifest':str(archive/'manifest.json'),
        'fresh_archive_restored_to_database':False}
    report['controlled_production_migration']={'applied':False,'preflight':before,'backup':backup_evidence}
    REPORT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    source=MIGRATION.read_bytes()
    result=runtime(UPGRADE,{'source':base64.b64encode(source).decode(),'sha256':hashlib.sha256(source).hexdigest(),'database':EXPECTED_DB})
    # Record committed migration before health checks, so a health failure cannot
    # incorrectly report that a committed schema was rolled back.
    report['controlled_production_migration'].update(result)
    REPORT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    with urllib.request.urlopen('http://127.0.0.1:18080/',timeout=10) as response:
        result['homepage_http']=response.status
    health=json.loads(run(['docker','exec',BUSINESS,'python','-c',
        "import json,urllib.request; r=urllib.request.urlopen('http://127.0.0.1:8001/health',timeout=5); print(json.dumps({'http':r.status,'healthy':json.load(r).get('status')=='healthy'}))"]))
    if result['homepage_http']!=200 or health!={'http':200,'healthy':True}:
        raise RuntimeError('Post-migration health check failed; retain data and investigate')
    result['business_health']=health
    report['controlled_production_migration'].update(result)
    REPORT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(result))


if __name__=='__main__':
    main()
