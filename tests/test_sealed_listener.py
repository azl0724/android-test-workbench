"""No device requests. A private test child and an opt-in Google host only."""
import importlib.util
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import sysconfig
import tempfile
import time
import unittest
from unittest.mock import patch

from workbench.device_lease import DeviceLease
from workbench.owned_adb import host_owner
from workbench.sealed_listener import SealedListener


@unittest.skipUnless(sys.platform=='darwin' and os.getenv('WB_TEST_OWNED_ADB')=='1',
                     'opt-in Darwin host test')
class SealedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root=Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        (root/'workbench').mkdir()
        (root/'adapters/macos').mkdir(parents=True)
        for name in ('workbench/__init__.py','workbench/build_attended.py',
                     'adapters/macos/mac_attended.m','adapters/macos/sealed_listener.h'):
            shutil.copyfile(Path(__file__).resolve().parents[1]/name,root/name)
        subprocess.run([sys.executable,'-B','-m','workbench.build_attended'],check=True,
                       stdout=subprocess.DEVNULL,cwd=root,timeout=100)
        artifact=root/'workbench'/('_mac_attended'+sysconfig.get_config_var('EXT_SUFFIX'))
        spec=importlib.util.spec_from_file_location('_mac_attended',artifact)
        cls.native=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.native)

    def test_extra_queued_client_vetoes_handoff(self):
        end=time.monotonic()+5
        original=os.unlink
        pool=SealedListener()
        with patch('workbench._mac_attended',self.native,create=True),socket.socket(socket.AF_UNIX) as extra:
            def inject(name,*args,**kw):
                if isinstance(name,str) and name==pool.listener.getsockname():
                    extra.connect(name)
                return original(name,*args,**kw)
            with patch('os.unlink',inject):
                with self.assertRaisesRegex(ValueError,'owned_adb_queue_changed'),pool.prepared(end):
                    self.fail('extra peer admitted')
            self.assertTrue(all(s.fileno()==-1 for s in pool.clients))

    def test_private_google_process_and_exhaustion(self):
        tools=Path(shutil.which('adb')).resolve().parent
        end=time.monotonic()+12
        spawn=subprocess.Popen
        children=[]
        def record(argv,**kw):
            if argv[0]!='/usr/bin/sandbox-exec':return spawn(argv,**kw)
            fd,=kw['pass_fds']
            with socket.fromfd(fd,socket.AF_UNIX,socket.SOCK_STREAM) as listener:
                self.assertTrue(self.native.sealed_queue(fd,SealedListener.CAPACITY))
                self.assertFalse(self.native.sealed_queue(fd,SealedListener.CAPACITY-1))
                with socket.socket(socket.AF_UNIX) as other:
                    with self.assertRaises(FileNotFoundError):other.connect(listener.getsockname())
            child=spawn(argv,**kw)
            children.append(child)
            return child
        with tempfile.TemporaryDirectory() as root, DeviceLease('host-only',root) as lease, \
             patch('workbench._mac_attended',self.native,create=True),patch('subprocess.Popen',record), \
             patch('socket.create_connection',side_effect=AssertionError('TCP fallback')):
            with host_owner(lease,tools,end,sealed=True) as endpoint:
                self.assertEqual(endpoint.address[0],'sealed-unix')
                self.assertEqual(len(children),1)
                other,remote=socket.socketpair()
                with other,remote:
                    self.assertFalse(self.native.sealed_peer(other.fileno(),children[0].pid))
                for _ in range(SealedListener.CAPACITY-1-SealedListener.TERMINAL_STREAMS):
                    self.assertEqual(endpoint(),'0029')
                with self.assertRaisesRegex(ValueError,'pool_exhausted'):endpoint()
            self.assertIsNotNone(children[0].poll())
            with self.assertRaisesRegex(ValueError,'owned_adb_exited'):endpoint()

    @unittest.skipUnless(os.getenv('WB_HOST_DRIVER_CANDIDATE'),'pinned detached core')
    def test_scoped_cli_private_measurement(self):
        import ctypes
        from test_owned_adb_boundaries import OwnershipBoundaryTests
        from workbench.driver_runtime import ManagedAppium
        from workbench.mac_guest_preflight import _mapped_image
        with tempfile.TemporaryDirectory() as tmp:
            runtime=ManagedAppium(os.environ['WB_HOST_DRIVER_RUNTIME'],os.environ['WB_HOST_DRIVER_CANDIDATE'],
                                   shutil.which('node'),Path(tmp)/'unused',tmp,tmp)
            # The CLI fixture launches Python instead of Google ADB. Check the
            # real mapped Python image and both Unix socket identities.
            buf=ctypes.create_string_buffer(4096)
            self.assertGreater(ctypes.CDLL('/usr/lib/libproc.dylib').proc_pidpath(
                os.getpid(),buf,len(buf)),0)
            image=os.stat(buf.value)
            def fixture_image(pid,_,limit):
                return _mapped_image(pid,image,limit)
            with patch('workbench.sealed_listener._mapped_image',fixture_image):
                for command in ('run','retest'):
                    with self.subTest(command=command):
                        OwnershipBoundaryTests().exercise('sealed',runtime,command,native=self.native)
