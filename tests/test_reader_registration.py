"""Synthetic issuer boundary, real local files, CLI and locks. No device."""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from workbench import cli, device_lease, reader_registration as reg
from workbench.reader_config import SCOPE, PACKAGE, checked, verify_original_resource


class ReaderRegistrationTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.serial = 'fixture-reader'
        self.config = dict(SCOPE, serial=self.serial, sdk='/fixture')
        self.profile = checked(self.config, PACKAGE)[0]
        self.dep = reg.dep
        self.policy = ('1'*64, '2'*64)
        self.grant = reg.software.READER + '3'*64
        self.resource = self.dep._sha(self.serial.encode())
        roots = (b'\x04'+b'A'*64, b'\x04'+b'B'*64)
        self.host = Mock()
        self.host.enrollment.return_value = (self.resource, self.grant, b'station')
        self.generation = Mock(proof=(b'release',))
        self.enrolled = (*self.host.enrollment(), '4'*64, '5'*64,
                         self.policy, self.generation, self.host)
        for mod, name, value in [
                (reg, 'operator_root', lambda:self.home),
                (device_lease, 'operator_root', lambda:self.home),
                (self.dep, '_RELEASE_POLICY', frozenset([self.policy])),
                (reg.software, '_ROOTS', {self.policy:roots}),
                (self.dep, '_key_identity', lambda key,end:key),
                (self.dep, '_enrollment', lambda end:self.enrolled)]:
            self.enterContext(patch.object(mod, name, value))
        self.calls = []
        def verify(key, message, proof, left):
            left()
            self.assertEqual(key, reg.software.pem(roots[len(self.calls)%2]))
            self.assertEqual(message[:4], (b'WRC2', b'WRA2')[len(self.calls)%2])
            if proof != bytes.fromhex(self.dep._sha(message)):
                raise ValueError('synthetic mismatch')
            self.calls.append(json.loads(message[4:]))
        self.enterContext(patch.object(self.dep, '_verify', verify))
        self.previous = None
        self.replay = False
        def respond(delay):
            for path in self.home.glob('reader-*.request'):
                output = path.with_suffix('.approval')
                if output.exists():continue
                proof = b''.join(b' '+bytes.fromhex(self.dep._sha(tag+path.read_bytes()))
                                 for tag in (b'WRC2', b'WRA2'))
                output.write_bytes(self.previous if self.replay else proof)
                output.chmod(0o600)
                self.previous = proof
        self.enterContext(patch.object(time, 'sleep', respond))

    def test_recovery_cli_under_original_lock(self):
        path = self.home/'read'
        path.write_text(json.dumps(self.config))
        path.chmod(0o600)
        with device_lease.DeviceLease(self.serial, self.home):pass
        args = ['inspect-quarantine','--guest-read-config',str(path),'--attended-launcher-component']
        def reached(*args, read_end):
            self.assertTrue(0 < read_end-time.monotonic() <= 30)
            args[-2]()  # stable, including both independent approvals
            self.assertEqual(len(self.calls),4)
            raise device_lease.LeaseBlocked('fixture_before_transport')
        with patch.object(sys,'builtin_module_names',(*sys.builtin_module_names,'_workbench_station_v1')), \
             patch('workbench.component_journal.observe',side_effect=reached) as read, \
             redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(args),2)
            self.assertIn('fixture_before_transport',err.getvalue())
            self.assertEqual(self.calls[0][4:6],['user0-launcher-component','qt'])
            self.assertEqual(self.calls[2][0],'workbench.original-reader.recovery/2')
            self.replay = True
            self.assertEqual(cli.main(args),2)
            read.assert_called_once()

    def test_live_lease_once_and_revocation(self):
        decision = verify_original_resource(PACKAGE,self.profile)
        with device_lease.DeviceLease(self.serial,self.home) as lease:
            decision.claim(lease,component=False,qt=False)
            self.assertEqual(self.calls[-1][-1],lease.verification_key)
            with self.assertRaises(ValueError):
                decision.claim(lease,component=False,qt=False)
            decision.responses[0][0].unlink()
            with self.assertRaises(OSError):decision.check()

    def test_final_reader_decision_before_each_frame(self):
        import socket
        from workbench import component_commit as cc, transport_selection as ts
        for component in (False, True):
            for change in ('withdraw','replace','expire'):
                with self.subTest(component=component,change=change):
                    decision=verify_original_resource(PACKAGE,self.profile,component=True,qt=True)
                    path=decision.responses[0][0]
                    client,peer=socket.socketpair()
                    with client,peer:
                        def stage(name):
                            if name!=('guest_send' if component else 'sending'):return
                            if change=='withdraw':path.unlink()
                            elif change=='expire':decision.end=time.monotonic()-1
                            else:
                                tmp=self.home/'replacement'
                                tmp.write_bytes(path.read_bytes())
                                tmp.chmod(0o600)
                                tmp.replace(path)
                        end=time.monotonic()+2
                        with self.assertRaises((ValueError,OSError)):
                            if component:
                                op=cc._Attempt(self.serial,client,1,decision.check,decision.check,
                                               lambda:1,end,stage,commit=decision.check)
                                op._consume()
                            else:
                                ts._exchange(client,self.serial,decision.check,end,stage,commit=decision.check)
                        client.close()
                        self.assertEqual(peer.recv(4096),b'')

    def test_expiry_before_transport(self):
        from workbench import component_commit
        with patch.object(component_commit,'retained_selection') as connect:
            result = component_commit.observe_and_publish(
                self.serial,self.resource,lambda:None,lambda *args:None,read_end=time.monotonic())
        self.assertEqual(result['send_phase'],'not_sent')
        self.assertEqual(result['reason'],'component_deadline')
        connect.assert_not_called()

    def test_retained_selection_rechecks_after_blocking_listener(self):
        from contextlib import ExitStack, contextmanager
        import socket
        from workbench import transport_selection as ts
        @contextmanager
        def image(deadline):
            with open(__file__,'rb') as f:yield f,lambda:None
        with ExitStack() as stack:
            decision=verify_original_resource(PACKAGE,self.profile,component=True,qt=True)
            path=decision.responses[0][0]
            old=path.read_bytes()
            calls=[]
            def listener(end):
                if calls:
                    tmp=self.home/'next'
                    tmp.write_bytes(old)
                    tmp.chmod(0o600)
                    tmp.replace(path)
                calls.append(True)
                return 'loopback_visible',(123,0,1)
            for key in ('KQ_FILTER_PROC','KQ_EV_ADD','KQ_NOTE_EXEC','KQ_NOTE_EXIT','kevent'):
                stack.enter_context(patch.object(ts.select,key,Mock() if key=='kevent' else 1,create=True))
            watch=Mock()
            watch.control.return_value=[]
            stack.enter_context(patch.object(ts.select,'kqueue',return_value=watch,create=True))
            stack.enter_context(patch.object(ts,'official_qt_adb',image))
            stack.enter_context(patch.object(ts,'_listener',listener))
            stack.enter_context(patch.object(ts,'_peer',return_value=123))
            client,peer=socket.socketpair()
            stack.callback(peer.close)
            stack.callback(client.close)
            stack.enter_context(patch.object(ts.socket,'create_connection',return_value=client))
            peer.shutdown(socket.SHUT_WR)
            with self.assertRaises(ValueError):
                ts._observe(self.serial,decision.check,lambda _:None)
            self.assertEqual(len(calls),2)
            self.assertEqual(peer.recv(1024),b'')

    def test_stale_wrong_target_scope_and_session_separation(self):
        with self.assertRaises(ValueError):
            verify_original_resource(PACKAGE,dict(self.profile,serial='other'))
        self.assertFalse(self.calls)
        with self.assertRaises(ValueError):
            reg.software.enrolled(self.policy,self.grant,b'station',b'release',time.monotonic()+1)
        decision = verify_original_resource(PACKAGE,self.profile)
        lease = device_lease.DeviceLease(self.serial,self.home)
        with self.assertRaises(ValueError):decision.claim(lease,component=True,qt=True)
        self.host.enrollment.return_value = (self.resource,self.grant+'x',b'station')
        with self.assertRaises(ValueError):decision.check()
        self.host.enrollment.return_value = self.enrolled[:3]
        with patch.object(time,'monotonic',return_value=decision.end):
            with self.assertRaises(ValueError):decision.check()
        self.assertEqual(len(self.calls),2)
