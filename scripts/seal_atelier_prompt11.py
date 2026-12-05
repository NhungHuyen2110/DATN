"""Validate and seal Prompt11 source/rollback artifacts; never mutate runtime."""
import ast
import base64
import hashlib
import importlib.util
import io
import json
from pathlib import Path, PurePosixPath
import sys
import tarfile
from unittest.mock import patch

import prepare_atelier_prompt11b as b

ROOT=b.ROOT
OUT=b.OUT
SEALED=ROOT/'.local-tmp/atelier-prompt11/sealed-catalog-repair'
MANIFEST=SEALED/'manifest.json'
PROPOSAL=ROOT/'docs/ATELIER_PROMPT11_DEPLOYMENT_PROPOSAL.json'
TRANSPORT=ROOT/'.local-tmp/docker-controlled-deployment-step4/safe_docker.py'


def write_new(path,body):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('xb') as stream:stream.write(body)


def json_new(path,value):
    write_new(path,(json.dumps(value,ensure_ascii=False,indent=2)+'\n').encode())


def tar_body(files,kind):
    output=io.BytesIO()
    with tarfile.open(fileobj=output,mode='w',format=tarfile.USTAR_FORMAT) as archive:
        for row in files:
            data=(ROOT/(row['candidate_path'] if kind=='source' else row['rollback_path'])).read_bytes()
            member=tarfile.TarInfo(row['destination'].lstrip('/'))
            member.size=len(data)
            for key,value in row['metadata'].items():setattr(member,key,value)
            member.uname=member.gname=''
            archive.addfile(member,io.BytesIO(data))
    return output.getvalue()


def validate_archive(raw,rows,kind):
    if not isinstance(raw,bytes) or len(raw)>65536:raise ValueError('Archive bound/type')
    expected={row['destination'].lstrip('/'):row for row in rows}
    with tarfile.open(fileobj=io.BytesIO(raw),mode='r:') as archive:
        members=archive.getmembers()
        if len(members)!=len(expected) or len({m.name for m in members})!=len(members):raise ValueError('Member count/duplicates')
        if {m.name for m in members}!=set(expected):raise ValueError('Unexpected member path')
        for member in members:
            path=PurePosixPath(member.name)
            if not member.isfile() or member.issym() or member.islnk() or path.is_absolute() or '..' in path.parts or member.linkname:
                raise ValueError('Unsafe archive member')
            row=expected[member.name]
            if any(getattr(member,k)!=v for k,v in row['metadata'].items()):raise ValueError('Wrong metadata')
            body=archive.extractfile(member).read()
            expected_sha=row['sha256'] if kind=='source' else row['pre_sha256']
            if b.sha(body)!=expected_sha:raise ValueError('Wrong source body')


