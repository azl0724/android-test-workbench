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
from workbench.driver_runtime import tree_digest
from workbench.device_lease import DeviceLease


class GuestCliTests(unittest.TestCase):
    setUp=test_driver_entry.EntryTests.setUp
    args=test_driver_entry.EntryTests.args
    write=test_driver_entry.EntryTests.write

    @unittest.skipUnless(sys.platform=='darwin','requires macOS kernel peer/exit evidence')
    def test_run_retest_kernel_peer_and_replacement(self):
        platform=self.root/'platform-tools';platform.mkdir()
        exe=platform/'adb'
        node=Path(shutil.which('node')).resolve()
        shutil.copy2(node,exe)
        (self.root/'lib').symlink_to(node.parent.parent/'lib',target_is_directory=True)
        def start():
            p=subprocess.Popen([exe,Path(__file__).with_name('guest_socket_server.mjs')],stdout=subprocess.PIPE)
            self.addCleanup(p.stdout.close)
            self.addCleanup(lambda:(p.terminate(),p.wait()) if p.poll() is None else None)
            return p,int(p.stdout.readline())
        first,port=start();_,other=start()
        real=socket.create_connection
        old=self.root/'old.json'
        old.write_text(json.dumps(dict(schema=1,package=self.package,issues=[dict(id='i',kind='app_error')])))
        with patch.dict(os.environ,HOME=str(self.root)),patch('workbench.mac_guest_preflight._platform_pin',return_value=tree_digest(platform)):
            for mode,replace in [('run',False),('retest',False),('run',True)]:
                calls=[]
                def connect(addr,timeout):
                    self.assertEqual(addr,('127.0.0.1',5037))
                    choose=other if replace and calls else port
                    calls.append(choose)
                    return real(('127.0.0.1',choose),timeout)
                extra=['--guest-read-preflight']+(['--report',str(old),'--issue','i'] if mode=='retest' else [])
                with patch('workbench.mac_guest_preflight.socket.create_connection',side_effect=connect):
                    code,folder=execute(self.args(mode,extra))
                r=json.loads((folder/'report.json').read_text())
                self.assertEqual(code,2)
                self.assertNotIn('synthetic-device',json.dumps(r))
                if replace:
                    self.assertIn('guest_service_changed',r['errors'])
                    self.assertNotIn('guest_read_preflight',r)
                else:
                    self.assertIn('guest_read_preflight',r,r['errors'])
                    self.assertEqual(r['guest_read_preflight']['packages']['io.appium.settings'],'present_owner_unknown')
                    self.assertEqual(len(calls),5)
                state=json.loads(next((Path.home()/'.local/state/android-test-workbench/device-leases').glob('*.state')).read_text())
                self.assertEqual(state['status'],'active' if replace else 'clean')
