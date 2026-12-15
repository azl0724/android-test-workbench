"""No network target, emulator, shared server or Appium session."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from workbench.device_lease import DeviceLease
from workbench.owned_adb import host_owner


class OwnedADBTests(unittest.TestCase):
    def test_inactive_lease_never_launches(self):
        with tempfile.TemporaryDirectory() as root, patch('subprocess.Popen') as launch:
            with self.assertRaisesRegex(ValueError,'owned_adb_platform|guest_lease_changed'):
                with host_owner(DeviceLease('fixture',root),root,time.monotonic()+1):
                    self.fail('missing lease')
            launch.assert_not_called()

    @unittest.skipUnless(sys.platform=='darwin' and os.getenv('WB_TEST_OWNED_ADB')=='1',
                         'opt-in pinned Darwin foreground ADB only')
    def test_real_listener_generation_and_exit(self):
        tools=Path(shutil.which('adb')).resolve().parent
        spawn=subprocess.Popen
        children=[]
        def record(argv, **kw):
            self.assertEqual(len(kw['pass_fds']),1)
            fd,=kw['pass_fds']
            self.assertEqual(argv[-4:],['-L',f'acceptfd:{fd}','server','nodaemon'])
            for key in ('ADB_USB','ADB_MDNS','ADB_EMU'):
                self.assertEqual(kw['env'][key],'0')
            child=spawn(argv,**kw)
            children.append(child)
            return child
        with tempfile.TemporaryDirectory() as root, DeviceLease('host-only',root) as lease:
            for stop in (False,True):
                with self.subTest(stop=stop),patch('workbench.owned_adb.subprocess.Popen',
                        side_effect=lambda argv,**kw: record(argv,**kw)
                        if argv[0]=='/usr/bin/sandbox-exec' else spawn(argv,**kw)):
                    with host_owner(lease,tools,time.monotonic()+8) as version:
                        self.assertEqual(version(),'0029')
                        child=children[-1]
                        if stop:
                            child.terminate()
                            child.wait(timeout=2)
                            with self.assertRaisesRegex(ValueError,'owned_adb_exited'):
                                version()
                    self.assertIsNotNone(child.poll())
                    with self.assertRaisesRegex(ValueError,'owned_adb_exited'):
                        version()
            self.assertEqual(len(children),2)