def prepare():
    baseline=b.read(OUT/'effective-baseline.json')
    receipts={name:b.read(OUT/name) for name in ('final-business.json','response-edges.json','atelier-compatibility.json','integrated-pg.json')}
    assert all(value['status']=='PASS' for value in receipts.values())
    ai=b.read(ROOT/'.local-tmp/atelier-prompt11/candidate-AI-tests.json')
    files=[]
    for role,path,module,receipt in (
        ('Business','backend/app/routers/catalog.py','app.routers.catalog',receipts['final-business.json']),
        ('AI','AI/jewelry_agents/business_catalog.py','jewelry_agents.business_catalog',ai)):
        old=next(r for r in baseline['sources'] if r['role']==role and r['destination']=='/srv/'+path)
        candidate=ROOT/'.local-tmp/atelier-prompt11/candidate'/path
        # Match bytes to the exact text compiled by the tested in-memory loader.
        body=candidate.read_text(encoding='utf-8-sig').encode()
        assert b.sha(body)==receipt['source_hashes'][module]
        candidate.write_bytes(body)
        rollback=OUT/'effective'/role/path
        assert b.sha(rollback.read_bytes())==old['sha256']
        ast.parse(body)
        if role=='Business':
            for name in ('response-edges.json','atelier-compatibility.json','integrated-pg.json'):
                assert receipts[name]['source_hashes'][module]==b.sha(body)
        files.append({'role':role,'path':path,'destination':'/srv/'+path,
            'candidate_path':candidate.relative_to(ROOT).as_posix(),
            'rollback_path':rollback.relative_to(ROOT).as_posix(),
            'pre_sha256':old['sha256'],'sha256':b.sha(body),
            'metadata':old['observed']['metadata'],'rollback_metadata':old['observed']['metadata'],
            'source_bytes':len(body),'rollback_bytes':len(rollback.read_bytes()),'new':False})
    archives=[]
    for role in ('Business','AI'):
        rows=[r for r in files if r['role']==role]
        for kind in ('source','rollback'):
            raw=tar_body(rows,kind);validate_archive(raw,rows,kind)
            target=SEALED/(role.lower()+'-'+kind+'.tar')
            write_new(target,raw)
            archives.append({'role':role,'kind':kind,**b.ref(target),'generic_64KiB_bound_satisfied':len(raw)<=65536})
    manifest={'at':b.stamp(),'status':'SEALED_SOURCE_ONLY_NOT_DEPLOYED',
        'purpose':'A worker serialization + cancellation-safe catalog Session cleanup; C worker-owned snapshot HTTP reuse.',
        'files':files,'archives':archives,'target_ids':{k:baseline['states'][k]['id'] for k in ('Business','AI')},
        'effective_baseline':b.ref(OUT/'effective-baseline.json'),
        'source_validation_receipts':[b.ref(OUT/name) for name in receipts],
        'inherited_AI_receipt':b.ref(ROOT/'.local-tmp/atelier-prompt11/candidate-AI-tests.json'),
        'generic_transport':b.ref(TRANSPORT),'application_root_modified':False,
        'approval_required':True,'deployment_authorized':False}
    json_new(MANIFEST,manifest)
    proposal=proposal_body(manifest,baseline)
    json_new(PROPOSAL,proposal)
    print(json.dumps({'manifest':b.ref(MANIFEST),'archives':archives,'proposal':b.ref(PROPOSAL)}))


