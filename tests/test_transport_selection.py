import socket
import struct
import time
import unittest
from unittest.mock import patch
from contextlib import contextmanager
import os
import select
from contextlib import ExitStack

from workbench.transport_selection import _exchange, observe
from workbench.guest_baseline import GuestBaselineError


class HostSelection(unittest.TestCase):
    @unittest.skipUnless(hasattr(select,'kqueue'),'requires kqueue')
    def test_real_kqueue_closes_on_preconnect_error(self):
        from workbench import transport_selection as t
        @contextmanager
        def image():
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
