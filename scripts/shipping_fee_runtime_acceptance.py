"""Deploy shipping-only changes to existing containers; never write live DB data."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / '.local-tmp/shipping-fee-20261130'
API = 'lumiere-rebuild-test-business-api-1'
FRONT = 'lumiere-rebuild-test-frontend-1'
FILES = [(API, 'backend/app/services/shipping.py', '/srv/backend/app/services/shipping.py')]
FILES += [(FRONT, 'frontend/assets/js/' + n, '/usr/share/nginx/html/assets/js/' + n)
          for n in ('site.js', 'checkout-rewards.js', 'backend-console.js', 'app.js')]
FILES += [(FRONT, 'frontend/assets/css/site.css', '/usr/share/nginx/html/assets/css/site.css')]


def docker(*args, data=None):
    r = subprocess.run(['docker', *args], input=data, capture_output=True, encoding='utf-8')
    if r.returncode:
        raise RuntimeError('Docker shipping step failed: ' + r.stderr[:400])
    return r.stdout


SNAPSHOT = r'''
import hashlib,json
from sqlalchemy import text
from app.core.database import engine
result={'tables':{}}
with engine.connect() as c:
 c.execute(text('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY'))
 result['revision']=c.scalar(text('select version_num from alembic_version'))
 for table in c.scalars(text("select tablename from pg_tables where schemaname='public' order by tablename")).all():
  quoted=engine.dialect.identifier_preparer.quote(table)
  rows=sorted(c.scalars(text('select to_jsonb(t)::text from '+quoted+' t')).all())
  result['tables'][table]={'count':len(rows),'sha256':hashlib.sha256('\n'.join(rows).encode()).hexdigest()}
 c.rollback()
print(json.dumps(result))
'''


def protected():
    paths = ['/srv/backend/.smtp.env', '/srv/backend/app/routers/password_reset.py',
             '/srv/backend/app/services/email_settings.py', '/srv/backend/app/services/email_transport.py',
             '/srv/backend/app/services/loyalty.py', '/srv/backend/app/core/loyalty_policy.py',
             '/srv/backend/app/services/sepay.py']
    code = "import hashlib,json;from pathlib import Path;paths=" + repr(paths) + ";print(json.dumps({n:hashlib.sha256(Path(n).read_bytes()).hexdigest() for n in paths}))"
    return json.loads(docker('exec', API, 'python', '-B', '-c', code))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('step', choices=['before', 'deploy', 'verify', 'after'])
    step = parser.parse_args().step
    OUT.mkdir(exist_ok=True)
    if step in ('before', 'after'):
        result = json.loads(docker('exec', '-i', API, 'python', '-B', '-', data=SNAPSHOT))
        result['protected_runtime_files'] = protected()
        result['container_ids'] = {n: docker('inspect', '--format', '{{.Id}}', n).strip() for n in (API, FRONT)}
        (OUT / (step + '-snapshot.json')).write_text(json.dumps(result, indent=2))
        if step == 'before':
            assert result['revision'] == '20261130_0016'
            assert result['tables']['orders']['count'] == 48
            print(json.dumps({'revision':result['revision'],'tables':len(result['tables']),'orders':48}))
        else:
            before = json.loads((OUT / 'before-snapshot.json').read_text())
            changed = [t for t in set(before['tables']) | set(result['tables']) if before['tables'].get(t) != result['tables'].get(t)]
            checks = {'changed_database_tables':changed,
                'protected_runtime_files_unchanged':result['protected_runtime_files'] == before['protected_runtime_files'],
                'same_containers':result['container_ids'] == before['container_ids'],
                'revision_unchanged':result['revision'] == before['revision']}
            (OUT / 'preservation.json').write_text(json.dumps(checks, indent=2))
            print(json.dumps(checks))
            assert not changed and all(v for k,v in checks.items() if k != 'changed_database_tables')
    elif step == 'deploy':
        assert (OUT / 'before-snapshot.json').is_file()
        backup = OUT / 'runtime-before'
        backup.mkdir()  # Refuse to overwrite rollback material.
        for container, local, remote in FILES:
            target = backup / local
            target.parent.mkdir(parents=True, exist_ok=True)
            docker('cp', container + ':' + remote, str(target))
        # Preserve any pre-existing shipping-only config separately.
        code = "from pathlib import Path;import json;p=Path('/srv/backend/.shipping.env');print(json.dumps({'exists':p.exists(),'content':p.read_text() if p.exists() else None}))"
        (backup / 'shipping-config.json').write_text(docker('exec', API, 'python', '-B', '-c', code))
        for container, local, remote in FILES:
            docker('cp', str(ROOT / local), container + ':' + remote)
        write = "import os;from pathlib import Path;p=Path('/srv/backend/.shipping.env');p.write_text('SHIPPING_FLAT_VND=30000\\nSHIPPING_FREE_FROM_VND=2000000\\n');os.chmod(p,0o644)"
        docker('exec', '-u', '0', API, 'python', '-B', '-c', write)
        docker('restart', API)
        print('Shipping source/assets and shipping-only config deployed; existing API restarted without recreation.')
    else:
        with urllib.request.urlopen('http://localhost:18080/api/checkout/payment-methods', timeout=15) as r:
            policy = json.load(r)['shipping']
        assert policy == {'flat_fee_vnd':'30000','free_from_vnd':'2000000'}
        matches = {local:docker('exec', container, 'sha256sum', remote).split()[0] == hashlib.sha256((ROOT / local).read_bytes()).hexdigest() for container,local,remote in FILES}
        assert all(matches.values())
        code = "import json,os;from app.services.shipping import public_shipping_policy;from app.services.email_settings import setting;print(json.dumps({'policy':public_shipping_policy(),'shipping_environment':{k:os.getenv(k) for k in ('SHIPPING_FLAT_VND','SHIPPING_FREE_FROM_VND')},'shipping_config_file':'/srv/backend/.shipping.env','marketing_enabled':setting('MARKETING_EMAIL_ENABLED','false')}))"
        runtime = json.loads(docker('exec', API, 'python', '-B', '-c', code))
        assert runtime['marketing_enabled'] == 'false'
        result = {'live_api_shipping':policy,'files_match':matches,'runtime':runtime}
        (OUT / 'runtime-verification.json').write_text(json.dumps(result, indent=2))
        print(json.dumps(result))


if __name__ == '__main__':
    main()