def proposal_body(manifest,baseline):
    original=b.read(ROOT/'docs/ATELIER_PROMPT10_DEPLOYMENT_PROPOSAL.json')
    paths={role:'/containers/'+manifest['target_ids'][role]+'/archive?path=/&copyUIDGID=false&noOverwriteDirNonDir=true' for role in ('Business','AI')}
    return {
        'at':b.stamp(),'status':'A_C_FINAL_SOURCE_PASS_SEALED_DEPLOYMENT_APPROVAL_REQUIRED',
        'approved':False,'deployment_executed':False,
        'purpose':'One bounded maintenance window to install two exact A+C catalog source files; no schema/config/provider/commerce change.',
        'manifest':b.ref(MANIFEST),'archives':manifest['archives'],'files':manifest['files'],
        'targets':{role:{'container_id':baseline['states'][role]['id'],
            'current_started_at':baseline['states'][role]['started_at'],
            'preserve_image':baseline['states'][role]['image'],
            'full_container_seal':baseline['states'][role]} for role in ('Business','AI')},
        'effective_baseline':b.ref(OUT/'effective-baseline.json'),
        'effective_overlap':{
            'Prompt10':'Business catalog.py and AI business_catalog.py deliberately supersede only their two accepted Prompt10 hashes. Both keep all Prompt10 correlation, events, budgets and query/DTO/response spans.',
            'Prompt09_v2':'AI business_catalog.py overlap preserves SharedReadGate4s/cooldown10s,3s HTTP timeout,<=2 page readers. public_recommendation.py,retrieval.py,retrieval_limits.py remain at accepted effective versions; final snapshots/RRF/dense/graph/structured preserved.',
            'Delta3_Delta6':'All remaining effective source destinations and metadata remain exactly baseline. Delta3 intentionally supersedes Delta6 atelier_orders overlap; compare effective merged expectations, never stale Delta6 bytes.',
            'complete_merged_expectations':baseline['sources']},
        'transport':{'method':'Established raw Docker archive API PUT of each entire original sealed tar; copyUIDGID=false&noOverwriteDirNonDir=true.',
            'paths':paths,'generic_max_bytes':65536,'generic_helper':b.ref(TRANSPORT),
            'all_archives_within_generic_bound':True,'no_limit_override_or_custom_large_archive_adapter':True,
            'rules':['Bind full container ID, role, source/rollback kind, exact digest/size and API path before every PUT.',
                'Validate exactly one regular unique member per archive, exact body/UID/GID/mode/mtime; reject symlinks/traversal/duplicates/extra files.',
                'No CLI cp install, repack, split, substitution, new bytes or source rewriting at execution time.',
                'Source file metadata and rollback metadata are identical to captured baseline; no PYTHONPATH/config/image changes.']},
        'preflight_requirements':[
            'A new explicit operator approval must reference this exact proposal, manifest and all four archive hashes/sizes; record real receipt, never invent approval or accept residual risk.',
            'Verify all artifact/test/helper hashes, one-member archive safety and exact metadata; run mocked generic transport/archive validator before any stop.',
            'Verify exactly seven running container IDs/config/image/mount/networks/static IPs/aliases/start seals against effective baseline. Stop if unexplained drift.',
            'Verify19 effective source/metadata destinations and every intentional overlap; retain exact rollback archives and all prior manifests/backups.',
            'Fresh read-only protected DB identity/revision/36 table digests and55sessions, image/artifact/usage/hold/design/quote/ledger seals compared with Prompt10 accepted evidence. Investigate legitimate session lifecycle separately; do not ignore changes in business tables.',
            'Read-only Neo4j/Qdrant identities/count/dimension/Cosine checks, containment flags/twoCLOSEDcampaigns/policies absent and generation/payment/custom commerce disabled. No model/provider/metadata call.',
            'Confirm log budgets and rotation, declared PID1 parity diagnostics and recovery state; diagnostic scope remains declared modules, not invented direct Delta3 PID1-memory attestation.',
            'Declare the complete32GET serving workload and cancellation/abort rules before mutation. No extra serving experiment on the old runtime.'],
        'deployment_sequence_AFTER_EXPLICIT_NEW_APPROVAL':[
            'Complete fresh exact preflight and mocked transport checks; capture prior state and safety receipts.',
            'Business: stop once (grace25s), install exact business-source.tar via generic archive PUT, verify bytes/metadata while stopped, start once; observe bounded readiness.',
            'AI: stop once (grace25s), install exact ai-source.tar via generic archive PUT, verify bytes/metadata while stopped, start once; observe bounded readiness/semantic warmup.',
            'Verify all19 effective source destinations, all container seals except approved Business/AI start timestamps, loaded PID1 declared parity and exact2 source hashes. Five other services unchanged.',
            'Run targeted installed-source child regressions: AI41 and Business20 service-qualified executions, zero real sockets/DB access for those unit/ASGI suites. Test modules only in memory; no application overrides. Retain all failures.',
            'Only after installation/readiness/regressions/safety PASS run the finite acceptance cohort below, once. Never repeat to get a clean sample.',
            'Capture all request/page/call/Business/metrics/resource observations, then fresh read-only protected data/security/source verification and honest Scope A decision. Source rollback only if a declared trigger applies.'],
        'readiness_bound':{
            'Business':{'wall_seconds':60,'max_ready_GETs':20,'per_GET_timeout_seconds':2,'interval_seconds':1,
                'required':'HTTP200 /health/ready; container healthy; expected declared PID1 parity; no source/data drift'},
            'AI':{'wall_seconds':90,'max_ready_GETs':30,'max_semantic_GETs':30,'per_GET_timeout_seconds':2,'interval_seconds':1,
                'required':'HTTP200 /health/ready; healthy; /health/semantic ready=true with unchanged retrieval admission contracts'},
            'observation':'Record every attempt, stop at wall-clock or call bound, whichever first. Readiness-origin catalog snapshots logged separately from workload; never counted as acceptance requests.',
            'no_configuration_timeout_increase':True},
        'service_operation_budget':{
            'per_changed_service':{'deployment_stop':1,'deployment_start':1,'conditional_rollback_stop':1,'conditional_rollback_start':1},
            'overall_max_stop':4,'overall_max_start':4,'other_five_services_restarts':0,
            'mutation_archives_max':{'source_PUTs':2,'rollback_PUTs':2},'automatic_deployment_retries':0},
        'installed_source_regressions':{
            'AI_executions':41,'Business_executions':20,'total_service_qualified_executions':61,
            'AI_selection_receipt':b.ref(ROOT/'.local-tmp/atelier-prompt11/candidate-AI-tests.json'),
            'Business_selection_receipts':[b.ref(OUT/n) for n in ('final-business.json','response-edges.json','atelier-compatibility.json')],
            'requirements':'Import installed application bytes from container disk; compare exact hashes first; inject only retained test/fixture modules. Do not override application modules to manufacture a PASS. Targeted test fixtures must use get_catalog_db for override or factory injection. Existing SQL profiling fixture is not discovered against the new Response-returning endpoint.',
            'isolated_PG_evidence':b.ref(OUT/'integrated-pg.json'),
            'isolated_real_HTTP_timeout_evidence':b.ref(OUT/'integrated-pg-timeout.json'),
            'no_rerun_782':True},
        'actual_serving_validation_plan':acceptance_plan(),
        'rollback':{
            'archives':[r for r in manifest['archives'] if r['kind']=='rollback'],
            'triggers':['Installed bytes/metadata/target mismatch or unapproved config/network/container drift attributable to the window.',
                'Bounded Business or AI readiness exhausted.',
                'Installed-source regression, new payload/authorization/privacy/final-validation/worker-cleanup defect attributable to delta.',
                'Unexpected protected data/security/provider activity: stop workload and contain, preserve evidence; no DB/config rollback or speculative extra restart.'],
            'existing_503':'Abort workload on any non200/degraded/correctness failure and settle in-flight reads. Historical/recurring catalog503 alone does not prove A+C regression; retain exact new traces. Do not automatically remove accepted Prompt09 behavior.',
            'scope':'At most one exact source-only rollback stop/install/start per changed service. Restore only that service one approved file with exact old metadata; leave data/schema/config unchanged. Recheck baseline sources/flags/safety/readiness. No repeated deployment attempt.',
            'paired_rule':'If acceptance requires returning to pre-window state, roll back both modified services within their respective budgets; never roll back a service that was not changed.'},
        'protected_runtime_data':{
            'fresh_preparation':'Seven container seals and19 effective source/metadata destinations read-only verified; no protected dataset reread or write in Prompt11B.',
            'inherited':'Prompt10 DB lumiere_test_original_data,revision20261203_0020,36tables,55sessions,500products/499public/hidden1;Neo4j500/2500,Qdrant500IDs/384/Cosine;5images/10usage/300holds;twoCLOSEDcampaigns/policiesabsent;ringrevision1/selectedimage/NULLquote/estimate.',
            'must_freshly_verify_before_and_after_deployment':True,
            'test_database':'Only separate restored *_test database, separate non-superuser test role and random owned schemas used. All five created schemas from Prompt11B attempts dropped and absence asserted; no protected application dataset mutation.'},
        'evidence_limits':[
            'HistoricalPrompt09 23/25HTTP200+2/25HTTP503 remains unchanged. Prompt10 successful16GET does not erase failures.',
            'A removes proven synchronous image metadata work from event loop; new catalog dependency fixes demonstrated cancellation cleanup omission. C reduces fixture Session/TCPsetup5->3 while keeping5GETs. Historical503 deep cause not established.',
            'No production speedup or invented latency/reliability SLA. Prompt11A one-loopback timing45.576ms before/47.858ms after is not an improvement claim.',
            'Isolated A+C/PostgreSQL and mocked source adapters are distinct from installed-source and actual Business/AI PID1 acceptance.',
            'Catalog remains OPEN, Scope A item2 PARTIAL and production BLOCKED pending serving evaluation and any explicit operator local acceptance decision. Scope B/C/provider/payment/commerce not authorized.'],
        'single_operator_decision_required':'Approve exactly this sealed A+C proposal, manifest/four archives and bounded operation/regression/32GET validation/conditional rollback plan in one maintenance window. This approval does not accept residual risk, close Scope A or activate production/Scope B/C.'}


