"""New tooling regressions only. No application tests or recommendation network."""
import json
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import atelier_maintenance_process as p
import atelier_maintenance_runtime as m
import final_retry_atelier_prompt11 as final

G={'available':True,'busy':False,'cooldown_seconds':0}
def status(ready=True,stage=None):return {'HTTP':200 if ready else 503,'body':{'ready':ready,'warming':not ready,'stage':stage or ('ready' if ready else 'load_encoder'),'dense_admission':G,'graph_admission':G}}

class Rig:
    def __init__(self):self.now=0;self.ready_at=35;self.calls=[];self.error_once=False;self.failed=False;self.bad200=False;self.full_failure=False;self.dependency_failure=False;self.fatal=None;self.cool=0;self.health_ready=True;self.count=0
    def clock(self):return self.now
    def sleep(self,n):self.assert_nonnegative(n);self.now+=n
    def assert_nonnegative(self,n):assert n>=0
    def status(self,remaining):
        self.count+=1
        if self.error_once and self.count==1:raise TimeoutError('fixture observation timeout')
        row=status(self.now>=self.ready_at,'failed' if self.failed else None)
        if self.bad200:row=status(False);row['HTTP']=200
        return {'signal':row,'healthy':self.health_ready,'fatal':self.fatal,'catalog':G if self.now>=self.cool else {'available':False,'busy':True,'cooldown_seconds':self.cool-self.now}}
    def dependencies(self,remaining):self.calls.append(('dependencies',self.now));return {'PASS':not self.dependency_failure}
    def full(self,remaining):self.calls.append(('full',self.now));return {'HTTP':503 if self.full_failure else 200,'body':{'status':'ready','semantic_intent_ready':True}}
    def semantic(self,remaining):return status(True)
    def health(self,remaining):return {'healthy':self.health_ready,'fatal':self.fatal}
    def recover(self,error,remaining):self.calls.append(('recover',self.now))
    def run(self,role='AI'):return m.readiness(role,self,clock=self.clock,sleep=self.sleep)

