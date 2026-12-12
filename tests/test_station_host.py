"""Local launcher without an issuer. No phone, adb, prompt or Appium."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import unittest
from unittest.mock import patch

from workbench import station_worker
from workbench.cli import fingerprint
from workbench.device_lease import DeviceLease

ROOT = Path(__file__).resolve().parents[1]


class StationHostTests(unittest.TestCase):
    def test_worker_is_not_the_station(self):
        self.assertEqual(station_worker.interpreter(),sys.executable)
        with patch.object(sys,'builtin_module_names',('workbench._mac_attended',)), \
             patch.object(sys,'_base_executable',sys.executable):
            with self.assertRaisesRegex(ValueError,'station_worker_identity'):
                station_worker.interpreter()

    @unittest.skipUnless(sys.platform=='darwin' and platform.machine()=='arm64'
                         and sys.version_info[:2]==(3,12),'Darwin 3.12 embedded host')
    def test_isolated_process(self):
        from test_observed_home import setup_case
        with ExitStack() as stack:
            f=setup_case(stack)
            host=f.root/'隔离 host'
            built=subprocess.run([sys.executable,'-I','-S',str(ROOT/'scripts/build_station_host.py'),
                                  str(host)],capture_output=True,timeout=105)
            self.assertEqual(built.returncode,0,built.stderr[-300:])
            self.assertIn(b'separate worker; no activation',built.stdout)
            self.assertIn(b'product opener constructed; no custody invocation',built.stdout)
            image=host/'workbench-host'
            symbols=subprocess.check_output(['/usr/bin/nm',str(image)],text=True)
            for name in ('Enrollment','Authorize','Redeem','Revoke'):
                self.assertIn(' T _WBCustody'+name+'\n',symbols)
            # Approve only the bytes in this isolated verifier test. The
            # executable itself remains unenrolled and never receives a key.
            from test_station_deployment import enroll, Station
            from workbench import station_deployment as deployment
            digest=deployment._sha(image.read_bytes())
            self.assertIn(digest.encode(),built.stdout)
            with ExitStack() as verification:
                fixture=enroll(verification,f.root,Station('healthy'),image=digest)
                self.assertEqual(deployment._launcher()[0],digest)
                self.assertFalse(fixture.messages)
                self.assertEqual(deployment._sha(image.read_bytes()),digest)
            env=dict(HOME=str(f.root),PYTHONPATH=str(f.root),PYTHONHOME=str(f.root),
                     PATH='',LC_ALL='C',PYTHONUTF8='0')
            (f.root/'sitecustomize.py').write_text('raise SystemExit(99)')
            (f.root/'workbench.py').write_text('raise SystemExit(99)')
            def invoke(*args,expected=2):
                p=subprocess.run([str(image),*args],cwd=f.root,env=env,
                                 capture_output=True,timeout=10)
                self.assertEqual(p.returncode,expected,p.stderr[-200:])
                self.assertNotIn(b'Traceback',p.stderr)
                return p
            invoke('--check-build',expected=0)
            def preflight(envelope):
                r=invoke('--check-deployment')
                self.assertEqual(json.loads(r.stdout),dict(release_envelope=envelope,
                    release_policy=False,station_builtin=True,custodian_linked=False,status='blocked'))
            # Actual compiled reader in the isolated process, not a plugin.
            proof=host/'station-release.v1'
            preflight('missing')
            public,scope,pin,signature=fixture.proof
            body=(b'WBREL001'+len(public).to_bytes(2,'big')+len(signature).to_bytes(2,'big')+
                  scope.encode()+pin.encode()+public+signature)
            proof.write_bytes(body)
            preflight('present_unverified')  # fixture signature is not an installed policy
            proof.write_bytes(body[:-1])
            preflight('invalid')
            proof.unlink()
            proof.symlink_to(image)
            preflight('invalid')
            proof.unlink()
            for cmd in ('run','retest'):
                self.assertIn('私有',invoke(cmd,'--help',expected=0).stdout.decode('utf-8'))
            for cmd in ('-c','-m','inspect-quarantine','init-guest-read'):
                self.assertIn(b'station_command_scope',invoke(cmd).stderr)
            self.assertIn(b'station_requires_protected_task',
                          invoke('run','--package',f.package,'--guest-read-preflight').stderr)
            rule=dict(id='home',name='Home',steps=[{'expect':{'desc':'home'}}])
            rules=f.root/'rules'
            rules.write_text(json.dumps(dict(rules=[rule])))
            old=f.root/'old'
            old.write_text(json.dumps(dict(schema=1,package=f.package,issues=[
                dict(id='one',kind='business_assertion',rule_id='home')],
                rule_hashes={'home':fingerprint(rule)})))
            with patch.dict(os.environ,HOME=str(f.root)):
                lease=DeviceLease(f.profile['serial'])
                lease.__enter__()
                stack.callback(lease.release)
                for cmd in ('run','retest'):
                    output=f.root/('报告 '+cmd)
                    extra=(['--package',f.package,'--max-actions','0'] if cmd=='run' else
                           ['--issue','one','--report',str(old)])
                    process=invoke(cmd,'--device-profile',str(f.p),'--task-config',str(f.t),
                                   '--output',str(output),'--rules',str(rules),*extra)
                    self.assertIn('退出码 2',process.stdout.decode('utf-8'))
                    result,=output.glob('*/report.json')
                    report=json.loads(result.read_bytes())
                    self.assertEqual((report['mode'],report['errors']),(cmd,['station_custodian_not_linked']))
                    self.assertFalse(any(output.glob('*-driver-private')))
            files=host/'payload/workbench'
            shadow=files/'__pycache__'
            shadow.mkdir()
            self.assertIn(b'station_host_integrity',invoke('--check-build').stderr)
            shadow.rmdir()
            (files/'cli.py').write_text('raise SystemExit(99)')
            self.assertIn(b'station_host_integrity',invoke('run','--help').stderr)
