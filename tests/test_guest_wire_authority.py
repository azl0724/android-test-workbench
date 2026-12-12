import socket
import struct
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock,patch

from workbench.device_lease import DeviceLease
from workbench.guest_baseline import (GuestBaselineError, _service, bounded_claim,
                                      wire_guard, LockedGuestBaseline, ServiceGeneration)
from workbench.helper_admission import PACKAGES


class WireTests(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lease=self.enterContext(DeviceLease('fixture',root))

    def test_stale_generation_or_deadline_opens_no_peer_connection(self):
        from workbench.mac_guest_preflight import _open_peer
        import select
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0))
            listener.listen()
            with patch('workbench.mac_guest_preflight._LOCAL_PEER',listener.getsockname()):
                key=self.lease.verification_key
                for key_arg,deadline,reason in [('old',time.monotonic()+2,'lease_changed'),
                                                (key,time.monotonic()-1,'read_deadline')]:
                    with self.assertRaisesRegex(GuestBaselineError,reason):
                        _open_peer(self.lease,key_arg,deadline,lambda:None)
                    self.assertFalse(select.select([listener],[],[],0)[0])
                with _open_peer(self.lease,key,time.monotonic()+2,lambda:None):
                    accepted,_=listener.accept()
                    accepted.close()
                with self.assertRaisesRegex(GuestBaselineError,'lease_changed'):
                    _open_peer(self.lease,key,time.monotonic()+2,self.lease.release)
                self.assertFalse(select.select([listener],[],[],0)[0])

    def test_revoked_and_expired_final_send_zero_peer_bytes(self):
        for command in ('host:tport:serial:fixture','shell,v2,raw:pidof '+PACKAGES[0]):
            for reason in ('expired','revoked'):
                with self.subTest(command=command,reason=reason),self.pair() as pair, tempfile.TemporaryDirectory() as tmp, DeviceLease('fixture',Path(tmp)) as lease:
                    client,peer=pair
                    proxy=Mock(wraps=client); key=lease.verification_key
                    deadline=time.monotonic()+0.02
                    def prepare(value):
                        client.setblocking(value)
                        if reason=='expired':time.sleep(max(0,deadline-time.monotonic())+.003)
                        else:lease.release()
                    proxy.setblocking.side_effect=prepare
                    with self.assertRaisesRegex(GuestBaselineError,'deadline|lease_changed'):
                        _service(proxy,command,deadline,wire_guard(lease,key))
                    client.shutdown(socket.SHUT_WR)
                    self.assertEqual(peer.recv(100),b'')

    def test_open_socket_service_generation_controls_real_frame(self):
        for revoked in (False,True):
            generation=ServiceGeneration()
            guard=wire_guard(self.lease,self.lease.verification_key,generation=generation)
            with self.pair() as (client,peer):
                if revoked:
                    generation.revoke()
                    with self.assertRaisesRegex(GuestBaselineError,'guest_service_changed'):
                        guard(client,b'frame',time.monotonic()+1)
                else:guard(client,b'frame',time.monotonic()+1)
                client.shutdown(socket.SHUT_WR)
                self.assertEqual(peer.recv(100),b'' if revoked else b'frame')

    def test_deferred_drain_does_not_reopen_admission(self):
        generation=ServiceGeneration()
        guard=wire_guard(self.lease,self.lease.verification_key,generation=generation)
        with generation.sending(time.monotonic()+1):
            self.assertFalse(generation.revoke_until(time.monotonic()+.01))
        with self.pair() as (client,peer):
            with self.assertRaisesRegex(GuestBaselineError,'guest_service_changed'):
                guard(client,b'frame',time.monotonic()+1)
            client.shutdown(socket.SHUT_WR)
            self.assertEqual(peer.recv(100),b'')
        self.assertTrue(generation.revoke_until(time.monotonic()+1))

    def test_passive_mac_peer_observer_alone_never_sends(self):
        from workbench.mac_guest_preflight import read_preflight
        with patch('workbench.mac_guest_preflight.sys.platform','darwin'),patch(
                'workbench.mac_guest_preflight._open_peer') as opened:
            with self.assertRaisesRegex(GuestBaselineError,'service_owner_generation_unavailable'):
                read_preflight({}, {})
            opened.assert_not_called()

    @staticmethod
    @contextmanager
    def pair():
        a,b=socket.socketpair()
        with a,b:yield a,b

    def test_blocking_claim_is_in_budget_and_late_result_cannot_dispatch(self):
        release=threading.Event(); entered=threading.Event(); done=threading.Event()
        def claim(ticket,deadline):
            entered.set()
            assert not hasattr(ticket,'release')
            release.wait(2);done.set()
            return ('fixture',ticket.verification_key,17,opener)
        opener=Mock()
        try:
            start=time.monotonic()
            with self.assertRaisesRegex(GuestBaselineError,'deadline'):
                bounded_claim(Mock(claim=claim),self.lease,start+.08)
            self.assertLess(time.monotonic()-start,1)
            self.assertTrue(entered.is_set());self.assertFalse(done.is_set())
        finally:release.set()
        self.assertTrue(done.wait(1));opener.assert_not_called()

    def test_each_query_uses_same_connection_transport_echo(self):
        traces=[];workers=[];errs=[]
        def connect(timeout):
            client,peer=socket.socketpair()
            idx=len(traces);traces.append([])
            def serve():
                try:
                    with peer,peer.makefile('rb') as r:
                        peer.settimeout(2)
                        def read():
                            length=r.read(4)
                            return r.read(int(length,16)).decode() if length else None
                        traces[idx].append(read())
                        peer.sendall(b'OKAY'+struct.pack('=Q',[17,17,18,18][idx]))
                        cmd=read()
                        if cmd is None:return
                        traces[idx].append(cmd)
                        raw=(f'instrumentation:{PACKAGES[1]}/androidx.test.runner.AndroidJUnitRunner (target={PACKAGES[0]})'.encode()
                             if idx==0 else b'')
                        peer.sendall(b'OKAY'+struct.pack('<BI',1,len(raw))+raw+struct.pack('<BIB',3,1,int(idx!=0)))
                except Exception as exc:errs.append(exc)
            t=threading.Thread(target=serve,daemon=True);workers.append(t);t.start()
            return client
        with self.assertRaisesRegex(GuestBaselineError,'transport_binding'):
            LockedGuestBaseline(self.lease,'fixture',17,connect,generation=ServiceGeneration()).read(time.monotonic()+2)
        for t in workers:t.join(2)
        self.assertEqual(errs,[])
        self.assertEqual([len(v) for v in traces],[2,2,1])
        self.assertTrue(all(v[0]=='host:tport:serial:fixture' for v in traces))
