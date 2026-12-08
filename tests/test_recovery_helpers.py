import os
import socket
import struct
import subprocess
import tempfile
import unittest
from contextlib import contextmanager
from unittest.mock import Mock,patch
from workbench import recovery_helpers as h
from workbench.helper_admission import PACKAGES


class HelperTests(unittest.TestCase):
    def test_source_projects_only_positive_clean_signals(self):
        self.assertEqual(h.NAMES,PACKAGES)
        for pidfn,user,expected in [
            ("echo 21",0,b'PPP\n'),("echo '21 43'",0,b'PPP\n'),("return 1",0,b'UUU\n'),
            ("echo 21;return 1",0,b'UUU\n'),("echo 21;echo warning >&2",0,b'UUU\n'),
            ("printf 21",0,b'UUU\n'),("printf '21\\n43\\n'",0,b'UUU\n'),
            ("echo 21",1,b'')]:
            src=f'am(){{ echo {user}; }}; pidof(){{ {pidfn}; }};\n'+h._COMMAND
            p=subprocess.run(['/bin/bash','-c',src],capture_output=True)
            self.assertEqual((p.stdout,p.stderr,p.returncode),(expected,b'',51 if user else 0))

    def test_locked_operation_single_frame_cancel_and_stale(self):
        from workbench.device_lease import DeviceLease,LeaseBlocked
        from workbench.lease_recovery import inspect_quarantine
        for mode in ('healthy','deny','changed','truncated','duplicate'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,HOME=tmp):
                lease=DeviceLease('fixture')
                with lease:pass
                state=next(lease.directory.glob('*.state'));before=state.read_bytes()
                sent=[]; revoked=[]
                @contextmanager
                def selection(serial,stable,_stage,deadline):
                    with self.assertRaisesRegex(LeaseBlocked,'device_busy'):inspect_quarantine(lease)
                    with _pair() as (client,peer):
                        proxy=Mock(wraps=client)
                        def send(frame):
                            sent.append(frame)
                            count=client.send(frame);self.assertEqual(peer.recv(8192),frame)
                            data=b'PUU' if mode=='truncated' else b'PUU\n'
                            peer.sendall(b'OKAY'+struct.pack('<BI',1,len(data))+data+
                                         struct.pack('<BI',3,1)+b'\0')
                            peer.shutdown(socket.SHUT_WR)
                            return count
                        proxy.send.side_effect=send
                        def guard():
                            stable()
                            if revoked:raise ValueError('guest_selection_peer_changed')
                        yield proxy,dict(reply='OKAY',transport_id=12),guard,guard
                def perform(op):
                    self.assertIs(type(op),h._HelperAttempt)
                    if mode=='deny':raise ValueError('attended_not_authorized')
                    if mode=='changed':revoked.append(True)
                    op._consume()
                    if mode=='duplicate':
                        with self.assertRaisesRegex(ValueError,'consumed'):op._consume()
                with tempfile.NamedTemporaryFile(dir=tmp) as f,patch.object(h,'retained_selection',selection),patch(
                        'workbench._mac_attended',Mock(console_session=lambda:3,perform_helpers=perform),create=True),patch(
                        'sys.stdout',f):
                    reason=inspect_quarantine(lease,helper_serial='fixture')
                    f.seek(0);data=f.read()
                self.assertEqual(state.read_bytes(),before)
                self.assertEqual(sent,[] if mode in ('deny','changed') else [h._HelperAttempt._frame])
                if mode in ('healthy','duplicate'):
                    self.assertEqual(reason,'helper_signals_observed')
                    self.assertIn(b'"ownership": "unknown"',data)
                else:self.assertFalse(data)


@contextmanager
def _pair():
    a,b=socket.socketpair()
    with a,b:yield a,b
