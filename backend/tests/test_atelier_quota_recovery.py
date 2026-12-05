"""Offline lifecycle/validation tests. No serving process or real network."""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import sys
from threading import Event
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch, Mock

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'backend/tests'),str(ROOT/'backend'),str(ROOT/'AI'),str(ROOT)]
os.environ.update(LUMIERE_LOAD_DOTENV='false',POSTGRES_DB='unused_synthetic',POSTGRES_PASSWORD='unused')
from app.services import atelier_recovery as recovery, atelier_admission as admission, atelier_usage as ledger
from pg_atelier_admission import policy
from pg_atelier_flux_storage import image_policy


class RecoveryLifecycle(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.app=NS(state=NS())
        self.env=patch.dict(os.environ,{'LUMIERE_ATELIER_PERSISTENCE_ENABLED':'true',
            'LUMIERE_ATELIER_RECOVERY_ENABLED':'true','LUMIERE_ATELIER_PERSISTENT_GENERATION_ENABLED':'false',
            'LUMIERE_ATELIER_RECOVERY_INTERVAL_SECONDS':'1','LUMIERE_ATELIER_RECOVERY_BATCH_LIMIT':'2',
            'LUMIERE_ATELIER_RECOVERY_TIME_BUDGET_SECONDS':'1'})
        self.env.start(); self.addCleanup(self.env.stop)

    async def until(self, fn):
        async with asyncio.timeout(3):
            while not fn(): await asyncio.sleep(.01)

    async def test_startup_and_periodic_execution_generation_disabled(self):
        with patch.object(recovery,'recover',return_value=2) as run:
            async with recovery.lifespan(self.app,factory=Mock()):
                await self.until(lambda:run.call_count>=2)
                self.assertEqual(self.app.state.atelier_recovery,{'status':'ok','recovered':2})
                self.assertEqual(run.call_args.args[1],2)
                self.assertEqual(run.call_args.kwargs['time_budget_seconds'],1)
            count=run.call_count
            await asyncio.sleep(.05)
            self.assertEqual(run.call_count,count)
            self.assertFalse(any(t.get_name()=='atelier-recovery' for t in asyncio.all_tasks()))

    async def test_disabled_flags_never_access_database(self):
        for name in ('LUMIERE_ATELIER_PERSISTENCE_ENABLED','LUMIERE_ATELIER_RECOVERY_ENABLED'):
            with patch.dict(os.environ,{name:'false'}),patch.object(recovery,'recover') as run:
                async with recovery.lifespan(self.app,factory=Mock()): await asyncio.sleep(0)
                run.assert_not_called()
                self.assertEqual(self.app.state.atelier_recovery['status'],'disabled')

    async def test_invalid_enabled_configuration_fails_before_task(self):
        for key,value in (('INTERVAL_SECONDS','0'),('BATCH_LIMIT','101'),('TIME_BUDGET_SECONDS','31'),
                          ('BATCH_LIMIT','true'),('INTERVAL_SECONDS','1.0'),('INTERVAL_SECONDS','-1')):
            with patch.dict(os.environ,{'LUMIERE_ATELIER_RECOVERY_'+key:value}),self.assertRaises(ValueError):
                async with recovery.lifespan(self.app): pass
        self.assertFalse(any(t.get_name()=='atelier-recovery' for t in asyncio.all_tasks()))

    async def test_database_exception_visible_retryable_without_startup_failure(self):
        with patch.object(recovery,'recover',side_effect=[RuntimeError('private database URL'),0]) as run:
            with self.assertLogs('uvicorn.error',level='ERROR') as logs:
                async with recovery.lifespan(self.app,factory=Mock()):
                    await self.until(lambda:self.app.state.atelier_recovery['status']=='error')
                    self.assertEqual(self.app.state.atelier_recovery['error_type'],'RuntimeError')
                    self.assertNotIn('private database URL',' '.join(logs.output))
                    await self.until(lambda:run.call_count>=2)
                    await self.until(lambda:self.app.state.atelier_recovery['status']=='ok')

    async def test_slow_database_does_not_block_startup_shutdown_drains_thread(self):
        entered,release=Event(),Event()
        def slow(*args,**kwargs):
            entered.set();release.wait(timeout=3);return 0
        with patch.object(recovery,'recover',side_effect=slow):
            context=recovery.lifespan(self.app,factory=Mock())
            await asyncio.wait_for(context.__aenter__(),timeout=.2)
            await self.until(entered.is_set)
            shutdown=asyncio.create_task(context.__aexit__(None,None,None))
            await asyncio.sleep(.02); self.assertFalse(shutdown.done())
            release.set();await asyncio.wait_for(shutdown,timeout=1)

    async def test_cancellation_drains_batch_without_task_leak(self):
        entered,release=Event(),Event()
        def slow(*args,**kwargs): entered.set();release.wait(timeout=3);return 0
        async def owner():
            async with recovery.lifespan(self.app,factory=Mock()): await asyncio.Event().wait()
        with patch.object(recovery,'recover',side_effect=slow):
            task=asyncio.create_task(owner())
            await self.until(entered.is_set);task.cancel()
            await asyncio.sleep(.02);self.assertFalse(task.done())
            release.set()
            with self.assertRaises(asyncio.CancelledError): await task
        self.assertFalse(any(t.get_name()=='atelier-recovery' for t in asyncio.all_tasks()))

    async def test_feature_disabled_after_start_stops_mutation(self):
        with patch.object(recovery,'recover',return_value=0) as run:
            async with recovery.lifespan(self.app,factory=Mock()):
                await self.until(lambda:run.call_count==1)
                os.environ['LUMIERE_ATELIER_PERSISTENCE_ENABLED']='false'
                await self.until(lambda:self.app.state.atelier_recovery['status']=='disabled')
                self.assertEqual(run.call_count,1)

    async def test_business_lifespan_registration_and_engine_disposal(self):
        from app import main
        ran=[]
        @asynccontextmanager
        async def hook(app):
            ran.append('startup');yield;ran.append('shutdown')
        with (patch.object(main,'atelier_recovery_lifespan',hook),patch.object(main.engine,'dispose') as dispose,
                patch('shared.verified_attributes.reviews_enabled',return_value=False)):
            async with main.lifespan(main.app):
                self.assertEqual(ran,['startup']);dispose.assert_not_called()
            self.assertEqual(ran,['startup','shutdown']);dispose.assert_called_once()
        paths=main.app.openapi()['paths']
        for path in ('/atelier/v1/designs','/admin/atelier/research','/customer/ai/atelier/query','/health/ready',
                     '/atelier/v1/designs/{design_id}/orders','/admin/atelier/designs/{design_id}/review'):
            self.assertTrue(path in paths,path)
        source=(ROOT/'backend/app/main.py').read_text(encoding='utf-8')
        for router in ('atelier_research','atelier_review','atelier_orders','customer_atelier_chat'):
            self.assertIn('app.include_router('+router+'_router)',source)


class QuotaPolicyValidation(unittest.TestCase):
    def test_policy_missing_malformed_and_provider_model_conflict_fail_closed(self):
        for name,fn in (('LUMIERE_ATELIER_ADMISSION_POLICY',admission.load_policy),
                        ('LUMIERE_ATELIER_IMAGE_ADMISSION_POLICY',admission.load_image_policy)):
            for raw in ('','{}','{bad','null'):
                with patch.dict(os.environ,{'LUMIERE_ATELIER_PERSISTENT_GENERATION_ENABLED':'true',
                        'LUMIERE_ATELIER_IMAGE_GENERATION_ENABLED':'true',name:raw}),self.assertRaises(Exception) as caught:
                    fn()
                self.assertEqual(caught.exception.status_code,503)
        for fn,changes in ((policy,{'model':'wrong'}),(policy,{'provider':'cloudflare'}),
                           (policy,{'bound_evidence':''}),(policy,{'approved':False}),
                           (policy,{'reservation_tokens':1}),(image_policy,{'output_bound_verified':False}),
                           (image_policy,{'bound_evidence':''}),(image_policy,{'reservation_neurons':0})):
            with self.assertRaises(ValueError):fn(**changes)

    def test_disabled_generation_policy_never_approves(self):
        with patch.dict(os.environ,{'LUMIERE_ATELIER_PERSISTENT_GENERATION_ENABLED':'false'}):
            for fn in (admission.load_policy,admission.load_image_policy):
                with self.assertRaises(Exception) as caught:fn()
                self.assertEqual(caught.exception.status_code,503)

    def test_recovery_bounds_reject_before_database(self):
        for limit in (0,101,True,'1'):
            with self.assertRaises(ValueError):ledger.recover(None,limit)
        for seconds in (0,31,True,'1'):
            with self.assertRaises(ValueError):ledger.recover(None,time_budget_seconds=seconds)

    def test_policy_approval_fields_are_required(self):
        for fn in (policy,image_policy):
            with self.assertRaises(ValueError):fn(valid_until='2000-01-01T00:00:00Z')
            data=fn().model_dump();data.pop('approved_by')
            with self.assertRaises(ValueError):type(fn()).model_validate(data)
        self.assertIn('valid_until',admission.Policy.model_fields)
        self.assertIn('approved_by',admission.ImagePolicy.model_fields)


if __name__=='__main__': unittest.main(verbosity=2)
