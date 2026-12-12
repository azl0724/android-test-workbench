import os
import hashlib
import io
import json
from pathlib import Path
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
        from workbench.cli import main
        from workbench.reader_config import SCOPE
        for mode in ('healthy','deny','changed','truncated','duplicate','all_unknown',
                     'write_deadline','write_console','write_peer','sync_deadline','sync_console','sync_peer'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,HOME=tmp):
                lease=DeviceLease('fixture')
                with lease:pass
                state=next(lease.directory.glob('*.state'));before=state.read_bytes()
                sent=[]; revoked=[]; delayed=[]
                cfg=Path(tmp)/'fixture.json';cfg.write_text(json.dumps(dict(SCOPE,serial='fixture',sdk=tmp)));cfg.chmod(0o600)
                @contextmanager
                def selection(serial,stable,_stage,deadline):
                    with self.assertRaisesRegex(LeaseBlocked,'device_busy'):inspect_quarantine(lease)
                    with _pair() as (client,peer):
                        proxy=Mock(wraps=client)
                        def send(frame):
                            sent.append(frame)
                            count=client.send(frame);self.assertEqual(peer.recv(8192),frame)
                            data=b'PUU' if mode=='truncated' else b'UUU\n' if mode=='all_unknown' else b'PUP\n'
                            peer.sendall(b'OKAY'+struct.pack('<BI',1,len(data))+data+
                                         struct.pack('<BI',3,1)+b'\0')
                            peer.shutdown(socket.SHUT_WR)
                            return count
                        proxy.send.side_effect=send
                        def guard():
                            stable()
                            if revoked or (delayed and mode.endswith('_peer')):raise ValueError('guest_selection_peer_changed')
                        yield proxy,dict(reply='OKAY',transport_id=12),guard,guard
                def perform(op):
                    self.assertIs(type(op),h._HelperAttempt)
                    if mode=='deny':raise ValueError('attended_not_authorized')
                    if mode=='changed':revoked.append(True)
                    op._consume()
                    if mode=='duplicate':
                        with self.assertRaisesRegex(ValueError,'consumed'):op._consume()
                def clock():return 100 if delayed and mode.endswith('_deadline') else 10
                def console():return 4 if delayed and mode.endswith('_console') else 3
                stderr=io.StringIO()
                write,sync=os.write,os.fsync
                def after_write(fd,data):
                    n=write(fd,data)
                    if fd==f.fileno() and mode.startswith('write_'):delayed.append(True)
                    return n
                def after_sync(fd):
                    sync(fd)
                    if fd==f.fileno() and mode.startswith('sync_'):delayed.append(True)
                with tempfile.NamedTemporaryFile(dir=tmp) as f,patch.object(h,'retained_selection',selection),patch(
                        'workbench._mac_attended',Mock(console_session=console,perform_helpers=perform),create=True),patch(
                        'sys.stdout',f),patch('sys.stderr',stderr),patch('time.monotonic',clock),patch(
                        'os.write',after_write),patch('os.fsync',after_sync):
                    self.assertEqual(main(['inspect-quarantine','--guest-read-config',str(cfg),'--attended-helper-signals']),2)
                    f.seek(0);data=f.read()
                reason=stderr.getvalue().strip()
                self.assertEqual(state.read_bytes(),before)
                self.assertEqual(sent,[] if mode in ('deny','changed') else [h._HelperAttempt._frame])
                if mode in ('healthy','duplicate','all_unknown') or delayed:
                    c=json.loads(data)
                    counts=(0,3) if mode=='all_unknown' else (2,1)
                    self.assertEqual((c['positive_count'],c['unknown_count']),counts)
                    self.assertEqual((c['kind'],c['ownership'],c['quarantine']),('candidate','unknown','retained'))
                    if delayed:
                        cause={'deadline':'component_deadline','peer':'guest_selection_peer_changed','console':'component_console'}[mode.split('_')[1]]
                        self.assertEqual(reason,'quarantine_retained: '+cause+':committed_unconfirmed')
                    else:
                        self.assertEqual(reason,f'quarantine_retained: helper_signals_observed positive={counts[0]} unknown={counts[1]} candidate_sha256='+hashlib.sha256(data).hexdigest())
                else:self.assertFalse(data)


@contextmanager
def _pair():
    a,b=socket.socketpair()
    with a,b:yield a,b