def acceptance_plan():
    return {
        'purpose':'One finite two-cohort acceptance episode after A+C is installed; verify both repair mechanisms and repeated lifecycle behavior, not a stress test or retry-until-pass.',
        'anchors':[2,33,11,12,3,7,4,6],'number':4,'max_concurrency':2,
        'cohorts':[
            {'name':'comparable','sequential':8,'concurrency2':8,'order':'Anchors in the inherited order; every request attempted at most once.'},
            {'name':'lifecycle_repeat','sequential':8,'concurrency2':8,'order':'Same anchors after one30s observation-only gap; no provider/extra recommendation requests during gap.'}],
        'planned_recommendation_GETs':32,'maximum_attempts':32,'maximum_checked_items':128,
        'why_more_than16':'The second bounded matched cohort tests accumulated Session/worker/DB cleanup after repeated complete snapshots and checks recurrence across an observation gap; one16GET cohort alone cannot distinguish first-use success from progressive resource retention. All cohort results are retained.',
        'ingress':'Existing http://127.0.0.1:18080/ai/recommendations/v2; use current public identity semantics,personalized=false; no product/customer/brief writes.',
        'client_timeout_seconds':15,'no_HTTP_retry':True,
        'logical_catalog_call_upper_bound':64,'page_GET_upper_bound_without_coalescing':320,
        'readiness_probes_separate':True,
        'observation_budget':{'metric_snapshots_per_service':6,
            'resource_sampling':'At most120 samples/service and120 read-onlyPG activity samples over <=60s around cohorts/gap, no more than2Hz. Reuse Prompt10 bounded fields/redaction; no raw query/customer payload logs.',
            'safe_readonly_diagnostics':'One before/after declared PID1 diagnostic per service and whole protected data/source/index verification; account independently from32recommendationGETs.'},
        'assertions':[
            'Exact two installed source/metadata hashes, both actual PID1 declared source parity and all19 effective expectations; source imported in child is not direct PID1 proof.',
            'Every completed successful request must be HTTP200,statusok,personalizedfalse,4unique candidates,noanchor,nohidden1,verified_sourcebusiness_api; current PostgreSQL names/Decimal prices/stock>0/visibility must agree. Never accept stale/partial results.',
            'Structured/dense/graph full-source availability on every attempted successful request; no degraded result is silently accepted.',
            '64 logical catalog_call events (32initial/32final) only if all32complete successfully. Correlate each emitted leader snapshot/page read ID to its Business event; followers legitimately coalesce, do not invent follower-to-read mappings.',
            'Final authoritative validation remains in the installed public function and final phase trace for each successful request; mutation-between-phases semantics inherit isolated PG invalidation tests, no protected mutation is permitted.',
            'Compare per-phase/page GET/decode/queue, Business acquire/count/pagequery/public_dto and entry-to-headers/full response distributions with retained Prompt10 comparable cohort, both cohorts reported separately and pooled. Do not infer a pure serialization/DNS/TCP/GIL split from these spans.',
            'Check worker/session/socket/DBresource behavior and post-cohort idle recovery within existing observation interval; no assumed pool occupancy from config. Scheduling isolation proved by exact installed source+child tests; current telemetry can reveal recurrence of pre-header delays, but cannot prove every production image stat thread or actual TCP reuse count.',
            'Retain allnon200/degraded/cancelled/error/requestID/sourcefailure/timeout/cooldown observations. Log bounded<=2048bytes/event and4096attemptbudget/service; no IDs as Prometheus labels; rotation10m×3 preserved.',
            'Fresh36table/seal/session-lifecycle/index/image/design/ledger/hold/policy/flag/source/container checks; no provider/payment/commerce or privacy change.'],
        'abort':'On first non200/degraded/correctness/source/security/data failure: stop scheduling, settle only already in-flight requests (<=2), record planned/attempted/completed/cancelled exactly; do not retry or run cohort2 to mask failure.',
        'latency_decision':'Report min/median/p95/max with finite sample size and per-anchor comparable distributions, stage timings and any recurrence. No invented SLA and no assertion that lower latency resolves historical503.',
        'Scope_A_item2_decision':{
            'matrix_status_before':'PARTIAL_ADMISSION_REPAIR_DEPLOYED_BOUNDED_PASS_CURRENT_CATALOG_TIMEOUT_RECURRENCE_OPEN',
            'new_failure':'Recurring current503/degraded/incorrect result is active unresolved failure. Keep OPEN/PARTIAL; use exact new trace to formulate one falsifiable next technical question or operator stop/rollback decision.',
            'clean_episode':'Successful bounded serving plus exact installed/safety/source validation establishes acceptance only for stated local scope. Historical root cause can remain uncertain without claiming ongoing failure has been observed.',
            'risk_if_uncertain':'Unmeasured tail probability under other loads and historical outage causality remain specific residual uncertainty. Operator may explicitly accept local bounded-use risk or request a concrete new technical check; agent must not accept it or silently mark matrix PASS.',
            'production':'Keep production blockers and no quality/SLA/real-money/readiness expansion. No endless investigation or further identical serving sample without a new testable question and new scope.'}}


