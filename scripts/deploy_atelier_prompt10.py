"""Exact approved Prompt10 instrumentation; local orchestration/evidence only."""
import hashlib
import builtins
import http.client
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import sys
import tarfile
import time
from unittest.mock import patch

import investigate_atelier_prompt10 as p

d = p.d
ROOT = p.ROOT
OUT = p.OUT / 'deployment'
APPROVAL = Path('C:/Users/ADMIN/.codex/attachments/27539aae-e9d9-412f-a716-69f3c90101fa/Pasted text.txt')
PROPOSAL = ROOT / 'docs/ATELIER_PROMPT10_DEPLOYMENT_PROPOSAL.json'
MANIFEST = ROOT / '.local-tmp/atelier-prompt10/sealed-catalog-instrumentation/manifest.json'
sys.path.insert(0, str(ROOT / '.local-tmp/docker-controlled-deployment-step4'))
import safe_docker


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    return p.read(path)


def save(name, value):
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / name).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)


def event(stage, **values):
    OUT.mkdir(parents=True, exist_ok=True)
    row = {'at': d.stamp(), 'stage': stage, **values}
    with (OUT / 'events.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(row, ensure_ascii=False) + '\n')
    print(json.dumps(row), flush=True)


def check(name, expected, observed):
    if expected != observed:
        event('assertion_failed', name=name, expected=expected, observed=observed)
        raise AssertionError(name)


def artifacts():
    body = PROPOSAL.read_bytes()
    check('proposal', (14223, '5941aea4c253c834e212cdf539d539ef9c2ff8263fcf810ffb7447c57f3ee3c3'), (len(body), sha(body)))
    proposal = read(PROPOSAL)
    refs = [proposal['manifest'], *proposal['archives'], *proposal['tests']]
    approval = APPROVAL.read_text(encoding='utf-8-sig')
    verified = []
    for ref in refs:
        raw = (ROOT / ref['path']).read_bytes()
        check('artifact.' + ref['path'], (ref['bytes'], ref['sha256']), (len(raw), sha(raw)))
        check('approval_digest', True, ref['sha256'] in approval)
        verified.append(ref)
    manifest = read(MANIFEST)
    check('manifest_files', proposal['files'], manifest['files'])
    for ref in proposal['archives']:
        check('archive_bound', True, ref['bytes'] <= 65536)
        expected = {r['destination'].lstrip('/'): r for r in proposal['files'] if r['role'] == ref['role']}
        with tarfile.open(ROOT / ref['path']) as archive:
            members = archive.getmembers()
            check('three_unique_members', (3, 3, set(expected)), (len(members), len({m.name for m in members}), {m.name for m in members}))
            for m in members:
                check('safe_regular_member', True, m.isfile() and not m.issym() and not m.islnk() and not PurePosixPath(m.name).is_absolute() and '..' not in PurePosixPath(m.name).parts and not m.linkname)
                row = expected[m.name]
                check('member_hash', row['sha256' if ref['kind'] == 'source' else 'pre_sha256'], sha(archive.extractfile(m).read()))
                check('member_metadata', row['metadata'], {k: getattr(m, k) for k in ('uid', 'gid', 'mode', 'mtime')})
    return proposal, verified


def raw_get(path):
    """Read Docker archive bytes without CLI cp, including while stopped."""
    pipe = None
    try:
        pipe = open(r'\\.\pipe\dockerDesktopLinuxEngine', 'r+b', buffering=0)
        class Socket:
            def makefile(self, *args, **kwargs):
                return io.BufferedReader(pipe)
        pending = ('GET ' + path + ' HTTP/1.1\r\nHost: docker\r\nConnection: close\r\nContent-Length: 0\r\n\r\n').encode('ascii')
        while pending:
            sent = pipe.write(pending)
            if not sent:
                raise RuntimeError('No pipe progress')
            pending = pending[sent:]
        response = http.client.HTTPResponse(Socket())
        response.begin()
        raw = response.read(4 * 1024 * 1024 + 1)
        check('archive_read_http', 200, response.status)
        check('archive_read_bound', True, len(raw) <= 4 * 1024 * 1024)
        return raw
    finally:
        if pipe:
            pipe.close()


def actual(role, path):
    raw = raw_get('/containers/' + d.audit.IDENTITIES[role] + '/archive?path=' + path)
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        members = archive.getmembers()
        check('single_runtime_member', True, len(members) == 1 and members[0].isfile())
        m = members[0]
        return {'sha256': sha(archive.extractfile(m).read()), 'metadata': {k: getattr(m, k) for k in ('uid', 'gid', 'mode', 'mtime')}}


def source_expectations(changed_roles=(), rollback=False):
    baseline = read(p.OUT / 'final-readonly.json')
    rows = {}
    def add(role, path, digest, metadata):
        key = (role, path)
        old = rows.get(key)
        if old:
            check('overlap_hash', old['sha256'], digest)
            check('overlap_metadata', True, all(old['metadata'][k] == v for k, v in metadata.items()))
        else:
            rows[key] = {'role': role, 'destination': path, 'sha256': digest, 'metadata': metadata}
    for row in baseline['effective']:
        add(row['role'], '/srv/' + row['path'], row['sha256'], row['metadata'])
    for row in baseline['installed_v2']:
        add('AI', row['destination'], row['sha256'], row['metadata'])
    for path, row in baseline['delta3'].items():
        add('Business', '/srv/' + path, row['sha256'], row['metadata'])
    for row in baseline['delta6']:
        add('Frontend' if row['path'].startswith('frontend/') else 'Business', '/srv/' + row['path'] if not row['path'].startswith('frontend/') else '/usr/share/nginx/html/' + row['path'].removeprefix('frontend/'), row['sha256'], row['metadata'])
    for row in read(PROPOSAL)['files']:
        digest = row['sha256'] if row['role'] in changed_roles and not rollback else row['pre_sha256']
        rows[(row['role'], row['destination'])] = {'role': row['role'], 'destination': row['destination'], 'sha256': digest, 'metadata': row['metadata']}
    return list(rows.values())


def verify_sources(changed_roles=(), rollback=False):
    result = []
    for row in source_expectations(changed_roles, rollback):
        observed = actual(row['role'], row['destination'])
        check('source.' + row['role'] + ':' + row['destination'], row['sha256'], observed['sha256'])
        check('metadata.' + row['destination'], True, all(observed['metadata'][k] == v for k, v in row['metadata'].items()))
        result.append({**row, 'observed': observed})
    return result


def networks():
    result = {}
    for role, ident in d.audit.IDENTITIES.items():
        info = d.old.inspect(ident)
        result[role] = {name: {k: value.get(k) for k in ('NetworkID', 'Aliases', 'IPAMConfig', 'IPAddress')} for name, value in info['NetworkSettings']['Networks'].items()}
        for value in result[role].values():
            if value['IPAMConfig'] and value['IPAMConfig'].get('IPv4Address'):
                check('static_ip.' + role, value['IPAMConfig']['IPv4Address'], value['IPAddress'])
    return result


def safety():
    baseline = read(p.OUT / 'final-readonly.json')
    data = d.audit.probe(d.B, d.old.DATA)
    check('36_table_seals', baseline['data']['seals'], data['seals'])
    check('designs', baseline['data']['designs'], data['designs'])
    assets = d.audit.probe(d.B, d.ASSETS)
    check('assets', baseline['assets'], assets)
    containment = d.contained()
    check('containment', baseline['containment'], containment)
    loaded = {role: d.audit.diagnostic(role) for role in ('Business', 'AI')}
    for role, value in loaded.items():
        check('pid1.' + role, 1, value['pid'])
        check('declared_parity.' + role, True, all(s['loaded_parity'] for s in value['loaded_sources']))
        check('flags.' + role, baseline['loaded'][role]['flags'], value['flags'])
    check('recovery', 'ok', loaded['Business']['recovery_state']['status'])
    return {'data': data, 'assets': assets, 'containment': containment, 'loaded': loaded}


def transport(role, kind, route=None):
    proposal, _ = artifacts()
    check('transport_role', True, role in ('Business', 'AI'))
    check('transport_kind', True, kind in ('source', 'rollback'))
    expected_route = proposal['transport']['paths'][role]
    check('transport_route', expected_route, route or expected_route)
    ref = next(r for r in proposal['archives'] if r['role'] == role and r['kind'] == kind)
    raw = (ROOT / ref['path']).read_bytes()
    check('transport_exact', (ref['bytes'], ref['sha256']), (len(raw), sha(raw)))
    return safe_docker.api('PUT', expected_route, raw, binary_tar=True)


def op(role, action, reason, rollback=False):
    check('operation_role', True, role in ('Business', 'AI'))
    check('operation_action', True, action in ('stop', 'start'))
    path = OUT / 'operations.jsonl'
    previous = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    check('operation_budget', True, sum(r['role'] == role and r['action'] == action and r['rollback'] == rollback for r in previous) < 1)
    check('total_operation_budget', True, sum(r['action'] == action for r in previous) < 4)
    row = {'at': d.stamp(), 'role': role, 'action': action, 'reason': reason, 'rollback': rollback, 'container': d.audit.IDENTITIES[role]}
    with path.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(row) + '\n')
    event('service_operation', **row)
    args = ['stop', '-t', '25'] if action == 'stop' else ['start']
    d.audit.docker(*args, d.audit.IDENTITIES[role])


