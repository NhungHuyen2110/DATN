"""Existing-container Local acceptance. Never sends email or mutates live users."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / '.local-tmp/password-reset-local'
API = 'lumiere-rebuild-test-business-api-1'
FRONT = 'lumiere-rebuild-test-frontend-1'
FILES = [
    (API, 'backend/app/routers/password_reset.py', '/srv/backend/app/routers/password_reset.py'),
    (FRONT, 'frontend/assets/js/forgot-password-flow.js', '/usr/share/nginx/html/assets/js/forgot-password-flow.js'),
    (FRONT, 'frontend/assets/js/site.js', '/usr/share/nginx/html/assets/js/site.js'),
]


def docker(*args, data=None):
    r = subprocess.run(['docker', *args], input=data, capture_output=True, encoding='utf-8')
    if r.returncode:
        raise RuntimeError('Docker acceptance step failed: ' + r.stderr[:500])
    return r.stdout


SNAPSHOT = """
import hashlib,json
from sqlalchemy import text
from app.core.database import engine
result={}
with engine.connect() as c:
 c.execute(text('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY'))
 for table in ('users','user_sessions','password_reset_tokens','marketing_campaigns','campaign_recipients'):
  rows=sorted(c.scalars(text('select to_jsonb(t)::text from '+table+' t')).all())
  result[table]={'count':len(rows),'sha256':hashlib.sha256('\\n'.join(rows).encode()).hexdigest()}
 assert c.scalar(text("select count(*) from users where email='reset-probe-never-registered@example.com'"))==0
 c.rollback()
print(json.dumps(result))
"""

CHECK = """
import json,smtplib,ssl,hashlib,os
from pathlib import Path
from sqlalchemy import inspect
from app.core.database import engine
from app.services.email_settings import setting,origin
from app.services.email_transport import configured
from app.routers.password_reset import _GENERIC_MESSAGE
assert configured()
assert setting('SMTP_HOST')=='smtp.gmail.com'
assert setting('PASSWORD_RESET_DEMO_MODE','false').lower()=='false'
assert setting('MARKETING_EMAIL_ENABLED','false').lower()=='false'
assert origin(setting('PASSWORD_RESET_BASE_URL'),allow_local=True)=='http://localhost:18080'
assert {'id','user_id','token_hash','expires_at','used_at'} <= {c['name'] for c in inspect(engine).get_columns('password_reset_tokens')}
workers=[]
for p in Path('/proc').glob('[0-9]*/cmdline'):
 try:
  args=p.read_bytes().split(b'\\0')
  if any(b'marketing_worker' in a or b'loyalty_tasks' in a for a in args[:2]): workers.append(p.parent.name)
 except (OSError,PermissionError): pass
assert not workers
try:
 with smtplib.SMTP(setting('SMTP_HOST'),int(setting('SMTP_PORT','587')),timeout=15) as client:
  client.starttls(context=ssl.create_default_context())
  client.login(setting('SMTP_USER'),setting('SMTP_PASSWORD'))
  assert client.noop()[0]==250
except Exception:
 raise RuntimeError('Runtime SMTP handshake/authentication failed; details withheld') from None
print(json.dumps({'smtp_configured':True,'gmail_tls_auth_noop':True,'smtp_messages_sent':0,'demo':False,'marketing_enabled':False,'marketing_workers_in_api':len(workers),'origin':setting('PASSWORD_RESET_BASE_URL'),'token_schema_ready':True,'generic_message':_GENERIC_MESSAGE}))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('step', choices=['before', 'deploy', 'check', 'after'])
    step = parser.parse_args().step
    OUT.mkdir(exist_ok=True)
    if step in ('before', 'after'):
        result = json.loads(docker('exec', '-i', API, 'python', '-', data=SNAPSHOT))
        (OUT / (step + '-database.json')).write_text(json.dumps(result, indent=2))
        if step == 'after':
            before = json.loads((OUT / 'before-database.json').read_text())
            unchanged = before == result
            print(json.dumps({'live_account_reset_and_marketing_tables_unchanged': unchanged}))
            assert unchanged
        else:
            print('Live account/reset/marketing fingerprints saved; probe email confirmed absent.')
    elif step == 'deploy':
        backup = OUT / 'runtime-before'
        backup.mkdir()  # Never overwrite rollback files.
        for container, local, remote in FILES:
            target = backup / local
            target.parent.mkdir(parents=True, exist_ok=True)
            docker('cp', container + ':' + remote, str(target))
        for container, local, remote in FILES:
            docker('cp', str(ROOT / local), container + ':' + remote)
        docker('restart', API)
        print('Three source files deployed; existing API restarted, no recreation.')
    else:
        result = json.loads(docker('exec', '-i', API, 'python', '-', data=CHECK))
        matches = {}
        for container, local, remote in FILES:
            deployed_hash = docker('exec', container, 'sha256sum', remote).split()[0]
            matches[local] = deployed_hash == hashlib.sha256((ROOT / local).read_bytes()).hexdigest()
        result['runtime_source_matches'] = matches
        assert all(matches.values())
        (OUT / 'runtime-check.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        print(json.dumps(result))


if __name__ == '__main__':
    main()
