"""Only private offline files. Never activate launchd or run an owner."""
import json
import os
from pathlib import Path
import platform
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import stage_custody_owner as stage


class StagingTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()/'s'

    def test_public_inputs_and_disabled_local_job(self):
        counts, listener, journal = stage.contract(self.root)
        self.assertEqual(sum(counts.values()),0)
        self.assertIsNone(journal)
        job = plistlib.loads(stage.job(self.root,listener))
        self.assertIs(job['Disabled'],True)
        self.assertIs(job['KeepAlive'],False)
        self.assertIs(job['RunAtLoad'],False)
        self.assertEqual(job['ProgramArguments'],[str(self.root/stage.OWNER)])
        self.assertEqual(job['Program'],job['ProgramArguments'][0])
        self.assertEqual(job['Sockets'],{'WorkbenchCustody':dict(
            SockPathMode=384,SockPathName=str(self.root/'review.sock'),
            SockType='stream',SockPassive=True)})
        self.assertFalse(self.root.exists())
        with self.assertRaises(ValueError):stage.job(self.root,'/'+'a'*103)

    def test_no_existing_destination_or_extra_parameters(self):
        with patch.object(stage.custody_service,'_LISTENERS',{'unregistered':None}):
            with self.assertRaises(ValueError):stage.contract(self.root)
        self.root.mkdir()
        with self.assertRaises(FileExistsError):stage.main(['build',str(self.root)])
        with self.assertRaises(SystemExit):stage.main(['build',str(self.root),'extra'])
        self.assertEqual(list(self.root.iterdir()),[])

    def test_incomplete_records_never_reach_verification(self):
        uid = os.getuid()
        peer = ('/not-opened',uid,'0'*40)
        # Shape checks only. No policy registration, identity or key material.
        with patch.object(stage.station_deployment,'_verify') as verify:
            for client,owner in [((uid,),None), ((uid,)*6,()),
                                 ((uid,'','',None,'',b''),(None,)*6)]:
                with self.subTest(length=len(client)), self.assertRaises(ValueError):
                    stage._records(None,client,owner,peer,peer[0])
            verify.assert_not_called()

    def test_compiler_snapshot_is_private_and_pinned(self):
        inputs = stage._Inputs()
        copy = stage._BuildCopy(self.root,inputs)
        self.assertIn('build_station_host.py',inputs.direct)
        self.assertEqual(len(inputs.frozen),len(stage.builder.MODULES))
        for name,expected in inputs.direct.items():
            path, = [p for p in copy.files if p.name==name]
            self.assertTrue(path.is_relative_to(self.root))
            self.assertEqual(stage.digest(path.read_bytes()),expected)
        header = self.root/'adapters/macos/custody_peer.h'
        header.write_bytes(header.read_bytes()+b'\n')
        with self.assertRaises(ValueError):copy.check()

    def test_final_inventory_after_slow_checks(self):
        self.root.mkdir(mode=0o700)
        def make(name,raw):
            p = self.root/name
            p.write_bytes(raw)
            p.chmod(0o600)
            return p
        files = {name:stage.digest(make(name,b'test').read_bytes())
                 for name in (stage.OWNER,stage.JOB)}
        raw = json.dumps(dict(sha256=files)).encode()
        make(stage.REPORT,raw)
        def check(_root,_inputs):
            change()
            return raw
        def replace_directory():
            previous = self.root.with_name('previous')
            self.root.rename(previous)
            self.root.mkdir(mode=0o700)
            for path in previous.iterdir():
                path.rename(self.root/path.name)
        for change in (lambda:self.root.chmod(0o755), lambda:make('unexpected',b''),
                       lambda:(self.root/stage.JOB).chmod(0o644), replace_directory):
            with self.subTest(change=change), patch.object(stage,'snapshot',check):
                with self.assertRaises(ValueError):stage.verify(self.root,stage.digest(raw))
            self.root.chmod(0o700)
            (self.root/'unexpected').unlink(missing_ok=True)
            (self.root/stage.JOB).chmod(0o600)

    @unittest.skipUnless(sys.platform=='darwin' and platform.machine()=='arm64'
                         and sys.version_info[:2]==(3,12),'requires arm64 Darwin 3.12')
    def test_actual_unsigned_stage_and_independent_check(self):
        def cli(*args):
            return subprocess.run([sys.executable,'-I','-S',stage.__file__,*args],
                                  capture_output=True,text=True,timeout=60)
        result = cli('build',self.root)
        self.assertEqual(result.returncode,0,result.stderr)
        expected = stage.digest((self.root/stage.REPORT).read_bytes())
        self.assertIn(expected,result.stdout)
        checked = cli('verify',self.root,expected)
        self.assertEqual(checked.returncode,2)
        self.assertIn('integrity=ok deployment_allowed=false',checked.stdout)
        self.assertIn('custody_service_not_enrolled',checked.stdout)
        self.assertNotIn(str(self.root),checked.stdout)
        data = json.loads((self.root/stage.REPORT).read_bytes())
        self.assertEqual(data['schema'],'workbench.owner-stage/2')
        self.assertEqual(data['build_inputs'],stage._Inputs().direct)
        self.assertIs(data['deployment_allowed'],False)
        self.assertIs(data['socket']['runtime_verified'],False)
        self.assertEqual(data['journal']['preflight'],'not_run')
        with self.assertRaises(ValueError):stage.verify(self.root,'0'*64)
        owner = self.root/stage.OWNER
        owner.chmod(0o700)
        with self.assertRaises(ValueError):stage.verify(self.root,expected)
        owner.chmod(0o600)
        for path in self.root.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
            original = path.read_bytes()
            try:
                path.write_bytes(original+b' ')
                with self.assertRaises(ValueError):stage.verify(self.root,expected)
            finally:
                path.write_bytes(original)
        self.assertEqual(stage.verify(self.root,expected),data)