def selftest():
    proposal, refs = artifacts()
    cases = []
    class Pipe:
        def __init__(self): self.data = bytearray()
        def write(self, body):
            n = min(len(body), 1021); self.data.extend(body[:n]); return n
        def close(self): pass
    class Response:
        status = 200
        def __init__(self, *args): pass
        def begin(self): pass
        def read(self, limit): return b''
    for role in ('Business', 'AI'):
        for kind in ('source', 'rollback'):
            pipe = Pipe()
            original_open = builtins.open
            def fake_open(path, *args, **kwargs):
                return pipe if str(path) == r'\\.\pipe\dockerDesktopLinuxEngine' else original_open(path, *args, **kwargs)
            with patch('builtins.open', side_effect=fake_open), patch.object(http.client, 'HTTPResponse', Response):
                transport(role, kind)
            header, body = bytes(pipe.data).split(b'\r\n\r\n', 1)
            ref = next(r for r in proposal['archives'] if r['role'] == role and r['kind'] == kind)
            check('mock_entire_bytes', (ROOT / ref['path']).read_bytes(), body)
            check('mock_route', True, header.startswith(('PUT ' + proposal['transport']['paths'][role] + ' HTTP/1.1').encode()))
            check('mock_content_length', True, ('Content-Length: ' + str(len(body))).encode() in header)
            cases.append(role + ':' + kind + ':complete bytes/partial writes/route/metadata')
    for role, kind, route in [('AI','source',proposal['transport']['paths']['Business']),('Business','source',proposal['transport']['paths']['AI']),('AI','other',None),('Frontend','source',None)]:
        with patch.object(safe_docker, 'api', side_effect=RuntimeError('must not connect')):
            try: transport(role, kind, route)
            except AssertionError: cases.append('reject wrong role/kind/route')
            else: raise AssertionError('Invalid scope accepted')
    with patch.object(safe_docker, 'api', side_effect=RuntimeError('must not connect')), patch.object(Path, 'read_bytes', return_value=b'tamper'):
        try: transport('AI','source')
        except AssertionError: cases.append('reject changed digest and size before connection')
        else: raise AssertionError('Tamper accepted')
    with patch('builtins.open', side_effect=RuntimeError('must not connect')):
        try: safe_docker.api('PUT', proposal['transport']['paths']['AI'], b'x'*65537, binary_tar=True)
        except safe_docker.SafeFailure: cases.append('generic65536 cap retained')
        else: raise AssertionError('Oversize accepted')
    # Verify overlap selection without touching any runtime.
    selected = {(r['role'],r['destination']):r for r in source_expectations(('AI','Business'))}
    for row in proposal['files']:
        check('effective_overlap', row['sha256'], selected[(row['role'],row['destination'])]['sha256'])
    restored = {(r['role'],r['destination']):r for r in source_expectations(('AI','Business'),True)}
    for row in proposal['files']:
        check('rollback_selection', row['pre_sha256'], restored[(row['role'],row['destination'])]['sha256'])
    cases.extend(['effective v2/Delta3/Delta6 overlap preservation', 'role-specific exact rollback selection'])
    # Counter rejection and stopped rollback behavior use a separate temporary local directory.
    import tempfile
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        fake_out = Path(tmp)
        with patch.dict(globals(), OUT=fake_out), patch.object(d.audit, 'docker', return_value=b'') as docker:
            op('Business','stop','mock deployment')
            try: op('Business','stop','invalid duplicate')
            except AssertionError: pass
            else: raise AssertionError('Counter not enforced')
            op('Business','start','mock deployment')
            op('Business','stop','mock rollback',True)
            op('Business','start','mock rollback',True)
            check('mock_operation_count',4,docker.call_count)
        cases.append('deployment and rollback counters reject duplicates')
    save('helper-tests.json', {'at':d.stamp(),'status':'PASS','cases':cases,'executions':len(cases),'runtime_mutations':0,'generic_transport_sha256':sha(Path(safe_docker.__file__).read_bytes())})
    event('helper-tests',status='PASS',cases=len(cases))


