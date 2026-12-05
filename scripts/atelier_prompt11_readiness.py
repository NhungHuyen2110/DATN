"""Finite maintenance observation policy. No lifecycle, networking or application imports."""
import math
import time

AI_PLAN={'wall_seconds':180,'warmup_seconds':150,'interval_seconds':5,
         'max_semantic_observations':30,'max_full_probes':1,'full_timeout_seconds':6}
BUSINESS_PLAN={'wall_seconds':60,'interval_seconds':5,'max_full_probes':12,'full_timeout_seconds':2}

def admitted(value):
    return (isinstance(value,dict) and value.get('available') is True
            and value.get('busy') is False and value.get('cooldown_seconds')==0)

def semantic_ready(row):
    body=row.get('body',{})
    return (row.get('HTTP')==200 and body.get('ready') is True
            and body.get('warming') is False and body.get('stage')=='ready'
            and admitted(body.get('dense_admission')) and admitted(body.get('graph_admission')))

def observe(role,probe,context,*,clock=time.monotonic,sleep=time.sleep,emit=lambda row:None,start=None):
    """Adapters receive remaining wall time; calls serial, missed fixed slots skipped.

    context performs read-only health/resource/trace observations, including catalog
    worker completion and existing cooldown. Only probe('full') may retrieve catalog.
    A failed full probe is terminal. There is no automatic expensive retry or reset.
    """
    if role not in ('AI','Business'):raise ValueError('Unapproved role')
    plan=AI_PLAN if role=='AI' else BUSINESS_PLAN
    start=clock() if start is None else start
    deadline=start+plan['wall_seconds'];slot=0;rows=[];full=0;sem=0
    phase='semantic' if role=='AI' else 'business';last_context={};full_ok=False
    def finish(status,reason):
        return {'status':status,'reason':reason,'seconds':clock()-start,'rows':rows,
                'semantic_observations':sem,'full_probes':full,'rollback_required':status!='PASS',
                'automatic_deployment_retry':False,'plan':plan}
    def call(kind,cap):
        remaining=deadline-clock()
        if remaining<=0:return {'error_type':'DeadlineExceeded'}
        try:return probe(kind,min(cap,remaining))
        except Exception as error:
            row={'error_type':type(error).__name__}
            if type(error).__name__=='TimeoutExpired':row['fatal']='probe_process_deadline'
            return row
    while clock()<deadline:
        target=start+slot*plan['interval_seconds']
        if target>=deadline:
            if clock()<deadline:sleep(deadline-clock())
            break
        if target>clock():sleep(target-clock())
        if clock()>=deadline:break
        row={'slot':slot,'seconds':clock()-start,'phase':phase}
        # One context observation per occupied slot; no overlapping subprocesses.
        try:last_context=context(deadline-clock())
        except Exception as error:last_context={'error_type':type(error).__name__,'fatal':'observation_failed'}
        row['context']=last_context
        if last_context.get('fatal'):
            rows.append(row);emit(row);return finish('FAIL',last_context['fatal'])
        if clock()>=deadline:
            rows.append(row);emit(row);break
        if phase=='semantic':
            if clock()-start>=plan['warmup_seconds']:
                rows.append(row);emit(row);return finish('FAIL','semantic_startup_deadline')
            sem+=1;row['semantic']=call('semantic',2)
            if row['semantic'].get('fatal'):
                rows.append(row);emit(row);return finish('FAIL',row['semantic']['fatal'])
            body=row['semantic'].get('body',{})
            if body.get('stage')=='failed':
                rows.append(row);emit(row);return finish('FAIL','warmup_failed')
            if semantic_ready(row['semantic']):phase='drain'
        if phase=='drain':
            gate=last_context.get('catalog',{})
            if admitted(gate):
                if deadline-clock()<20:
                    rows.append(row);emit(row);return finish('FAIL','insufficient_full_validation_budget')
                full+=1;row['full']=call('full',plan['full_timeout_seconds'])
                body=row['full'].get('body',{})
                if row['full'].get('HTTP')!=200 or body.get('status')!='ready' or body.get('semantic_intent_ready') is not True:
                    rows.append(row);emit(row);return finish('FAIL','full_readiness_failed')
                row['dependencies']=call('dependencies',8)
                if row['dependencies'].get('PASS') is not True:
                    rows.append(row);emit(row);return finish('FAIL','required_dependency_failed')
                row['semantic_final']=call('semantic',2);sem+=1
                if not semantic_ready(row['semantic_final']):
                    rows.append(row);emit(row);return finish('FAIL','semantic_changed_during_full_validation')
                full_ok=True;phase='health'
        elif phase=='business':
            full+=1;row['full']=call('full',plan['full_timeout_seconds'])
            if row['full'].get('HTTP')==200 and row['full'].get('body',{}).get('status')=='healthy' and row['full'].get('body',{}).get('database')=='connected':
                full_ok=True;phase='health'
        rows.append(row);emit(row)
        if full_ok and last_context.get('healthy') is True and clock()<deadline:
            return finish('PASS','full_dependencies_and_docker_health')
        # Stay on the fixed grid, skipping elapsed slots; never catch up in a burst.
        slot=max(slot+1,math.floor((clock()-start)/plan['interval_seconds'])+1)
    return finish('FAIL','startup_deadline')
