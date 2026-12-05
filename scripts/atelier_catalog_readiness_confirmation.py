"""Opt-in Prompt15 host readiness confirmation; application and old gates unchanged.

Only an exactly correlated catalog-page ReadTimeout can enter confirmation.
No full probe during cooldown, unfinished snapshot or late Business work.
"""
import copy, datetime, math, time
import atelier_maintenance_runtime as base

MAX_CONFIRMATIONS=2
POLL_SECONDS=5
COOLDOWN_SECONDS=10
COOLDOWN_GUARD_SECONDS=1
FINAL_CHECK_RESERVE_SECONDS=19  # unchanged semantic host9 + Docker health10
FULL_HOST_SECONDS=13

def terminal(reason):return {'classification':'TERMINAL','reason':reason,'drained':False}
def trace_state(full,logs,wall_time=None):
    """No remote calls. Unknown/malformed/mismatched evidence fails closed."""
    if full.get('HTTP')!=503 or full.get('body')!={'detail':'Business catalog unavailable'}:
        return terminal('not_exact_catalog_503')
    ident=full.get('request_id')
    if not isinstance(ident,str) or not ident or full.get('sent_request_id',ident)!=ident:
        return terminal('missing_or_mismatched_probe_request_id')
    try:
        ai=logs['AI']['events'];business=logs['Business']['events']
        if any(logs[role].get('unknown_trace_keys') for role in ('AI','Business')):return terminal('unknown_trace_fields')
        calls=[r for r in ai if r.get('event')=='catalog_call']
        matching=[r for r in calls if r.get('parent_id')==ident]
        if len(matching)!=1:return terminal('missing_or_duplicate_correlated_catalog_call')
        call=matching[0]
        if max(calls,key=lambda r:r['at'])!=call:return terminal('intervening_catalog_call')
        if call.get('outcome')!='error' or call.get('error_type')!='SourceUnavailable':
            return terminal('unapproved_catalog_error_type')
        cooldown=call['cooldown_seconds']
        if isinstance(cooldown,bool) or not isinstance(cooldown,(int,float)) or not math.isfinite(cooldown) or not 0<=cooldown<=COOLDOWN_SECONDS:
            return terminal('invalid_cooldown_evidence')
        datetime.datetime.fromisoformat(call['at'].replace('Z','+00:00'))
        pages=[r for r in ai if r.get('event')=='catalog_page' and r.get('parent_id')==ident and r.get('phase')==call.get('phase')]
        failures=[r for r in pages if r.get('outcome')=='error']
        if not failures or any(r.get('error_type')!='ReadTimeout' or r.get('http_status') is not None for r in failures):
            return terminal('not_correlated_page_read_timeout')
        if any(r.get('outcome') not in ('ok','error') or (r.get('outcome')=='ok' and r.get('http_status')!=200) for r in pages):
            return terminal('invalid_page_outcome')
        read_ids={r.get('read_id') for r in pages}
        if len(read_ids)!=1 or not next(iter(read_ids)):return terminal('ambiguous_snapshot_identity')
        read_id=next(iter(read_ids))
        snapshots=[r for r in ai if r.get('event')=='catalog_snapshot' and r.get('parent_id')==ident and r.get('phase')==call.get('phase')]
        if len(snapshots)>1:return terminal('duplicate_snapshot')
        if snapshots and (snapshots[0].get('read_id')!=read_id or snapshots[0].get('outcome')!='error' or snapshots[0].get('error_type')!='ReadTimeout'):
            return terminal('snapshot_failure_not_read_timeout')
        if len({r.get('page') for r in pages})!=len(pages) or len({r.get('child_id') for r in pages})!=len(pages):
            return terminal('duplicate_page_identity')
        complete=set(r.get('page') for r in pages)=={1,2,3,4,5}
        joins=[]
        for page in pages:
            rows=[r for r in business if r.get('event')=='catalog_business' and
                all(r.get(k)==page.get(k) for k in ('parent_id','read_id','child_id','page','phase'))]
            if len(rows)>1:return terminal('duplicate_business_completion')
            if rows and (rows[0].get('outcome')!='ok' or rows[0].get('http_status')!=200):
                return terminal('business_completion_failed')
            if rows:joins.append(rows[0])
        for row in snapshots+joins:
            datetime.datetime.fromisoformat(row['at'].replace('Z','+00:00'))
        return {'classification':'TRANSIENT_CATALOG_PAGE_READ_TIMEOUT','reason':'exact_Prompt14_failure_pattern',
            'request_id':ident,'read_id':read_id,'drained':bool(snapshots) and complete and len(joins)==5,
            'cooldown_seconds_reported':cooldown,'timestamp_basis':'Container UTC is correlation evidence only; waits use host monotonic elapsed time',
            'catalog_call':call,'pages':pages,'snapshot':snapshots[0] if snapshots else None,'business_completions':joins}
    except (KeyError,TypeError,ValueError,OverflowError):return terminal('malformed_trace_evidence')

