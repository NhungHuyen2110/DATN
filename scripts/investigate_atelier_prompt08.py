"""Prompt08 read-only baseline and recommendation evidence, never serving mutations."""
import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import deploy_atelier_prompt07_delta3 as previous

ROOT=previous.ROOT
OUT=ROOT/'.local-tmp/atelier-prompt08'


def save(name,value):
    OUT.mkdir(parents=True,exist_ok=True)
    with (OUT/name).open('x',encoding='utf-8') as stream:json.dump(value,stream,ensure_ascii=False,indent=2)


def file_evidence(role,path,destination):
    raw=previous.audit.docker('cp',previous.audit.IDENTITIES[role]+':'+destination,'-')
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        member=archive.getmembers()[0];body=archive.extractfile(member).read()
    return {'role':role,'path':path,'destination':destination,'runtime_sha256':hashlib.sha256(body).hexdigest(),
            'local_sha256':hashlib.sha256((ROOT/path).read_bytes()).hexdigest(),
            'metadata':{k:getattr(member,k) for k in ('uid','gid','mode','mtime')},'bytes':len(body)}


def baseline():
    inherited=previous.old.read(ROOT/'.local-tmp/atelier-prompt07/retry-1/serving-acceptance-result.json')['final_runtime']
    states=previous.states();data=previous.audit.probe(previous.B,previous.old.DATA)
    assets=previous.audit.probe(previous.B,previous.ASSETS)
    sources=[]
    for role,path,destination in (
      *[('AI',p,'/srv/'+p) for p in ('AI/api.py','AI/jewelry_agents/public_recommendation.py','AI/jewelry_agents/business_catalog.py',
          'AI/jewelry_agents/retrieval.py','AI/jewelry_agents/search_service.py','AI/jewelry_agents/ranking.py',
          'shared/retrieval_limits.py','shared/observability.py')],
      ('Frontend','frontend/assets/js/site.js','/usr/share/nginx/html/assets/js/site.js'),
      ('Frontend','frontend/assets/js/products.js','/usr/share/nginx/html/assets/js/products.js')):
        sources.append(file_evidence(role,path,destination))
    flags=previous.audit.probe(previous.audit.IDENTITIES['AI'],r'''
import os,json
from urllib.parse import urlsplit
keys=('LUMIERE_PUBLIC_RECOMMENDATIONS_V2_ENABLED','LUMIERE_RETRIEVAL_LIMITS_ENABLED','LUMIERE_DENSE_ENABLED','LUMIERE_GRAPH_ENABLED','LUMIERE_MODEL_WARMUP_ENABLED','LUMIERE_DENSE_TIMEOUT_SECONDS')
url=urlsplit(os.getenv('BUSINESS_API_URL','http://127.0.0.1:8001'))
print(json.dumps({'flags':{k:os.getenv(k) for k in keys},'business_host':url.hostname,'business_port':url.port,
 'embedding_model':os.getenv('EMBEDDING_MODEL'),'embedding_revision':os.getenv('EMBEDDING_REVISION'),
 'qdrant_collection':os.getenv('QDRANT_COLLECTION'),'neo4j_credential_present':bool(os.getenv('NEO4J_PASSWORD'))}))
''')
    import atelier_business_serving_uat as uat
    verified,checks=uat.sessions(require_customer=False)
    result={'at':previous.stamp(),'states':states,'data':data,'assets':assets,'source':previous.source_parity(previous.sealed(),'sha256'),
            'delta6':previous.delta6('sha256'),'source_evidence':sources,'safe_AI_configuration':flags,'public':previous.public(),
            'runtime_drift':[k for k in states if states[k]!=inherited['states'][k]],
            'changed_tables':[k for k in data['seals'] if data['seals'][k]!=inherited['data']['seals'].get(k)],
            'assets_changed':assets!=inherited['assets'],
            'session_checks':checks,'valid_provided_sessions':[{'source':k,'id':v['id'],'role':v['role']} for k,v in verified.items()],
            'provider_payment_calls':0,'runtime_mutations':0}
    save('baseline.json',result)
    print(json.dumps({'baseline':'CAPTURED','runtime_drift':result['runtime_drift'],'changed_tables':result['changed_tables'],
        'assets_changed':result['assets_changed'],'local_runtime_source_differences':[s['path'] for s in sources if s['runtime_sha256']!=s['local_sha256']],
        'AI_configuration':flags,'valid_provided_sessions':result['valid_provided_sessions']}))


if __name__=='__main__':
    if sys.argv[1:]==['--baseline']:baseline()
    else:raise SystemExit('Use --baseline')
