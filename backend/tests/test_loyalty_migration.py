"""Compile additive PostgreSQL migration without opening a connection."""
import io
from pathlib import Path
import unittest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory


class LoyaltyMigrationTests(unittest.TestCase):
    def test_single_head_and_additive_sql(self):
        script=ScriptDirectory.from_config(Config(str(Path(__file__).resolve().parents[1]/'alembic.ini')))
        self.assertEqual(script.get_heads(),['20261201_0018'])
        revision=script.get_revision('20261130_0015')
        self.assertEqual(revision.down_revision,'20261129_0014')
        output=io.StringIO()
        with Operations.context(MigrationContext.configure(dialect_name='postgresql',opts={'as_sql':True,'output_buffer':output})):
            revision.module.upgrade()
        sql=output.getvalue()
        for table in ('loyalty_accounts','loyalty_transactions','marketing_campaigns','campaign_recipients'):
            self.assertIn('CREATE TABLE '+table,sql)
        for forbidden in ('DROP ','DELETE FROM ','TRUNCATE ','UPDATE '):
            self.assertNotIn(forbidden,sql)
        self.assertIn('UNIQUE (order_id, event_type)',sql)
        self.assertIn('UNIQUE (campaign_id, user_id)',sql)
        self.assertIn('DEFAULT false',sql)
        with self.assertRaises(RuntimeError): revision.module.downgrade()
