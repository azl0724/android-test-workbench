import socket
import struct
import time
import unittest
from unittest.mock import patch,Mock
from contextlib import contextmanager
import os
import select
from contextlib import ExitStack

from workbench.transport_selection import _exchange, observe
from workbench.guest_baseline import GuestBaselineError


class HostSelection(unittest.TestCase):
    def test_late_image_never_starts_listener(self):
        from workbench import transport_selection as t
        now=[9.0]
        @contextmanager
        def image(deadline):
            self.assertEqual(deadline,10.0)
            now[0]=deadline
            yield None,None
        with patch.object(t,'official_qt_adb',image),patch.object(t,'_listener') as listen, \
                patch.object(t.time,'monotonic',side_effect=lambda:now[0]), \
                self.assertRaisesRegex(GuestBaselineError,'deadline'), \
                t.retained_selection('fixture',lambda:None,lambda _:None,10.0):
            self.fail('late selection')
        listen.assert_not_called()

    def test_retained_listener_expiry_not_conflated_with_generation_change(self):
        from workbench import transport_selection as t
        listener=('loopback_visible',(123,os.getuid(),'7'))
        @contextmanager
        def image(deadline):
            with open(__file__,'rb') as fd:yield fd,lambda:None
        for initial,post,error in [
                (('timeout',None),None,'guest_read_deadline'),
                (listener,('timeout',None),'guest_read_deadline'),
                (listener,('loopback_visible',(456,os.getuid(),'9')),'guest_selection_peer_changed')]:
            with ExitStack() as s:
                s.enter_context(patch.object(t,'official_qt_adb',image))
                s.enter_context(patch.object(t,'_listener',side_effect=[initial,post]))
                for key in ('KQ_FILTER_PROC','KQ_EV_ADD','KQ_NOTE_EXEC','KQ_NOTE_EXIT'):
                    s.enter_context(patch.object(t.select,key,1,create=True))
                s.enter_context(patch.object(t.select,'kevent',Mock(),create=True))
                s.enter_context(patch.object(t.select,'kqueue',Mock(),create=True))
                peer,server=socket.socketpair();s.callback(server.close);s.callback(peer.close)
                connect=s.enter_context(patch.object(t.socket,'create_connection',return_value=peer))
                s.enter_context(patch.object(t,'_exchange',return_value={'reply':'OKAY','transport_id':1}))
                with self.assertRaisesRegex(GuestBaselineError,error):
                    with t.retained_selection('fixture',lambda:None,lambda _:None,time.monotonic()+5) as channel:
                        channel[3]()
                self.assertEqual(connect.call_count,int(post is not None))

    @unittest.skipUnless(hasattr(select,'kqueue'),'requires kqueue')
    def test_real_kqueue_closes_on_preconnect_error(self):
        from workbench import transport_selection as t
        @contextmanager
        def image(deadline):
            with open(__file__,'rb') as fd:
                yield fd,lambda:None
        events=select.kqueue()
        with patch.object(t,'official_qt_adb',image), \
                patch.object(t,'_listener',return_value=('loopback_visible',(os.getpid(),os.getuid(),1))), \
                patch.object(t.select,'kqueue',return_value=events), \
                patch.object(t.socket,'create_connection',side_effect=ConnectionRefusedError):
            with self.assertRaises(ConnectionRefusedError):
                t._observe('fixture',lambda:None,lambda stage:None)
        self.assertTrue(events.closed)

    def exchange(self, reply, guard=lambda:None):
        with ExitStack() as stack:
            client, server = [stack.enter_context(s) for s in socket.socketpair()]
            server.sendall(reply)
            server.shutdown(socket.SHUT_WR)
            try:
                return _exchange(client,'fixture',guard,time.monotonic()+1,lambda s:None)
            finally:
                client.close()
                request=b'host:tport:serial:fixture'
                self.assertEqual(server.recv(2048),f'{len(request):04x}'.encode()+request)
                self.assertEqual(server.recv(1),b'')

    def test_okay_and_failure_are_host_only(self):
        self.assertEqual(self.exchange(b'OKAY'+struct.pack('=Q',42)),{'reply':'OKAY','transport_id':42})
        self.assertEqual(self.exchange(b'FAIL0004gone'),{'reply':'FAIL','private_reason':'gone'})

    def test_incomplete_reply_is_not_selection(self):
        for reply in (b'OKAY',b'OKAY'+bytes(8),b'FAILffff',b'NOPE'):
            with self.subTest(reply=reply), self.assertRaises(GuestBaselineError):
                self.exchange(reply)

    def test_changed_after_reply(self):
        guards=iter([True,False])
        def guard():
            if not next(guards):raise GuestBaselineError('changed')
        with self.assertRaisesRegex(GuestBaselineError,'changed'):
            self.exchange(b'OKAY'+struct.pack('=Q',1),guard)

    def test_wrong_resource_before_io(self):
        with self.assertRaisesRegex(GuestBaselineError,'resource_mismatch'):
            observe('fixture','different',lambda:None)
