"""Operator acceptance steps; never prints SMTP credentials or reset links.

All Docker operations target the existing Business API. No container creation,
no worker invocation, and no writes to the live database.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / '.local-tmp' / 'email-integration'
CONTAINER = 'lumiere-rebuild-test-business-api-1'
FILES = ['app/services/email_settings.py', 'app/services/email_transport.py',
         'app/services/marketing.py', 'app/routers/password_reset.py', 'loyalty_tasks.py']


def docker(*args, data=None):
    result = subprocess.run(['docker', *args], input=data, capture_output=True, encoding='utf-8')
    if result.returncode:
        raise RuntimeError('Docker step failed; exit code ' + str(result.returncode))
    return result.stdout


SNAPSHOT = r'''
import hashlib,json
from sqlalchemy import text
from app.core.database import engine
with engine.connect() as c:
 c.execute(text('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY'))
 result={'revision':c.scalar(text('select version_num from alembic_version')),'tables':{}}
 tables=c.scalars(text("select tablename from pg_tables where schemaname='public' order by tablename")).all()
 for table in tables:
  quoted=engine.dialect.identifier_preparer.quote(table)
  rows=sorted(c.scalars(text('select to_jsonb(t)::text from '+quoted+' t')).all())
  result['tables'][table]={'count':len(rows),'sha256':hashlib.sha256('\n'.join(rows).encode()).hexdigest()}
 result['campaigns']=[dict(r) for r in c.execute(text("select c.id,c.status,c.target_tier,c.automatic_tier,count(r.id) recipients,coalesce(sum(r.attempt_count),0) attempts from marketing_campaigns c left join campaign_recipients r on r.campaign_id=c.id group by c.id order by c.id")).mappings()]
 result['outbox']=[dict(r) for r in c.execute(text('select campaign_id,delivery_status,attempt_count,count(*) recipients from campaign_recipients group by 1,2,3 order by 1,2,3')).mappings()]
 result['recipient_checks']=[dict(r) for r in c.execute(text("select r.id,r.campaign_id,r.delivery_status,r.attempt_count,u.is_active,u.marketing_opt_in,(u.marketing_token is not null) has_unsubscribe_token from campaign_recipients r join users u on u.id=r.user_id order by r.id")).mappings()]
 result['consent']=dict(c.execute(text("select count(*) customers,count(*) filter(where u.marketing_opt_in) opted_in,count(*) filter(where u.marketing_opt_in and u.is_active) active_opted_in from users u join roles r on r.id=u.role_id where r.name='customer'")).mappings().one())
 result['ledger_mismatches']=c.scalar(text('select count(*) from loyalty_accounts a where a.total_points<>(select coalesce(sum(t.qualifying_delta),0) from loyalty_transactions t where t.user_id=a.user_id) or a.available_points<>(select coalesce(sum(t.points_delta),0) from loyalty_transactions t where t.user_id=a.user_id)'))
 c.rollback()
 print(json.dumps(result,default=str))
'''


def snapshot(label):
    result = json.loads(docker('exec', '-i', CONTAINER, 'python', '-', data=SNAPSHOT))
    (EVIDENCE / (label + '.json')).write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in result.items() if k != 'tables'}, ensure_ascii=True))
    if label == 'after':
        before = json.loads((EVIDENCE / 'before.json').read_text())
        changed = [t for t in before['tables'] if before['tables'][t] != result['tables'].get(t)]
        print(json.dumps({'changed_tables': changed}))


def deploy():
    # Full deployed source backup, including files absent from the base image.
    backup = EVIDENCE / 'runtime-before'
    if backup.exists():
        raise RuntimeError('Backup already exists; refusing to overwrite evidence')
    backup.mkdir()
    docker('cp', CONTAINER + ':/srv/backend', str(backup / 'backend'))
    docker('cp', CONTAINER + ':/srv/shared', str(backup / 'shared'))
    for name in FILES:
        docker('cp', str(ROOT / 'backend' / name), CONTAINER + ':/srv/backend/' + name)
    # Read only the email whitelist, never pass credentials in argv or stdout.
    from dotenv import dotenv_values
    sys.path.insert(0, str(ROOT / 'backend'))
    from app.services.email_settings import KEYS
    local = dotenv_values(ROOT / '.env', interpolate=False)
    values = {k: local[k] for k in KEYS if local.get(k)}
    required = ('SMTP_HOST', 'SMTP_USER', 'SMTP_PASSWORD')
    if not all(values.get(k) for k in required):
        raise RuntimeError('Required local SMTP settings missing')
    values.update(MARKETING_EMAIL_ENABLED='false', PASSWORD_RESET_DEMO_MODE='false')
    values.setdefault('SMTP_PORT', '587')
    values.setdefault('SMTP_FROM', 'lumiere.clientcare@gmail.com')
    values.setdefault('PASSWORD_RESET_BASE_URL', 'http://localhost:18080')
    write = "import os,sys,json; from pathlib import Path; v=json.load(sys.stdin); p=Path('/srv/backend/.smtp.env'); fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600); f=os.fdopen(fd,'w'); f.write(''.join(k+'='+chr(39)+x.replace(chr(92),chr(92)*2).replace(chr(39),chr(92)+chr(39))+chr(39)+'\\n' for k,x in v.items())); f.close(); os.chown(p,10001,10001); os.chmod(p,0o600)"
    docker('exec', '-i', '-u', '0', CONTAINER, 'python', '-c', write, data=json.dumps(values))
    docker('restart', CONTAINER)
    print('Runtime source and private email configuration deployed; container restarted without recreation.')


GMAIL = r'''
import json
from email.message import EmailMessage
from app.services.email_settings import setting,sender
from app.services.email_transport import configured,send
assert configured()
assert setting('SMTP_HOST')=='smtp.gmail.com'
assert setting('SMTP_USER')=='lumiere.clientcare@gmail.com'
assert setting('MARKETING_EMAIL_ENABLED','false')=='false'
message=EmailMessage()
message['From']=sender()
message['To']='lumiere.clientcare@gmail.com'
message['Subject']='[LUMIERE TEST] LUMIÈRE Fine Jewelry — SMTP Backend'
message.set_content('Kiểm thử Gmail SMTP từ Business API LUMIÈRE Fine Jewelry.\nSTARTTLS, xác thực và tiếng Việt UTF-8.\nĐây là email tự kiểm tra, không thuộc chiến dịch cũ và không chứa token đặt lại mật khẩu.\nLiên hệ: lumiere.clientcare@gmail.com')
send(message)
print(json.dumps({'smtp_accepted':True,'messages':1,'recipient':'lumiere.clientcare@gmail.com','inbox_confirmed':False}))
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('step', choices=['before', 'deploy', 'gmail', 'after', 'verify'])
    args = parser.parse_args()
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    if args.step in {'before', 'after'}:
        snapshot(args.step)
    elif args.step == 'deploy':
        deploy()
    elif args.step == 'verify':
        remote = json.loads(docker('exec', '-i', CONTAINER, 'python', '-', data=
            "import hashlib,json; from pathlib import Path; names=" + repr(FILES) +
            "; print(json.dumps({n:hashlib.sha256((Path('/srv/backend')/n).read_bytes()).hexdigest() for n in names}))"))
        matches = {n: remote[n] == hashlib.sha256((ROOT / 'backend' / n).read_bytes()).hexdigest() for n in FILES}
        before = json.loads((EVIDENCE / 'before.json').read_text())
        after = json.loads((EVIDENCE / 'after.json').read_text())
        result = {'runtime_files_match_source': matches,
            'database_tables_checked': len(before['tables']),
            'database_unchanged': before['tables'] == after['tables'],
            'revision': after['revision'], 'ledger_mismatches': after['ledger_mismatches'],
            'gmail': json.loads((EVIDENCE / 'gmail-result.json').read_text()),
            'marketing_worker_activated': False}
        (EVIDENCE / 'verification.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
        print(json.dumps(result))
        if not all(matches.values()) or not result['database_unchanged']:
            raise RuntimeError('Verification did not pass')
    else:
        # Reserve before SMTP, never retry an uncertain acceptance automatically.
        marker = EVIDENCE / 'gmail-attempt-reserved.json'
        with marker.open('x') as f:
            json.dump({'maximum_messages': 1, 'reserved': True}, f)
        output = docker('exec', '-i', CONTAINER, 'python', '-', data=GMAIL)
        (EVIDENCE / 'gmail-result.json').write_text(output, encoding='utf-8')
        print(output)


if __name__ == '__main__':
    main()
