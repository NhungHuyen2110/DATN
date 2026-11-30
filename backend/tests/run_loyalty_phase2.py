"""Focused Phase 2 regression runner; blocks real DB and SMTP connections.

Run: python backend/tests/run_loyalty_phase2.py
PostgreSQL races are a separate explicit opt-in script.
"""
import importlib
import inspect
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
import sqlalchemy as sa

sys.path[:0]=[str(Path(__file__).resolve().parents[1]),str(Path(__file__).resolve().parent)]
os.environ.update(LUMIERE_LOAD_DOTENV='false',POSTGRES_DB='unused',POSTGRES_PASSWORD='unused')
os.environ['SMTP_CONFIG_FILE'] = str(Path(__file__).parent / 'nonexistent-email-settings')

MODULES=('test_auth_profile','test_cart_api','test_orders_api','test_payments_api',
    'test_coupons_api','test_sepay_api','test_cart_selection','test_loyalty_marketing',
    'test_loyalty_rewards','test_loyalty_migration','test_dashboard_api','test_admin_customers',
    'test_customer_content','test_password_reset_smtp_tls','test_password_reset_migration',
    'test_ai_order_tools','test_email_integration')


def main():
    connect=sa.engine.Engine.connect
    def memory_only(engine,*args,**kwargs):
        if engine.dialect.name!='sqlite' or engine.url.database!=':memory:':
            raise AssertionError('Only isolated memory database connections are allowed')
        return connect(engine,*args,**kwargs)
    with patch.object(sa.engine.Engine,'connect',memory_only),patch('dotenv.load_dotenv'),patch(
            'smtplib.SMTP',side_effect=AssertionError('Real SMTP is forbidden')):
        suite=unittest.TestSuite()
        for name in MODULES:
            module=importlib.import_module(name)
            for obj in vars(module).values():
                if inspect.isclass(obj) and issubclass(obj,unittest.TestCase) and obj.__module__==name:
                    suite.addTests(obj(method) for method in obj.__dict__ if method.startswith('test_'))
                elif inspect.isfunction(obj) and obj.__module__==name and obj.__name__.startswith('test_'):
                    suite.addTest(unittest.FunctionTestCase(obj))
        result=unittest.TextTestRunner(verbosity=1).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__=='__main__':
    raise SystemExit(main())
