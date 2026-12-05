"""Short-lived bounded host tasks; no shell, no filesystem mutation."""
import base64
import hashlib
import http.client
import io
import json
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request

ROOT=Path(__file__).resolve().parents[1]

def archive(command):
    import deploy_atelier_prompt11 as old
    proposal=old.read(old.PROPOSAL);role=command['role']
    if role not in old.d.audit.IDENTITIES:raise ValueError('Archive role')
    target=old.read(ROOT/proposal['effective_baseline']['path'])['states'][role]['id']
    if command['operation']=='archive_get':
        destination=command['destination']
        if not any(r['role']==role and r['destination']==destination for r in old.expectations()):raise ValueError('Archive source path')
        method='GET';route='/containers/'+target+'/archive?path='+destination;body=b''
    else:
        if role not in ('Business','AI'):raise ValueError('Archive PUT role')
        if command['kind'] not in ('source','rollback'):raise ValueError('Archive kind')
        # A new approved runner must supply its proposal hash; this worker never
        # accepts a raw tar, arbitrary destination or arbitrary lifecycle command.
        final=ROOT/'docs/ATELIER_PROMPT11_FINAL_RETRY_PROPOSAL.json'
        if not final.exists() or hashlib.sha256(final.read_bytes()).hexdigest()!=command['approved_final_proposal_sha256']:raise PermissionError('Final proposal binding')
        item=next(r for r in proposal['archives'] if r['role']==role and r['kind']==command['kind'])
        body=(ROOT/item['path']).read_bytes()
        if len(body)>65536 or len(body)!=item['bytes'] or hashlib.sha256(body).hexdigest()!=item['sha256']:raise ValueError('Archive bytes')
        old.sealed.validate_archive(body,[r for r in proposal['files'] if r['role']==role],command['kind'])
        method='PUT';route=proposal['transport']['paths'][role]
    pipe=None
    try:
        pipe=open(r'\\.\pipe\dockerDesktopLinuxEngine','r+b',buffering=0)
        class Socket:
            def makefile(self,*args,**kwargs):return io.BufferedReader(pipe)
        media='application/x-tar' if method=='PUT' else 'application/json'
        pending=(f'{method} {route} HTTP/1.1\r\nHost: docker\r\nConnection: close\r\nContent-Type: {media}\r\nContent-Length: {len(body)}\r\n\r\n').encode()+body
        while pending:
            n=pipe.write(pending)
            if not n:raise OSError('No named-pipe write progress')
            pending=pending[n:]
        response=http.client.HTTPResponse(Socket());response.begin();raw=response.read(4194305)
        if len(raw)>4194304:raise OverflowError('Archive response4MiB bound')
        if response.status not in (200,204):raise RuntimeError('Docker archive HTTP status '+str(response.status))
        return {'HTTP':response.status,'raw_base64':base64.b64encode(raw).decode() if method=='GET' else None,'binary_bytes':len(raw),'archive_bytes_sent':len(body)}
    finally:
        if pipe:pipe.close()

def recommendation(command):
    anchor=command['anchor']
    if anchor not in (2,33,11,12,3,7,4,6):raise ValueError('Recommendation anchor')
    path='http://127.0.0.1:18080/ai/recommendations/v2?customer_id=GUEST&product_id='+str(anchor)+'&number=4'
    started=time.monotonic()
    try:response=urllib.request.urlopen(path,timeout=15)
    except urllib.error.HTTPError as error:response=error
    with response:
        body=response.read(65537)
        if len(body)>65536:raise OverflowError('Recommendation response64KiB bound')
        return {'status':response.status,'request_id':response.headers.get('x-request-id'),'body':json.loads(body),'seconds':time.monotonic()-started}

if __name__=='__main__':
    start=time.monotonic();command=json.load(sys.stdin);op=command['operation']
    try:
        if op in ('archive_get','archive_put'):result=archive(command)
        elif op=='recommendation':result=recommendation(command)
        else:raise ValueError('Unsupported bounded host operation')
        print(json.dumps({'status':'PASS','operation':op,'result':result,'elapsed':time.monotonic()-start}))
    except Exception as error:
        # Never print raw inputs, URIs, environment or source/archive bytes.
        print(json.dumps({'status':'FAIL','operation':op,'exception_class':type(error).__name__,'error':str(error) if re.fullmatch(r'Docker archive HTTP status \d+',str(error)) else 'Details withheld; stage, class, exit code and bounded stderr retained','elapsed':time.monotonic()-start}),file=sys.stderr)
        raise SystemExit(1)