def preflight():
    proposal, refs = artifacts()
    check('fresh_no_mutation',False,(OUT/'mutation-started.json').exists())
    check('helper_tests','PASS',read(OUT/'helper-tests.json')['status'])
    checkpoint = read(ROOT/'docs/ATELIER_PROMPT10_RESULT.json')
    check('checkpoint','2026-12-04T12:20:14.163078+07:00',checkpoint['at'])
    before_dir = OUT/'docs-before'
    before_dir.mkdir(exist_ok=False)
    for name in ('ATELIER_PROMPT10_RESULT.json','ATELIER_SCOPE_A_ACCEPTANCE_MATRIX.json','ATELIER_KNOWN_ISSUES.md','ATELIER_OPERATOR_DECISIONS.md'):
        (before_dir/name).write_bytes((ROOT/'docs'/name).read_bytes())
    baseline = read(p.OUT/'final-readonly.json')
    states = d.states()
    check('all7_states',baseline['states'],states)
    for role in ('Business','AI'):
        check('target.'+role,proposal['targets'][role]['container_id'],states[role]['id'])
        check('started.'+role,proposal['targets'][role]['current_started_at'],states[role]['started_at'])
    sources = verify_sources()
    protection = safety()
    nets = networks()
    save('approval-receipt.json',{'observed_at':d.stamp(),'actor':'Operator in current user message; no display name supplied','approval_time':None,'approval_time_basis':'No independently signed approval timestamp supplied','reference':str(APPROVAL),'attachment_sha256':sha(APPROVAL.read_bytes()),'proposal_sha256':sha(PROPOSAL.read_bytes()),'manifest_sha256':sha(MANIFEST.read_bytes()),'archives':proposal['archives'],'scope':'Exact instrumentation, bounded lifecycle and16GET, conditional source-only rollback; no reliability closure/provider/payment/production authorization'})
    save('preflight.json',{'at':d.stamp(),'status':'PASS_FRESH_EXACT_PREFLIGHT','states':states,'sources':sources,'networks':nets,'artifacts':refs,**protection,'helper_sha256':sha(Path(__file__).read_bytes()),'generic_transport_sha256':sha(Path(safe_docker.__file__).read_bytes())})
    event('preflight',status='PASS',sources=len(sources),tables=len(protection['data']['seals']),sessions=protection['data']['seals']['user_sessions']['rows'])


