"""Read-only actual serving audit. No restart, provider, migration or ledger writes."""
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / '.local-tmp/atelier-continuation-20261204/attempt-2'
sys.path.insert(0, str(ROOT / 'scripts'))
import deploy_atelier_business_delta6 as previous

IDENTITIES = {'Business':'f2925b978a20', 'AI':'8595ec52beef', 'PostgreSQL':'13af61afecb8',
              'Neo4j':'9fb34799866b', 'Qdrant':'d5e9c04aeae5', 'Frontend':'e882045d7a33',
              'Reverse Proxy':'cffbe17faec5'}


def save(name, value):
    OUT.mkdir(exist_ok=True, parents=True)
    with (OUT / name).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)


def docker(*args, payload=None):
    result = subprocess.run(['docker', *args], input=payload, capture_output=True, timeout=50)
    if result.returncode:
        raise RuntimeError('Read-only Docker operation failed: ' + args[0])
    return result.stdout


def probe(container, code):
    prefix = "import sys;sys.path[:0]=['/srv','/srv/backend','/srv/AI']\n"
    raw = docker('exec', '-i', container, 'python', '-B', '-', payload=(prefix + code).encode())
    return json.loads(raw.splitlines()[-1])


ACCOUNTING = r'''
import json
from datetime import datetime,timedelta,timezone
from decimal import Decimal
from types import SimpleNamespace as NS
from fastapi import HTTPException
from sqlalchemy import select,text
from sqlalchemy.orm import Session
from app.core.database import engine
from app.models import AtelierAIUsage as U
from app.services import atelier_admission as a
with engine.connect() as conn:
 conn.execute(text('SET TRANSACTION READ ONLY'))
 now=conn.scalar(text('SELECT clock_timestamp()'))
 start,end=a.window(now,86400)
 assert start>=datetime(2026,12,4,tzinfo=timezone.utc)
 result={'now_utc':now.isoformat(),'fixed_start_utc':start.isoformat(),'fixed_end_utc':end.isoformat(),
         'rollover_observed':True,'providers':{},'read_only_transaction':True}
 with Session(bind=conn) as db:
  ledger=list(db.scalars(select(U).order_by(U.reserved_at,U.id)))
  assert len(ledger)==10
  for provider in ('groq','cloudflare'):
   rows=[r for r in ledger if r.provider==provider]
   assert len(rows)==5
   resource='tokens' if provider=='groq' else 'neurons'
   def observed(row):
    value=(row.usage_details or {}).get('response_observed_at_us')
    return Decimal(str(value)) if value is not None else None
   def uncertain(row):
    stamp=observed(row)
    return stamp is None or row.dispatch_claimed_at is None or stamp<Decimal(str(row.dispatch_claimed_at.timestamp()))*1000000
   def charged(row,seconds=None):
    if row.reservation_settled_at is None:return True
    if row.invocation_state=='not_attempted':return False
    if uncertain(row):return True
    cutoff=now-timedelta(seconds=seconds) if seconds else start
    return observed(row)>=int(cutoff.timestamp()*1000000) and (seconds is not None or row.dispatch_claimed_at<end)
   def units(row):
    reserved=Decimal(str(row.reservation_units[resource]))
    if row.reservation_settled_at is None:return reserved
    if resource=='tokens' and row.usage_basis.get('total_tokens')=='provider_reported' and row.total_tokens is not None:
     return Decimal(row.total_tokens)
    return reserved
   def total(items):
    return {'calls':sum(int(r.reservation_units['calls']) if r.reservation_settled_at is None else 1 for r in items),
            resource:str(sum((units(r) for r in items),Decimal(0)))}
   fixed=[r for r in rows if charged(r)]
   actual=list(db.scalars(select(U).where(U.provider==provider,a.charged_in_window(NS(window_seconds=86400),now))))
   assert {r.id for r in actual}=={r.id for r in fixed}
   if provider=='groq':
    calls,tokens,active=a.totals(db,NS(provider=provider,window_seconds=86400),now)
    assert int(calls)==total(fixed)['calls'] and tokens==Decimal(total(fixed)['tokens'])
   budgets={}
   for seconds in (60,86400):
    included=[r for r in rows if charged(r,seconds)]
    budgets[seconds]=total(included)
   # Exercise deployed guards with nonpersisted probe budgets at the exact
   # reference total plus one; then one call/resource below that boundary.
   limits={s:NS(calls=v['calls']+1,**{resource:Decimal(v[resource])+1}) for s,v in budgets.items()}
   p=NS(provider=provider,reservation_tokens=1,reservation_neurons=Decimal(1),
        short_window_seconds=60,long_window_seconds=86400,
        short_window_budget=limits[60],long_window_budget=limits[86400])
   a.check_provider_windows(db,p,now)
   guards=[]
   for seconds in (60,86400):
    for metric in ('calls',resource):
     budget=limits[seconds];old=getattr(budget,metric);setattr(budget,metric,old-1)
     try:a.check_provider_windows(db,p,now)
     except HTTPException as error:assert error.status_code==429
     else:raise AssertionError('Deployed provider guard missed '+metric)
     finally:setattr(budget,metric,old)
     guards.append({'seconds':seconds,'metric':metric,'boundary_rejection':429})
   result['providers'][provider]={'historical_records':len(rows),'fixed':total(fixed),
       'trailing60':budgets[60],'trailing86400':budgets[86400],'deployed_guard_probes':guards,
       'historical_provider_reported_tokens':sum(r.total_tokens or 0 for r in rows),
       'outstanding_neurons':str(sum((Decimal(str(r.reservation_units.get('neurons',0))) for r in rows if r.reservation_settled_at is None),Decimal(0))),
       'rows':[{'id':str(r.id),'reserved_at':r.reserved_at.isoformat(),
          'dispatch_claimed_at':r.dispatch_claimed_at.isoformat() if r.dispatch_claimed_at else None,
          'response_observed_at_us':(r.usage_details or {}).get('response_observed_at_us'),
          'settled_at':r.reservation_settled_at.isoformat() if r.reservation_settled_at else None,
          'invocation_state':r.invocation_state,'fixed_charged':charged(r),
          'trailing60_charged':charged(r,60),'trailing86400_charged':charged(r,86400)} for r in rows]}
  assert result['providers']['groq']['historical_provider_reported_tokens']==5303
  assert result['providers']['cloudflare']['outstanding_neurons']=='300'
 print(json.dumps(result))
'''


