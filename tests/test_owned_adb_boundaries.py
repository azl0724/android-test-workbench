"""Exercise a real inherited listener and delayed exit without any Android tools."""
from contextlib import ExitStack, contextmanager
from pathlib import Path
import hashlib
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from workbench.device_lease import DeviceLease
from workbench import owned_adb as owner
from workbench import run_resource
from workbench.run_helper_builds import _BUILDS, _SERVICE

PEER = """
import signal, socket, sys, struct
if sys.argv[2]=='wait':signal.signal(signal.SIGTERM, signal.SIG_IGN)
def frame(conn):
    head=conn.recv(4,socket.MSG_WAITALL)
    return conn.recv(int(head,16),socket.MSG_WAITALL) if head else None
held=None
with socket.socket(fileno=int(sys.argv[1])) as listener:
    while True:
        conn,_=listener.accept()
        command=frame(conn)
        if command==b'host:tport:serial:synthetic':
            tid=8 if held and sys.argv[2]=='changed' else 7
            conn.sendall(b'OKAY'+struct.pack('=Q',tid))
            if held is None:
                held=conn
                continue
            with conn:
                query=frame(conn)
                if query is None: continue
                assert tid==7 and query==sys.argv[3].encode()
                raw=sys.argv[4].encode()
                conn.sendall(b'OKAY'+struct.pack('<BI',1,len(raw))+raw+struct.pack('<BIB',3,1,0))
            continue
        with conn:
            if command==b'host:version':
                conn.sendall(b'OKAY00040029')
"""


class OwnershipBoundaryTests(unittest.TestCase):
    def exercise(self, mode):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            home=Path(tmp)
            (home/'.android').mkdir()
            (home/'.android/adbkey').touch(mode=0o600)
            (home/'adb').write_bytes(b'not executable')
            lease=stack.enter_context(DeviceLease('synthetic',home))
            original=subprocess.Popen
            children=[]
            endpoints=[]
            reads=[]
            def launch(argv, **kw):
                if argv[0]!='/usr/bin/sandbox-exec':
                    return original(argv,**kw)
                fd,=kw['pass_fds']
                with socket.fromfd(fd,socket.AF_INET,socket.SOCK_STREAM) as sock:
                    endpoints.append(sock.getsockname())
                payload=''.join(f'{b.package} {b.version} {b.sha256}\n' for b in _BUILDS)
                child=original([sys.executable,'-I','-c',PEER,str(fd),mode,_SERVICE,payload],pass_fds=(fd,))
                children.append(child)
                wait=child.wait
                def interrupt(**options):
                    child.wait=wait
                    signal.raise_signal(signal.SIGINT)
                if mode=='wait':child.wait=interrupt
                return child
            generation=owner.ServiceGeneration
            def init():
                if mode=='released':lease.release()
                return generation()
            def peer(*args):
                reads.append(True)
                return children[-1].pid
            for name, value in [('sys.platform','darwin'),('platform.machine',lambda:'arm64'),
                                ('pwd.getpwuid',lambda uid:type('Fixture',(),{'pw_dir':tmp})),
                                ('_verify_platform',lambda *_:None),
                                ('_ADB',hashlib.sha256((home/'adb').read_bytes()).hexdigest()),
                                ('ServiceGeneration',init),('_peer',peer),('subprocess.Popen',launch)]:
                stack.enter_context(patch('workbench.owned_adb.'+name,value))
            try:
                if mode in ('measured','changed'):
                    @contextmanager
                    def bind(op,fields,finish,end):
                        self.assertEqual(fields['transport'],7)
                        self.assertEqual(fields['peer'],endpoints[0])
                        yield
                    sources=Mock(phase=bind)
                    with owner.host_owner(lease,home,time.monotonic()+5) as endpoint:
                        end=time.monotonic()+4
                        with self.assertRaisesRegex(ValueError,'owned_adb_target'):
                            with endpoint.selection('other',lambda:None,end):self.fail()
                        with patch.object(run_resource,'retained_selection') as shared:
                            scope=run_resource._selected_scope('synthetic',lease,sources,lambda:None,
                                                               end,endpoint=endpoint)
                            if mode=='changed':
                                with self.assertRaisesRegex(ValueError,'helper_build_transport_changed'):
                                    with scope:self.fail('wrong transport admitted')
                            else:
                                with scope as (check,_):
                                    self.assertEqual(check(),end)
                                with self.assertRaisesRegex(ValueError,'released'):check()
                            shared.assert_not_called()
                    self.assertIsNotNone(children[0].poll())
                    return
                if mode=='released':
                    with self.assertRaisesRegex(ValueError,'guest_lease_changed'):
                        with owner.host_owner(lease,home,time.monotonic()+3):self.fail('admitted')
                    self.assertEqual((len(children),len(reads)),(0,0))
                    return
                with self.assertRaises(KeyboardInterrupt):
                    with owner.host_owner(lease,home,time.monotonic()+3) as version:
                        self.assertEqual(version(),'0029')
                self.assertEqual(len(children),1)
                self.assertIsNotNone(children[0].poll())
                with socket.socket() as probe:
                    probe.settimeout(.3)
                    self.assertNotEqual(probe.connect_ex(endpoints[0]),0)
            finally:
                for child in children:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=2)

    def test_release_before_launch(self):
        self.exercise('released')

    def test_interrupt_wait_reaps_foreground_and_listener(self):
        self.exercise('wait')

    def test_two_connections_one_private_listener_no_shared_fallback(self):
        for case in ('measured','changed'):
            with self.subTest(case=case):self.exercise(case)