def observe(role,path):
    port = '8001' if role=='Business' else '8000'
    code="import json,httpx\ntry:\n r=httpx.get('http://127.0.0.1:"+port+path+"',trust_env=False,timeout=2);print(json.dumps({'HTTP':r.status_code,'body':r.json()}))\nexcept Exception as e:print(json.dumps({'error_type':type(e).__name__}))"
    return d.audit.probe(d.audit.IDENTITIES[role],code)


def readiness(role):
    rows=[]
    deadline=time.monotonic()+65 if role=='AI' else None
    for n in range(35 if role=='Business' else 65):
        if deadline and time.monotonic()>=deadline: break
        ready=observe(role,'/health/ready')
        health=d.old.inspect(d.audit.IDENTITIES[role])['State'].get('Health',{}).get('Status')
        semantic=observe(role,'/health/semantic') if role=='AI' and ready.get('HTTP')==200 else None
        row={'attempt':n+1,'at':d.stamp(),'ready':ready,'health':health,'semantic':semantic}
        rows.append(row);event('readiness',role=role,**row)
        if ready.get('HTTP')==200 and health=='healthy' and (role=='Business' or semantic and semantic.get('HTTP')==200 and semantic['body'].get('ready') is True):
            save('readiness-'+role+('-rollback' if (OUT/('rollback-'+role+'-started.json')).exists() else '')+'.json',rows)
            return
        time.sleep(min(1,max(0,deadline-time.monotonic())) if deadline else 1)
    save('readiness-'+role+'-failure.json',rows)
    raise RuntimeError('readiness_bound_exhausted.'+role)


