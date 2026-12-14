import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_driver_entry
from workbench.cli import execute
from workbench.cli import parser
from workbench.reader_config import PACKAGE
from workbench.driver_runtime import tree_digest
from workbench.device_lease import DeviceLease


class GuestCliTests(unittest.TestCase):
    setUp=test_driver_entry.EntryTests.setUp
    args=test_driver_entry.EntryTests.args
    write=test_driver_entry.EntryTests.write

    def test_full_profile_has_no_preflight_authority_fallback(self):
        with patch('workbench.mac_guest_preflight.read_preflight') as read:
            code,folder=execute(self.args('run',['--guest-read-preflight']))
        self.assertEqual(code,2);read.assert_not_called()
        self.assertEqual(json.loads((folder/'report.json').read_text())['errors'],
                         ['guest_original_resource_authority_unavailable'])

    @unittest.skipUnless(sys.platform=='darwin','requires macOS kernel peer/exit evidence')
    def test_run_retest_kernel_peer_and_replacement(self):
        platform=self.root/'platform-tools';platform.mkdir()
        exe=platform/'adb'
        node=Path(shutil.which('node')).resolve()
        shutil.copy2(node,exe)
        (self.root/'lib').symlink_to(node.parent.parent/'lib',target_is_directory=True)
        def start(mismatch=False):
            p=subprocess.Popen([exe,Path(__file__).with_name('guest_socket_server.mjs')],stdout=subprocess.PIPE,
                               env=dict(os.environ,FIXTURE_MISMATCH=str(int(mismatch))))
            self.addCleanup(p.stdout.close)
            self.addCleanup(lambda:(p.terminate(),p.wait()) if p.poll() is None else None)
            return p,int(p.stdout.readline())
        first,port=start();_,other=start();_,mismatch_port=start(True)
        from workbench.mac_guest_preflight import _open_peer
        old=self.root/'old.json'
        old.write_text(json.dumps(dict(schema=1,package=self.package,issues=[dict(id='i',kind='app_error')])))
        serial=self.root/'selector';serial.write_text('synthetic-device\n');serial.chmod(0o600)
        cfg=self.root/'readonly.json'
        subprocess.run([sys.executable,'-m','workbench','init-guest-read','--serial-file',str(serial),
                        '--sdk',str(self.root),'--output',str(cfg)],check=True,capture_output=True)
        archived=self.root/'clone.json'
        archived.write_text(json.dumps(dict(schema=1,package=PACKAGE,issues=[dict(id='i',kind='app_error')])))
        # Transport regression only. Production authority denial is tested
        # separately with the real CLI and no authority substitution.
        from workbench.guest_baseline import ServiceGeneration
        with patch('workbench.mac_guest_preflight._service_owner_generation',side_effect=ServiceGeneration),patch('workbench.reader_config.verify_original_resource',return_value=None),patch.dict(os.environ,HOME=str(self.root)),patch('workbench.mac_guest_preflight._platform_pin',return_value=tree_digest(platform)):
            for mode,replace,narrow,mismatch in [('run',False,False,False),('retest',False,False,False),
                    ('run',False,True,False),('retest',False,True,False),('run',False,True,True),
                    ('run',True,False,False)]:
                calls=[]
                def connect(*args):
                    choose=mismatch_port if mismatch else other if replace and calls else port
                    calls.append(choose)
                    with patch('workbench.mac_guest_preflight._LOCAL_PEER',('127.0.0.1',choose)):
                        return _open_peer(*args)
                extra=['--guest-read-preflight']+(['--report',str(old),'--issue','i'] if mode=='retest' else [])
                with patch('workbench.mac_guest_preflight._open_peer',side_effect=connect):
                    args=(parser().parse_args([mode,*(['--package',PACKAGE] if mode=='run' else
                        ['--report',str(archived),'--issue','i']), '--output',str(self.root/'out'),
                        '--guest-read-preflight','--guest-read-config',str(cfg)]) if narrow else self.args(mode,extra))
                    with patch.dict(os.environ,HOME=str(self.root/'mismatch') if mismatch else str(self.root)):
                        code,folder=execute(args)
                r=json.loads((folder/'report.json').read_text())
                self.assertEqual(code,2)
                self.assertNotIn('synthetic-device',json.dumps(r))
                if replace or mismatch:
                    self.assertIn('guest_transport_binding' if mismatch else 'guest_service_changed',r['errors'])
                    self.assertNotIn('guest_read_preflight',r)
                else:
                    self.assertIn('guest_read_preflight',r,r['errors'])
                    self.assertEqual(r['guest_read_preflight']['packages']['io.appium.settings'],'present_owner_unknown')
                    self.assertEqual(len(calls),6)
                home=self.root/'mismatch' if mismatch else self.root
                state=json.loads(next((home/'.local/state/android-test-workbench/device-leases').glob('*.state')).read_text())
                self.assertEqual(state['status'],'active' if replace or mismatch else 'clean')