class PolicyTests(unittest.TestCase):
    def test35_second_warmup_no_early_full(self):
        rig=Rig();value=rig.run();self.assertEqual(value['status'],'PASS');self.assertEqual(rig.calls,[('dependencies',35),('full',35)])
    def test_one_transient_observer_timeout_recovers(self):
        rig=Rig();rig.error_once=True;value=rig.run();self.assertEqual(value['status'],'PASS');self.assertEqual(value['observation_recoveries'],1)
    def test_semantic_HTTP200_false_never_passes(self):
        rig=Rig();rig.bad200=True;value=rig.run();self.assertEqual(value['seconds'],180);self.assertEqual(value['full_probes'],0);self.assertEqual(rig.count,36)
    def test_explicit_warmup_failed_immediate(self):
        rig=Rig();rig.failed=True;self.assertEqual(rig.run()['reason'],'explicit_warmup_failure');self.assertEqual(rig.calls,[])
    def test_actual_OOM_is_terminal(self):
        rig=Rig();rig.fatal='OOM';self.assertEqual(rig.run()['reason'],'OOM')
    def test_application_crash_terminal(self):
        rig=Rig();rig.fatal='application_crash';self.assertEqual(rig.run()['reason'],'application_crash')
    def test_warmup165_uses_remaining_overall_budget(self):
        rig=Rig();rig.ready_at=165;self.assertEqual(rig.run()['status'],'PASS');self.assertEqual(rig.calls[-1],('full',165))
    def test_overall_deadline_true180(self):
        rig=Rig();rig.ready_at=1000;value=rig.run();self.assertEqual(value['seconds'],180);self.assertEqual(value['reason'],'overall_startup_deadline')
    def test_recovery_finite_no_application_restart(self):
        rig=Rig();rig.status=lambda remaining:(_ for _ in ()).throw(TimeoutError());value=rig.run();self.assertEqual(value['reason'],'observation_recovery_budget_exhausted');self.assertEqual(len(rig.calls),3)
    def test_catalog_cooldown_observed_without_reset(self):
        rig=Rig();rig.ready_at=0;rig.cool=20;value=rig.run();self.assertEqual(value['status'],'PASS');self.assertEqual(rig.calls[-1],('full',20))
    def test_full_failure_no_full_retry(self):
        rig=Rig();rig.ready_at=0;rig.full_failure=True;value=rig.run();self.assertEqual(value['reason'],'full_readiness_failure');self.assertEqual(value['full_probes'],1)
    def test_dependency_failure_no_catalog_call(self):
        rig=Rig();rig.ready_at=0;rig.dependency_failure=True;value=rig.run();self.assertEqual(value['reason'],'dependency_failure');self.assertEqual(value['full_probes'],0)
    def test_dependency_exception_keeps_receipt(self):
        rig=Rig();rig.ready_at=0
        def fail(remaining):raise p.Failure({'operation':'graph','exception_class':'FixtureGraphError','stderr':'bounded error','exit_code':23})
        rig.dependencies=fail;value=rig.run();self.assertEqual(value['reason'],'full_validation_tool_failure');self.assertEqual(value['rows'][0]['tool_error']['receipt']['exit_code'],23)
    def test_final_semantic_false_fails(self):
        rig=Rig();rig.ready_at=0;rig.semantic=lambda remaining:status(False);self.assertEqual(rig.run()['reason'],'final_semantic_failure')
    def test_waiting_for_health_never_reissues_full(self):
        rig=Rig();rig.ready_at=0;rig.health_ready=False;value=rig.run();self.assertEqual(value['full_probes'],1);self.assertEqual(value['seconds'],180)
    def test_rollback_readiness_uses_same_failure_gate(self):
        rig=Rig();rig.ready_at=0;rig.full_failure=True;self.assertTrue(rig.run()['rollback_trigger'])
    def test_business_body_contract(self):
        rig=Rig();rig.status=lambda remaining:{'signal':{'HTTP':200,'body':{'status':'healthy','database':'connected'}},'healthy':True};self.assertEqual(rig.run('Business')['status'],'PASS')
    def test_business_HTTP200_wrong_body_fails(self):
        rig=Rig();value=rig.run('Business');self.assertEqual(value['seconds'],60);self.assertEqual(value['status'],'FAIL')
    def test_skip_elapsed_poll_slots_not_busy_catchup(self):
        rig=Rig();original=rig.status
        def slow(remaining):rig.now+=8;return original(remaining)
        rig.status=slow;value=rig.run();self.assertTrue(all(row['seconds']%5==0 for row in value['rows']));self.assertEqual([row['seconds'] for row in value['rows']],[0,10,20,30])
    def test_readonly_runtime_rejects_lifecycle(self):
        with tempfile.TemporaryDirectory() as directory:
            io=m.Runtime(directory)
            with self.assertRaises(PermissionError):io.docker('stop','not-a-target')
            with self.assertRaises(PermissionError):io.transport('AI','source')
    def test_invalid_archive_route_before_transport(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):m.Runtime(directory).raw_get('/containers/x/exec')
    def test_archive_GET_covers_all19_governed_destinations_including_frontend(self):
        import base64
        with tempfile.TemporaryDirectory() as directory:
            runtime=m.Runtime(directory)
            with patch.object(runtime,'host_task',return_value={'raw_base64':base64.b64encode(b'fixture').decode()}) as transport:
                for row in final.old.old.expectations():
                    role=row['role'];ident=final.old.old.d.audit.IDENTITIES[role]
                    self.assertEqual(runtime.raw_get('/containers/'+ident+'/archive?path='+row['destination']),b'fixture')
                self.assertEqual(transport.call_count,19)
                self.assertTrue(any(call.args[0]['role']=='Frontend' for call in transport.call_args_list))
    def test_redaction_bearer_URI_and_secret_fields(self):
        text='Authorization: Bearer abcdef123456 password=xyz123456 token=canary https://user:secret@host'
        clean=p.redact(text);self.assertNotIn('abcdef123456',clean);self.assertNotIn('xyz123456',clean);self.assertNotIn('user:secret',clean)
    def test_missing_final_approval_never_calls_docker(self):
        with patch.object(final.old,'reference',return_value={'sha256':'actual'}):
            with self.assertRaises(AssertionError):final.authorize(__file__,'wrong')
    def test_unverified_cleanup_blocks_observer_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            adapter=m.ReadinessAdapter(m.Runtime(directory),'AI','2026-12-04T00:00:00Z')
            with self.assertRaises(p.Failure):adapter.recover(p.Failure({'exception_class':'ChildCleanupUnverified'}),100)
            self.assertEqual(adapter.replacements,0)
    def test_initial_and_rollback_bind_to_same_revised_observer(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(final,'managed_readiness',return_value={'status':'PASS'}) as revised:
            runtime=m.Runtime(directory)
            with final.hooks(runtime,directory):
                final.old.readiness('AI');final.old.old.readiness('AI',True)
            self.assertEqual(revised.call_args_list[0].args,(runtime,'AI',False));self.assertEqual(revised.call_args_list[1].args,(runtime,'AI',True))

class LocalProcessTests(unittest.TestCase):
    def test_process_start_failure_retains_operation_and_cleanup(self):
        raw,receipt=p.run(['atelier-nonexistent-fixture-executable-unique'],'fixture_missing_executable',timeout=1)
        self.assertEqual(receipt['exception_class'],'FileNotFoundError');self.assertEqual(receipt['timeout_layer'],'process_start');self.assertEqual(receipt['exit_code'],None)
    def test_host_nonzero_and_redacted_stderr(self):
        raw,receipt=p.run([sys.executable,'-B','-c',"import sys;sys.stderr.write('password=SYNTHETIC_SECRET_CANARY');raise SystemExit(23)"],'isolated_nonzero',timeout=5)
        self.assertEqual(receipt['exit_code'],23);self.assertNotIn('SYNTHETIC_SECRET_CANARY',receipt['stderr']);self.assertTrue(receipt['cleanup']['host_exited'])
    def test_host_timeout_kills_process_tree_windows_job(self):
        code="import subprocess,sys,time;child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']);print(child.pid,flush=True);time.sleep(30)"
        raw,receipt=p.run([sys.executable,'-B','-u','-c',code],'isolated_host_timeout',timeout=.5)
        self.assertEqual(receipt['timeout_layer'],'host_command');self.assertTrue(receipt['cleanup']['windows_job_closed']);self.assertTrue(receipt['cleanup']['reader_threads_joined'])
        if sys.platform=='win32':
            import ctypes
            from ctypes import wintypes
            k=ctypes.WinDLL('kernel32',use_last_error=True);k.OpenProcess.restype=wintypes.HANDLE;k.OpenProcess.argtypes=[wintypes.DWORD,wintypes.BOOL,wintypes.DWORD];k.GetExitCodeProcess.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.DWORD)];k.CloseHandle.argtypes=[wintypes.HANDLE]
            handle=k.OpenProcess(0x1000,False,int(raw.strip()))
            if handle:
                exit_code=wintypes.DWORD();k.GetExitCodeProcess(handle,ctypes.byref(exit_code));k.CloseHandle(handle);self.assertNotEqual(exit_code.value,259)
    def test_slow6_second_observer_boot_is_not_application_failure(self):
        rows=[];started=time.monotonic()
        with p.Observer(None,'AI',local=True,boot_delay=6,lifetime=20,boot_timeout=12,record=rows.append) as worker:
            self.assertTrue(worker.request('fixture_delay',hard_seconds=2,delay=.01)['completed'])
        self.assertGreaterEqual(time.monotonic()-started,6);self.assertTrue(rows[-1]['remote_cleanup']['verified'])
    def test_child_hard_timeout_exitcode_and_cleanup(self):
        rows=[]
        with p.Observer(None,'AI',local=True,lifetime=15,record=rows.append) as worker:
            with self.assertRaises(p.Failure) as failure:worker.request('fixture_delay',hard_seconds=.3,delay=10)
            self.assertEqual(failure.exception.receipt['timeout_layer'],'child_operation');self.assertEqual(failure.exception.receipt['exit_code'],124)
        self.assertTrue(rows[-1]['remote_cleanup']['verified'])
    def test_child_nonzero_stderr_original_exit(self):
        rows=[]
        with p.Observer(None,'AI',local=True,lifetime=15,record=rows.append) as worker:
            for dependency in ('graph','vector'):
                with self.assertRaises(p.Failure) as stage_failure:worker.request('fixture_dependency_failure',hard_seconds=2,dependency=dependency)
                self.assertEqual(stage_failure.exception.receipt['child_result']['stage'],dependency)
                self.assertEqual(stage_failure.exception.receipt['child_result']['exception_class'],'RuntimeError')
            with self.assertRaises(p.Failure) as failure:worker.request('fixture_nonzero',hard_seconds=2)
            self.assertEqual(failure.exception.receipt['exit_code'],23);self.assertIn('FixtureDependencyError',failure.exception.receipt['stderr']);self.assertNotIn('SYNTHETIC_SECRET_CANARY',failure.exception.receipt['stderr'])
    def test_invalid_child_output_is_not_silent_success(self):
        with p.Observer(None,'AI',local=True,lifetime=15) as worker:
            with self.assertRaises(p.Failure):worker.request('fixture_invalid',hard_seconds=2)
    def test_single_observer_no_overlap(self):
        with p.Observer(None,'AI',local=True,lifetime=15):
            with self.assertRaises(RuntimeError):p.Observer(None,'AI',local=True,lifetime=15)
    def test_actual35s_delayed_process_and_one_transient_recovery(self):
        start=time.monotonic();rows=[]
        class Fixture:
            def __init__(self):self.worker=None;self.first=True;self.full_at=None;self.recoveries=0
            def ensure(self):
                if not self.worker:self.worker=p.Observer(None,'AI',local=True,lifetime=60,record=rows.append)
            def status(self,remaining):
                self.ensure()
                if self.first:
                    self.first=False;self.worker.request('fixture_delay',hard_seconds=.3,delay=10)
                signal=self.worker.request('fixture_status',hard_seconds=2,elapsed=time.monotonic()-start,ready_after=35)
                return {'signal':signal,'healthy':True,'catalog':G}
            def dependencies(self,remaining):return self.worker.request('fixture_dependencies',hard_seconds=2)
            def full(self,remaining):self.full_at=time.monotonic()-start;return self.worker.request('fixture_ready',hard_seconds=2)
            def semantic(self,remaining):return self.worker.request('fixture_status',hard_seconds=2,elapsed=100,ready_after=35)
            def health(self,remaining):return {'healthy':True}
            def recover(self,error,remaining):self.worker.close();self.worker=None;self.recoveries+=1
        fixture=Fixture()
        try:value=m.readiness('AI',fixture)
        finally:
            if fixture.worker:fixture.worker.close()
        self.assertEqual(value['status'],'PASS');self.assertGreaterEqual(fixture.full_at,35);self.assertEqual(fixture.recoveries,1);self.assertTrue(all(row['remote_cleanup']['verified'] for row in rows if row.get('stage')=='cleanup'))

if __name__=='__main__':unittest.main(verbosity=2)