def stable_states(changed):
    before=read(OUT/'preflight.json');states=d.states()
    for role,value in states.items():
        if role in changed:
            check('stable_state.'+role,{k:v for k,v in before['states'][role].items() if k!='started_at'},{k:v for k,v in value.items() if k!='started_at'})
        else: check('unchanged_service.'+role,before['states'][role],value)
    check('all_network_addresses',before['networks'],networks())
    return states


def rollback(role, reason):
    check('one_rollback',False,(OUT/('rollback-'+role+'-started.json')).exists())
    save('rollback-'+role+'-started.json',{'at':d.stamp(),'reason':reason})
    if d.old.inspect(d.audit.IDENTITIES[role])['State']['Running']:
        op(role,'stop',reason,True)
    check('rollback_stopped',False,d.old.inspect(d.audit.IDENTITIES[role])['State']['Running'])
    transport(role,'rollback')
    rows=[]
    for row in read(PROPOSAL)['files']:
        if row['role']==role:
            value=actual(role,row['destination'])
            check('rollback_exact',{'sha256':row['pre_sha256'],'metadata':row['metadata']},value)
            rows.append({**row,'restored':value})
    op(role,'start','Exact source rollback verified',True)
    readiness(role)
    save('rollback-'+role+'-result.json',{'at':d.stamp(),'status':'PASS_SOURCE_ROLLBACK','source':rows,'redeploy_forbidden':True})


def deploy():
    check('single_attempt',False,(OUT/'mutation-started.json').exists())
    before=read(OUT/'preflight.json')
    check('helper_unchanged',before['helper_sha256'],sha(Path(__file__).read_bytes()))
    check('generic_helper_unchanged',before['generic_transport_sha256'],sha(Path(safe_docker.__file__).read_bytes()))
    artifacts();check('fresh_states',before['states'],d.states());verify_sources();safety();check('fresh_networks',before['networks'],networks())
    save('mutation-started.json',{'at':d.stamp(),'proposal_sha256':sha(PROPOSAL.read_bytes())})
    changed=[]
    for role in ('Business','AI'):
        # Reconfirm remaining target bytes/config before its first stop.
        stable_states(changed);verify_sources(changed);safety()
        try:
            op(role,'stop','Approved sealed instrumentation installation')
            check('stopped.'+role,False,d.old.inspect(d.audit.IDENTITIES[role])['State']['Running'])
            transport(role,'source')
            rows=[]
            for row in read(PROPOSAL)['files']:
                if row['role']==role:
                    value=actual(role,row['destination'])
                    check('installed_exact.'+row['destination'],{'sha256':row['sha256'],'metadata':row['metadata']},value)
                    rows.append({**row,'installed':value})
            save('installed-'+role+'-before-start.json',{'at':d.stamp(),'stopped':True,'sources':rows})
            op(role,'start','Exact installed source hashes/metadata verified while stopped')
            readiness(role)
            changed.append(role)
            stable_states(changed);verify_sources(changed);safety()
            event('stage_complete',role=role)
        except Exception as error:
            event('deployment_failure',role=role,error_type=type(error).__name__,reason=str(error) if isinstance(error,AssertionError) else 'bounded deployment stage failed')
            # Integrity/readiness failure in a changed service warrants its smallest source rollback.
            rollback(role,'Deployment source/metadata/integrity/readiness verification failure')
            save('deployment-failure.json',{'at':d.stamp(),'role':role,'error_type':type(error).__name__,'remaining_stage_forbidden':True})
            raise
    save('deployment-result.json',{'at':d.stamp(),'status':'PASS_EXACT_INSTRUMENTATION_DEPLOYMENT','sources':verify_sources(changed),'states':stable_states(changed),**safety(),'instrumentation_serving_acceptance':'PENDING','no_direct_Delta3_memory_attestation':True})
    event('deployment_complete',status='PASS')


if __name__=='__main__':
    {'selftest':selftest,'preflight':preflight,'deploy':deploy}[sys.argv[1]]()
