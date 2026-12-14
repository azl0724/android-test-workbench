"""Real Unix socketpairs and temporary lease; no daemon, device or signer."""
import hashlib
import socket
import threading
import time
import unittest

import test_station_selection as fixtures
from workbench.guest_baseline import _recv
from workbench.station_runtime import IssuedTicket


class BootstrapTests(unittest.TestCase):
    def pair(self):
        a,b=socket.socketpair()
        self.enterContext(a)
        self.enterContext(b)
        a.setblocking(False)
        b.settimeout(1)
        return a,b

    def setUp(self):
        f=self.f=fixtures.SelectionTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        prior=f.ticket
        t=self.ticket=f.ticket=IssuedTicket(f.raw,f.key,prior.resource,prior.run_ns,
                         prior.identity,activation=b'fixture',original=prior.generation)
        self.assertTrue(t.ready(f.end))
        self.enterContext(f.select())
        self.assertTrue(t.bind(f.ep,f.sock,7,f.end))
        self.inbox,self.reply=self.pair()
        self.runner,self.output=self.pair()
        with t._evidence(f.end):
            t.bootstrap.retain('observer',self.inbox,f.end)
            t.bootstrap.retain('runner',self.runner,f.end)
        t.bootstrap.start_drain()
        t.started=((),())
        t.handle=object()
        t.peer_generation='G'
        t.session='inner'
        t.watch='a'*64

    def confirm(self):
        return self.ticket.confirm_peer_delete(self.ticket.handle,'G','inner',self.f.end)

    def test_confirm_once_and_exit_separate(self):
        frame=b'WBD1'+bytes.fromhex('a'*64)+hashlib.sha256(b'G').digest()+b'\x05inner'
        got=[]
        def respond():
            got.append(_recv(self.reply,len(frame),self.f.end))
            self.reply.sendall(b'WBA2'+hashlib.sha256(got[0]).digest())
        worker=threading.Thread(target=respond)
        worker.start()
        self.assertTrue(self.confirm())
        worker.join(1)
        self.assertEqual(got,[frame])
        self.assertFalse(self.ticket.exited or self.ticket.terminal)
        self.assertTrue(self.ticket.bootstrap.retiring)
        with self.assertRaises(ValueError):self.confirm()

    def test_lost_receipt_never_replayed(self):
        def drain():
            self.reply.recv(512)
            self.reply.shutdown(socket.SHUT_WR)
        worker=threading.Thread(target=drain)
        worker.start()
        with self.assertRaises((ValueError,OSError)):self.confirm()
        worker.join(1)
        self.assertEqual(self.ticket.delete_receipt,'unknown')
        with self.assertRaises(ValueError):self.confirm()
        self.reply.setblocking(False)
        with self.assertRaises(BlockingIOError):self.reply.recv(1)

    def test_original_runner_eof(self):
        self.output.close()
        self.deny()

    def test_selection_changed_even_when_tport_same(self):
        self.f.peer.close()
        self.deny()

    def test_provider_loss_irreversible(self):
        self.f.raw.current.return_value=False
        self.assertFalse(self.ticket.current(self.f.ep,7,self.f.end))
        self.f.raw.current.return_value=True
        self.deny()

    def test_expiry_before_commit(self):
        self.ticket.bootstrap.end_ns=time.monotonic_ns()
        self.deny()

    def test_revoked_authority(self):
        self.ticket.generation.revoke()
        self.deny()

    def test_stale_daemon(self):
        self.f.ep.generation.revoke()
        self.deny()

    def deny(self):
        for _ in range(2):
            with self.assertRaises(ValueError):self.confirm()
        self.reply.setblocking(False)
        with self.assertRaises(BlockingIOError):self.reply.recv(1)
        self.assertIsNone(self.ticket.delete_receipt)

    def test_pre_post_observer_has_cleanup(self):
        self.ticket._arm_observer_cleanup()
        self.ticket.observer_pending=True
        self.f.raw.close_observer.return_value=False
        for _ in range(2):
            with self.assertRaises(ValueError):self.ticket.unbind(self.f.end)
        self.f.raw.close_observer.assert_called_once()
        self.f.raw.unbind.assert_not_called()
        self.assertTrue(self.ticket.observer_pending)

    def test_wait_stream_drained_before_retirement(self):
        import struct
        b=self.ticket.bootstrap
        self.output.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,2048)
        payload=b'x'*48000+b'\n'
        self.output.sendall(struct.pack('<BI',1,len(payload))+payload)
        self.assertFalse(b.drained.is_set())
        with self.assertRaises(ValueError):b.start_drain()
        b.retiring=True
        b.spent.add('ack')
        last=b'INSTRUMENTATION_CODE: -1\n'
        self.output.sendall(struct.pack('<BI',1,len(last))+last+struct.pack('<BIB',3,1,0))
        self.output.shutdown(socket.SHUT_WR)
        self.assertEqual(b.finish_runner(self.f.end),hashlib.sha256(payload+last).digest())
        self.assertFalse(self.ticket.terminal)

    def test_premature_complete_stream_never_proves_exit(self):
        import struct
        b=self.ticket.bootstrap
        data=b'INSTRUMENTATION_CODE: -1\n'
        self.output.sendall(struct.pack('<BI',1,len(data))+data+struct.pack('<BIB',3,1,0))
        self.output.shutdown(socket.SHUT_WR)
        self.assertTrue(b.drained.wait(1))
        self.assertTrue(b.stopped.is_set())
        self.deny()

    def test_exit_needs_code_shell_status_eof(self):
        import struct
        b=self.ticket.bootstrap
        b.retiring=True
        b.spent.add('ack')
        payload=b'INSTRUMENTATION_CODE: -1\n'
        self.output.sendall(struct.pack('<BI',1,len(payload))+payload+struct.pack('<BIB',3,1,0))
        self.output.shutdown(socket.SHUT_WR)
        self.assertEqual(b.finish_runner(self.f.end),hashlib.sha256(payload).digest())
        with self.assertRaises(ValueError):b.finish_runner(self.f.end)
        self.assertFalse(self.ticket.terminal)

    def test_eof_is_not_exit(self):
        b=self.ticket.bootstrap
        b.retiring=True
        b.spent.add('ack')
        self.output.close()
        with self.assertRaises(ValueError):b.finish_runner(self.f.end)

    def test_exact_original_lifetime(self):
        from workbench.mac_bootstrap import lifetime_receipt
        row=dict(challenge='a'*64,session='inner',bound=1,opened=2,created=3,
                 started=4,deletePrepared=5,deleted=6,dead=7)
        check=lambda r:lifetime_receipt(r,'a'*64,'inner',(2,4,6,7))
        self.assertEqual(check(row)[2:],tuple(range(1,8)))
        for diff in (dict(deleted=7),dict(bound=True),dict(challenge='b'*64),
                     dict(session='other'),dict(dead=8)):
            with self.assertRaises(ValueError):check(dict(row,**diff))

    def test_connect_exact_frame_only(self):
        from workbench.owned_adb import _connect_once
        # Socketpair only. Never resolve or connect to the example address.
        serial='192.0.2.1:5555'
        from workbench.owned_adb import review_outbound_policy, _POLICY
        self.assertNotIn('allow network-outbound',_POLICY)
        self.assertEqual(review_outbound_policy(serial,hashlib.sha256(serial.encode()).hexdigest()),
                         _POLICY+'(allow network-outbound (remote ip "'+serial+'"))')
        with self.assertRaises(ValueError):review_outbound_policy(serial,'0'*64)
        expected=('connected to '+serial).encode()
        for payload in (expected, expected+b'!', expected[:-1], b'failed'):
            a,b=self.pair()
            b.sendall(b'OKAY'+b'%04x'%len(expected)+payload)
            b.shutdown(socket.SHUT_WR)
            writes=[]
            def guard(sock,data,end):
                writes.append(data)
                sock.sendall(data)
            if payload==expected:
                _connect_once(a,serial,guard,self.f.end)
            else:
                with self.assertRaises(ValueError):_connect_once(a,serial,guard,self.f.end)
            self.assertEqual(len(writes),1)
            self.assertEqual(b.recv(256)[4:],b'host:connect:'+serial.encode())
        for bad in ('example.invalid:5555','localhost:5555','0.0.0.0:0'):
            with self.assertRaises(ValueError):
                _connect_once(a,bad,self.fail,self.f.end)
