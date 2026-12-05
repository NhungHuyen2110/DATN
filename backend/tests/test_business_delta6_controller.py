"""Offline deployment-transport regression; no Docker or network operations."""
import io
from pathlib import Path
import sys
import tarfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'scripts'))
import deploy_atelier_business_delta6 as controller


class Delta6ControllerTests(unittest.TestCase):
    def test_archive_transport_preserves_root_and_app_owners_without_cli_rewrite(self):
        files=[{'role':'Business','path':'backend/app/routers/orders.py','destination':'/srv/backend/app/routers/orders.py'},
            {'role':'Business','path':'backend/app/core/private_routes.py','destination':'/srv/backend/app/core/private_routes.py'}]
        metadata={files[0]['path']:dict(uid=0,gid=0,mode=0o755),files[1]['path']:dict(uid=10001,gid=10001,mode=0o644)}
        payload=io.BytesIO()
        with zipfile.ZipFile(payload,'w') as archive:
            for f in files:archive.writestr(f['path'],b'# isolated source fixture\n')
        calls=[]
        stub=SimpleNamespace(api=lambda *a,**kw:calls.append((a,kw)))
        with patch.dict(sys.modules,{'safe_docker':stub}),patch.object(controller,'run',side_effect=AssertionError('CLI transport forbidden')):
            with zipfile.ZipFile(payload) as archive:controller.copy_files({'files':files},archive,metadata)
        self.assertEqual(len(calls),2)
        for f,(args,kwargs) in zip(files,calls):
            self.assertEqual(args[0],'PUT');self.assertIn('copyUIDGID=false&noOverwriteDirNonDir=true',args[1])
            self.assertTrue(kwargs['binary_tar'])
            with tarfile.open(fileobj=io.BytesIO(args[2])) as archive:
                member,=archive.getmembers()
                self.assertEqual(member.name,f['destination'].lstrip('/'))
                self.assertEqual({k:getattr(member,k) for k in ('uid','gid','mode')},metadata[f['path']])

    def test_rollback_removal_is_limited_to_exact_previously_absent_file(self):
        with patch.object(controller,'run') as run:
            with self.assertRaises(AssertionError):controller.remove_new_file({'destination':'/srv/backend/app/routers/orders.py','sha256':'a'*64})
            run.assert_not_called()
            controller.remove_new_file({'destination':'/srv/backend/app/core/private_routes.py','sha256':'b'*64})
            args=run.call_args.args[0]
            self.assertEqual(args[:4],['exec','-u','0',controller.B])
            self.assertIn('not p.is_symlink()',args[-1]);self.assertIn('b'*64,args[-1])


if __name__=='__main__':unittest.main(verbosity=2)
