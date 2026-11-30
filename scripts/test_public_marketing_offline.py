"""Focused email/worker acceptance: memory DB only; SMTP/network fail closed."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'backend'),str(ROOT/'backend/tests')]
os.environ.update(LUMIERE_LOAD_DOTENV='false',POSTGRES_DB='offline_unused',
    POSTGRES_PASSWORD='synthetic-only',SMTP_CONFIG_FILE=str(ROOT/'output/public-marketing/absent.env'),
    MARKETING_EMAIL_ENABLED='false',SMTP_HOST='mock.invalid',SMTP_USER='test@example.com',
    SMTP_PASSWORD='synthetic-only',SMTP_FROM='test@example.com')


def main():
    import sqlalchemy as sa
    original = sa.engine.Engine.connect
    def memory_only(engine, *args, **kwargs):
        if engine.dialect.name != 'sqlite' or engine.url.database != ':memory:':
            raise AssertionError('Offline suite permits only SQLite memory databases')
        return original(engine, *args, **kwargs)
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(sa.engine.Engine,'connect',memory_only))
        stack.enter_context(patch('socket.create_connection',side_effect=AssertionError('Network forbidden')))
        stack.enter_context(patch('smtplib.SMTP',side_effect=AssertionError('Real SMTP forbidden')))
        stack.enter_context(patch('smtplib.SMTP_SSL',side_effect=AssertionError('Real SMTP forbidden')))
        from test_marketing_worker_safety import MarketingWorkerSafetyTests
        from test_loyalty_marketing import LoyaltyMarketingTests
        from test_email_integration import EmailIntegrationTests
        from test_loyalty_rewards import RewardTests
        from test_password_reset_smtp_tls import SMTPResetSecurityTests
        suite=unittest.TestSuite()
        for cls,prefixes in [(MarketingWorkerSafetyTests,('test_worker_','test_reset_origin_')),
            (LoyaltyMarketingTests,('test_marketing_',)),
            (EmailIntegrationTests,('test_',)),
            (RewardTests,('test_reward_upgrade_','test_reward_pro_upgrade_',
                                  'test_reward_reset_')),
            (SMTPResetSecurityTests,('test_',))]:
            for name in sorted(cls.__dict__):
                if name.startswith(prefixes):suite.addTest(cls(name))
        output=io.StringIO()
        result=unittest.TextTestRunner(stream=output,verbosity=2).run(suite)
    folder=ROOT/'output/public-marketing';folder.mkdir(parents=True,exist_ok=True)
    (folder/'offline-tests.txt').write_text(output.getvalue(),encoding='utf-8')
    summary=dict(tests=result.testsRun,failures=len(result.failures),errors=len(result.errors),
        skipped=len(result.skipped),success=result.wasSuccessful(),database='SQLite :memory: only',
        real_smtp=False,live_database_access=False)
    (folder/'offline-tests.json').write_text(json.dumps(summary,indent=2),encoding='utf-8')
    print(json.dumps(summary))
    if not result.wasSuccessful():
        print(output.getvalue())
        raise SystemExit(1)


if __name__=='__main__':main()