class ConfirmationAdapter(base.ReadinessAdapter):
    def __init__(self,runtime,role,since,*,clock=time.monotonic,sleep=time.sleep,wall_clock=time.time):
        if role!='AI':raise ValueError('Confirmation applies only to AI full readiness')
        super().__init__(runtime,role,since,clock=clock)
        self.sleep=sleep;self.wall_clock=wall_clock;self.full_history=[];self.confirmation_events=[]
    def event(self,value):
        row=copy.deepcopy(value);self.confirmation_events.append(row)
        self.runtime.record({'operation':'catalog_readiness_confirmation',**row})
    def _full_once(self,remaining):return super().full(remaining)
    def _logs(self):return self.runtime.logs(self.since)
    def _before_confirmation(self,remaining):
        semantic=self.semantic(remaining())
        if not base.semantic_ready(semantic):return terminal('semantic_regression_before_confirmation')
        health=self.health(remaining())
        if health.get('fatal') or health.get('healthy') is not True:return terminal('health_failure_before_confirmation')
        return {'classification':'READY_TO_CONFIRM','semantic':semantic,'health':health}
    def full(self,remaining):
        deadline=self.clock()+remaining
        left=lambda:max(0.,deadline-self.clock())
        last=None
        def fail(reason):
            self.event({'stage':'terminal','reason':reason,'remaining_seconds':left(),'actual_full_probes':len(self.full_history)})
            raise base.process.Failure({'status':'FAIL','exception_class':'CatalogReadinessConfirmationRejected','operation':'full_readiness',
                'reason':reason,'last_actual_full':last,'full_history':self.full_history})
        for attempt in range(MAX_CONFIRMATIONS+1):
            if attempt:
                if left()<FULL_HOST_SECONDS+FINAL_CHECK_RESERVE_SECONDS:fail('insufficient_overall_deadline_for_confirmation_and_final_checks')
                before=self._before_confirmation(left)
                self.event({'stage':'before_confirmation','attempt':attempt,'evidence':before})
                if before['classification']=='TERMINAL':fail(before['reason'])
                if left()<FULL_HOST_SECONDS+FINAL_CHECK_RESERVE_SECONDS:fail('insufficient_deadline_after_preconfirmation_checks')
            if left()<=0:fail('overall_readiness_deadline')
            last=self._full_once(left())
            self.full_history.append({'attempt':attempt,'kind':'initial' if attempt==0 else 'confirmation','response':copy.deepcopy(last)})
            self.event({'stage':'actual_full_response','attempt':attempt,'response':last,'remaining_seconds':left()})
            if left()<=0:fail('overall_readiness_deadline')
            if last.get('HTTP')==200:
                # The unchanged outer state machine still verifies body, semantic and health.
                return {**last,'full_probe_history':copy.deepcopy(self.full_history),'confirmation_attempts':attempt}
            if attempt==MAX_CONFIRMATIONS:fail('confirmation_limit_exhausted')
            # Start a FULL cooldown after observing this failure. Never subtract
            # container wall timestamps from the Windows host clock.
            cooldown_ready=self.clock()+COOLDOWN_SECONDS+COOLDOWN_GUARD_SECONDS
            drain_ready=None
            while left()>0:
                if left()<FULL_HOST_SECONDS+FINAL_CHECK_RESERVE_SECONDS:fail('insufficient_overall_deadline_for_confirmation_and_final_checks')
                evidence=trace_state(last,self._logs(),self.wall_clock())
                if evidence.get('drained'):
                    if drain_ready is None:drain_ready=self.clock()+COOLDOWN_GUARD_SECONDS
                else:drain_ready=None
                self.event({'stage':'cooldown_and_drain_observation','after_attempt':attempt,'evidence':evidence,'remaining_seconds':left(),
                    'host_monotonic_cooldown_remaining':max(0,cooldown_ready-self.clock()),
                    'host_monotonic_drain_guard_remaining':max(0,drain_ready-self.clock()) if drain_ready is not None else None})
                if left()<=0:fail('overall_readiness_deadline')
                if evidence['classification']=='TERMINAL':fail(evidence['reason'])
                if evidence['drained'] and self.clock()>=max(cooldown_ready,drain_ready):break
                # No full/dependency/application request while waiting. Log polling only.
                self.sleep(min(POLL_SECONDS,left()))
            else:fail('overall_readiness_deadline')
        fail('confirmation_limit_exhausted')

def readiness(runtime,role,since,*,clock=time.monotonic,sleep=time.sleep,wall_clock=time.time,emit=lambda row:None):
    adapter=ConfirmationAdapter(runtime,role,since,clock=clock,sleep=sleep,wall_clock=wall_clock) if role=='AI' else base.ReadinessAdapter(runtime,role,since,clock=clock)
    result=None
    try:
        # A separate cleanup finally follows the gate deadline, within main/rollback budget.
        with runtime.phase(role+'_readiness',base.LIMITS[role+'_startup']):
            result=base.readiness(role,adapter,clock=clock,sleep=sleep,emit=emit)
            if role=='AI':
                result.update(base_full_state_entries=result['full_probes'],full_probes=len(adapter.full_history),
                    confirmation_attempts=max(0,len(adapter.full_history)-1),full_probe_history=adapter.full_history,
                    confirmation_events=adapter.confirmation_events,
                    initial_failed_full_probe_preserved=bool(adapter.full_history and adapter.full_history[0]['response'].get('HTTP')!=200))
    finally:adapter.close()
    return result