def diagnostic(role):
    port, path, secret = ((8001, '/internal/atelier/v1/runtime-acceptance-status', 'LUMIERE_ATELIER_DISPATCH_SECRET')
                         if role == 'Business' else
                         (8000, '/internal/atelier/runtime-acceptance-status', 'LUMIERE_AI_DIAGNOSTICS_TOKEN'))
    return probe(IDENTITIES[role], "import os,json,httpx\nr=httpx.get(" + repr('http://127.0.0.1:' + str(port) + path) +
                 ",headers={'Authorization':'Bearer '+os.environ[" + repr(secret) + "]},trust_env=False);assert r.status_code==200;print(json.dumps(r.json()))")


def main():
    ids = docker('ps', '-q', '--no-trunc').decode().split()
    assert len(ids) == 7 and {next(k for k in IDENTITIES if value.startswith(IDENTITIES[k])) for value in ids} == set(IDENTITIES)
    states = {}
    seals = {}
    for role, ident in IDENTITIES.items():
        item = json.loads(docker('inspect', ident))[0]
        state = item['State']
        assert state['Running'] and not state['Restarting']
        health = state.get('Health', {}).get('Status')
        assert health in (None, 'healthy')
        states[role] = {'id':item['Id'], 'name':item['Name'].lstrip('/'), 'started_at':state['StartedAt'],
                        'health':health or 'no_healthcheck', 'oom_killed_current_state':state['OOMKilled'],
                        'exit_code_current_state':state['ExitCode'], 'restart_count':item['RestartCount']}
        seals[role] = previous.seal(item)
    save('runtime-before.json', {'states':states, 'seals':seals})
    before = probe(IDENTITIES['Business'], previous.DATA)
    save('data-before.json', before)
    inherited = previous.read(ROOT / '.local-tmp/atelier-business-serving/uat/roles-partial-admin-result.json')['after']
    drift = [name for name in before['seals'] if before['seals'][name] != inherited['seals'][name]]
    save('checkpoint-data-comparison.json', {'changed_tables':drift, 'total_tables':len(before['seals'])})
    assert not drift, 'Protected data drift since Admin checkpoint; investigate before continuing'
    accounting = probe(IDENTITIES['Business'], ACCOUNTING)
    save('actual-rollover.json', accounting)
    diagnostics = {role:diagnostic(role) for role in ('Business','AI')}
    for role, status in diagnostics.items():
        assert status['pid'] == 1 and all(row['loaded_parity'] for row in status['loaded_sources'])
        assert all(status['flags'][key] == 'false' for key in ('PERSISTENT_GENERATION','IMAGE_GENERATION','PERSISTENT_DISPATCH'))
    assert diagnostics['Business']['flags']['CUSTOM_ORDER'] == 'false'
    assert diagnostics['Business']['recovery_state']['status'] == 'ok'
    save('loaded-runtime.json', diagnostics)
    manifest = previous.read(ROOT / '.local-tmp/atelier-business-e2e/runtime-delta.json')
    metadata = previous.read(ROOT / '.local-tmp/atelier-business-serving/preflight.json')['metadata']
    parity = []
    for entry in manifest['files']:
        raw, actual_meta = previous.file_bytes(IDENTITIES[entry['role']], entry['destination'])
        assert previous.sha(raw) == entry['sha256'] and actual_meta == metadata[entry['path']]
        parity.append({'path':entry['path'], 'sha256':previous.sha(raw), **actual_meta})
    save('delta6-parity.json', parity)
    public = []
    for path in ('/', '/api/health/ready', '/ai/health/ready', '/assets/js/atelier-management.js?v=20261203payments1'):
        with urllib.request.urlopen('http://127.0.0.1:18080' + path, timeout=15) as response:
            raw = response.read()
            assert response.status == 200
        if path.startswith('/assets/'):
            assert previous.sha(raw) == next(f['sha256'] for f in manifest['files'] if f['role'] == 'Frontend')
        public.append({'path':path, 'status':200})
    connectivity = probe(IDENTITIES['AI'], r'''
import os,json,httpx
from neo4j import GraphDatabase,READ_ACCESS
with GraphDatabase.driver(os.environ['NEO4J_URI'],auth=(os.getenv('NEO4J_USER','neo4j'),os.environ['NEO4J_PASSWORD'])) as driver:
 with driver.session(default_access_mode=READ_ACCESS) as session:assert session.run('RETURN 1 AS ok').single()['ok']==1
r=httpx.get(os.getenv('QDRANT_URL','http://qdrant:6333').rstrip('/')+'/collections',trust_env=False,timeout=10)
assert r.status_code==200 and r.json()['status']=='ok'
print(json.dumps({'neo4j_read_only_query':True,'qdrant_collections_read':True,'collections':len(r.json()['result']['collections'])}))
''')
    containment = {}
    for role in ('Business','AI'):
        containment[role] = probe(IDENTITIES[role], r'''
import os,json
from pathlib import Path
root_value=os.getenv('LUMIERE_ATELIER_LOCAL_ACCEPTANCE_ROOT')
campaigns=[p for p in Path(root_value).iterdir() if p.is_dir() and p.name.startswith('local-ai-')] if root_value else []
if root_value:assert len(campaigns)==2 and all((p/'CLOSED').exists() for p in campaigns)
assert not Path(os.environ['LUMIERE_ATELIER_LOCAL_ACCEPTANCE_POLICY_FILE']).exists()
print(json.dumps({'campaigns_closed':len(campaigns),'campaign_ledger_mounted':bool(root_value),'effective_policy_absent':True}))
''')
    # Keep logs in memory and report only matching safety markers, never raw lines.
    logs = {}
    for role in ('Business','AI'):
        result = subprocess.run(['docker','logs','--since',states[role]['started_at'],IDENTITIES[role]],capture_output=True,timeout=20)
        assert result.returncode == 0
        raw = (result.stdout + result.stderr).decode(errors='replace')
        logs[role] = {name:raw.count(name) for name in ('Application startup complete','ATELIER_RECOVERY_FAILED','Out of memory','Killed process')}
    after = probe(IDENTITIES['Business'], previous.DATA)
    assert before['seals'] == after['seals']
    assert all(previous.seal(json.loads(docker('inspect', ident))[0]) == seals[role] for role,ident in IDENTITIES.items())
    save('data-after.json', after)
    recovery_after = diagnostic('Business')['recovery_state']
    assert recovery_after['status'] == 'ok'
    result = {'at':datetime.now(timezone(timedelta(hours=7))).isoformat(),
              'status':'PASS_COLD_START_AND_ACTUAL_LOCAL_ROLLOVER', 'states':states,
              'public':public,'connectivity':connectivity,'containment':containment,
              'accounting':accounting,'recovery_after':recovery_after,'startup_log_markers':logs,
              'all_36_tables_unchanged':len(before['seals'])==36 and before['seals']==after['seals'],
              'admin_checkpoint_36_table_parity':not drift,'delta6_files_verified':len(parity),
              'ai_previous_exit137':'Current state/logs do not retain proof of historical shutdown cause; current OOM flag and health are reported separately. No cause inferred from 137.',
              'provider_payment_webhook_calls':0,'runtime_mutations':0,'migrations':0,
              'billing_reconciliation':False,'production_ready':False}
    save('result.json', result)
    print(json.dumps({k:result[k] for k in ('at','status','all_36_tables_unchanged','admin_checkpoint_36_table_parity','delta6_files_verified','provider_payment_webhook_calls')}))


if __name__ == '__main__':
    main()