def validate():
    proposal=b.read(PROPOSAL);manifest=b.read(MANIFEST)
    assert proposal['files']==manifest['files'] and proposal['archives']==manifest['archives']
    for reference in [proposal['manifest'],*proposal['archives']]:
        assert b.ref(ROOT/reference['path'])=={k:reference[k] for k in ('path','sha256','bytes')}
    for reference in manifest['archives']:
        rows=[r for r in manifest['files'] if r['role']==reference['role']]
        raw=(ROOT/reference['path']).read_bytes()
        validate_archive(raw,rows,reference['kind'])
    spec=importlib.util.spec_from_file_location('prompt11_safe_docker',TRANSPORT)
    generic=importlib.util.module_from_spec(spec);spec.loader.exec_module(generic)
    captured=[]
    class Pipe:
        def __init__(self):self.body=bytearray();self.closed=False
        def write(self,data):
            n=min(len(data),333);self.body.extend(data[:n]);return n
        def close(self):self.closed=True
    class Reply:
        status=204
        def __init__(self,*args):pass
        def begin(self):pass
        def read(self,*args):return b''
    for archive in manifest['archives']:
        raw=(ROOT/archive['path']).read_bytes();pipe=Pipe()
        with patch('builtins.open',return_value=pipe),patch.object(generic.http.client,'HTTPResponse',Reply):
            generic.api('PUT',proposal['transport']['paths'][archive['role']],raw,binary_tar=True)
        header,body=bytes(pipe.body).split(b'\r\n\r\n',1)
        assert body==raw and b'Content-Length: '+str(len(raw)).encode() in header and pipe.closed
        captured.append({'role':archive['role'],'kind':archive['kind'],'entire_exact_bytes':True,'partial_writes_handled':True,'closed':True})
    rejected=0
    for raw in (b'x'*65537,bytearray(b'x')):
        with patch('builtins.open',side_effect=AssertionError('Must reject before opening Docker pipe')):
            try:generic.api('PUT','/fixture',raw,binary_tar=True)
            except generic.SafeFailure:rejected+=1
            else:raise AssertionError('Generic bound not enforced')
    for archive in manifest['archives']:
        rows=[r for r in manifest['files'] if r['role']==archive['role']]
        raw=(ROOT/archive['path']).read_bytes()
        for mutation in ('body','mode','path','duplicate','symlink'):
            with tarfile.open(fileobj=io.BytesIO(raw),mode='r:') as source:
                member=source.getmembers()[0];body=source.extractfile(member).read()
            stream=io.BytesIO()
            if mutation=='body':body=b'altered'+body
            if mutation=='mode':member.mode=0o777
            if mutation=='path':member.name='../escape'
            if mutation=='symlink':member.type=tarfile.SYMTYPE;member.linkname='/escape';body=b''
            member.size=len(body)
            with tarfile.open(fileobj=stream,mode='w',format=tarfile.USTAR_FORMAT) as dest:
                dest.addfile(member,io.BytesIO(body))
                if mutation=='duplicate':dest.addfile(member,io.BytesIO(body))
            try:validate_archive(stream.getvalue(),rows,archive['kind'])
            except ValueError:rejected+=1
            else:raise AssertionError('Tampered archive accepted: '+mutation)
    report={'at':b.stamp(),'status':'PASS','archives_validated':4,'mocked_transports':captured,
        'negative_cases_rejected':rejected,'real_Docker_mutations':0,'generic_transport_limit':65536,
        'proposal':b.ref(PROPOSAL),'manifest':b.ref(MANIFEST),'generic_transport':b.ref(TRANSPORT)}
    b.save('sealed-validation.json',report)
    print(json.dumps(report))


def final_proposal():
    assert not PROPOSAL.exists(), 'Preserve the earlier unapproved proposal draft first'
    assert b.read(OUT/'integrated-pg-timeout.json')['status']=='PASS'
    json_new(PROPOSAL,proposal_body(b.read(MANIFEST),b.read(OUT/'effective-baseline.json')))
    print(json.dumps({'proposal':b.ref(PROPOSAL),'manifest':b.ref(MANIFEST)}))


if __name__=='__main__':{'prepare':prepare,'validate':validate,'final-proposal':final_proposal}[sys.argv[1]]()
