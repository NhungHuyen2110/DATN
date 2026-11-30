"""Back up and update existing Local containers; read-only live DB verification."""
import hashlib
import json
from pathlib import Path
import subprocess
import time
import urllib.request
from datetime import datetime, timezone
from shipping_fee_runtime_acceptance import SNAPSHOT

ROOT = Path(__file__).resolve().parents[1]
API = 'lumiere-rebuild-test-business-api-1'
FRONT = 'lumiere-rebuild-test-frontend-1'
OUT = ROOT / 'output/buy-now-20261130'
BACKUP = ROOT / '.local-tmp' / ('buy-now-backup-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ'))
FILES = [(API,'backend/'+p,'/srv/backend/'+p) for p in
    ['app/schemas/order.py','app/services/orders.py','app/services/cart_selection.py']]
FILES += [(FRONT,'frontend/'+p,'/usr/share/nginx/html/'+p) for p in
    ['assets/js/site.js','assets/js/api.js','assets/js/checkout-rewards.js',
     'pages/cart.html','pages/product-detail.html','pages/checkout.html','pages/login.html','pages/account.html']]
PROTECTED = ['app/services/shipping.py','.shipping.env','app/services/loyalty.py','app/core/loyalty_policy.py',
    'app/services/coupons.py','app/routers/coupons.py','app/services/sepay.py',
    'app/services/email_settings.py','app/services/email_transport.py','.smtp.env']


def docker(*args, data=None):
    result = subprocess.run(['docker',*args], input=data, capture_output=True, encoding='utf-8')
    if result.returncode:
        raise RuntimeError(result.stderr[:500])
    return result.stdout.strip()


def snapshot():
    result = json.loads(docker('exec','-i',API,'python','-B','-',data=SNAPSHOT))
    result['containers'] = {name:docker('inspect','--format','{{.Id}}',name) for name in docker('ps','--format','{{.Names}}').splitlines()}
    code = "import hashlib,json;from pathlib import Path;paths="+repr(PROTECTED)+";print(json.dumps({p:hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in paths}))"
    result['protected'] = json.loads(docker('exec',API,'python','-B','-c',code))
    result['frontend_protected'] = {p:docker('exec',FRONT,'sha256sum','/usr/share/nginx/html/'+p).split()[0] for p in
        ['assets/css/site.css','assets/css/style.css','assets/js/customer-loyalty.js','assets/js/customer-ai.js','assets/js/sepay-payment.js']}
    return result


def healthy():
    deadline=time.monotonic()+90
    while time.monotonic()<deadline:
        try:
            with urllib.request.urlopen('http://127.0.0.1:18080/api/health/live',timeout=5) as response:
                if response.status==200:
                    return
        except Exception:
            pass
        time.sleep(2)
    raise RuntimeError('API did not become healthy')


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    BACKUP.mkdir()
    before=snapshot()
    (OUT/'before-snapshot.json').write_text(json.dumps(before,indent=2),encoding='utf-8')
    entries=[]
    for container,local,remote in FILES:
        target=BACKUP/local
        target.parent.mkdir(parents=True,exist_ok=True)
        docker('cp',container+':'+remote,str(target))
        entries.append({'container':container,'local':local,'remote':remote,'backup':str(target),
                        'before':hashlib.sha256(target.read_bytes()).hexdigest(),
                        'after':hashlib.sha256((ROOT/local).read_bytes()).hexdigest()})
    (OUT/'deployment.json').write_text(json.dumps({'backup':str(BACKUP),'files':entries},indent=2),encoding='utf-8')
    print('Backups saved; live database snapshot read-only',flush=True)
    copied=[]
    try:
        for entry in entries:
            if entry['container']!=API:
                continue
            docker('cp',str(ROOT/entry['local']),API+':'+entry['remote'])
            copied.append(entry)
        docker('restart',API)
        healthy()
        for entry in entries:
            if entry['container']!=FRONT:
                continue
            docker('cp',str(ROOT/entry['local']),FRONT+':'+entry['remote'])
            copied.append(entry)
        for entry in entries:
            assert docker('exec',entry['container'],'sha256sum',entry['remote']).split()[0]==entry['after']
        with urllib.request.urlopen('http://127.0.0.1:18080/api/checkout/payment-methods',timeout=10) as response:
            shipping=json.load(response)['shipping']
        assert shipping=={'flat_fee_vnd':'30000','free_from_vnd':'2000000'}
        after=snapshot()
        (OUT/'after-snapshot.json').write_text(json.dumps(after,indent=2),encoding='utf-8')
        checks={'changed_database_tables':[t for t in set(before['tables'])|set(after['tables']) if before['tables'].get(t)!=after['tables'].get(t)],
                'same_container_ids':before['containers']==after['containers'],
                'protected_backend_unchanged':before['protected']==after['protected'],
                'protected_frontend_unchanged':before['frontend_protected']==after['frontend_protected'],
                'same_schema_revision':before['revision']==after['revision'], 'shipping':shipping,
                'all_deployed_hashes_match':True,'local_url':'http://127.0.0.1:18080'}
        (OUT/'preservation.json').write_text(json.dumps(checks,indent=2),encoding='utf-8')
        assert not checks['changed_database_tables'] and all(checks[k] for k in
            ('same_container_ids','protected_backend_unchanged','protected_frontend_unchanged','same_schema_revision'))
        print(json.dumps(checks),flush=True)
    except Exception:
        for entry in reversed(copied):
            docker('cp',entry['backup'],entry['container']+':'+entry['remote'])
        if copied:
            docker('restart',API)
            healthy()
        print('Deployment rolled back to backed-up runtime files',flush=True)
        raise


if __name__=='__main__':
    main()
