"""Temporary real lease and private Unix pair. No credential or device."""
from contextlib import contextmanager
from pathlib import Path
import socket
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from workbench.device_lease import DeviceLease
from workbench.guest_baseline import ServiceGeneration, wire_guard
from workbench.owned_adb import _Endpoint
from workbench.station_runtime import IssuedTicket


class SelectionTests(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch('workbench.device_lease.operator_root',return_value=root))
        lease=self.lease=self.enterContext(DeviceLease('synthetic',root))
        identity=['workbench.held-lease/1',*lease.bind_station()]
        self.key=lease.verification_key
        self.end=time.monotonic()+4
        self.raw=Mock(generation=ServiceGeneration())
        self.raw.ready.return_value=self.raw.bind.return_value=self.raw.current.return_value=True
        self.ticket=IssuedTicket(self.raw,self.key,lease.key,int(self.end*1e9),identity)
        self.assertTrue(self.ticket.ready(self.end))
        left,right=socket.socketpair()
        self.sock=self.enterContext(left)
        self.peer=self.enterContext(right)
        right.setblocking(False)
        self.before=lambda:None
        self.after=lambda:None
        generation=ServiceGeneration()

        @contextmanager
        def select(serial,live,end,*,permit):
            self.before()
            write=wire_guard(lease,self.key,live,generation=generation,
                             permission=lambda limit:permit(left,limit))
            write(left,b'selected',end)
            self.after()
            yield left,dict(reply='OKAY',transport_id=7),lambda until:None,1

        self.ep=_Endpoint(None,select,None,generation,('sealed-unix','synthetic'),True)

    def select(self,serial='synthetic'):
        return self.ticket.selection(self.ep,self.lease,serial,lambda:None,self.end)

    def test_no_send_on_stale_or_wrong_binding(self):
        with self.assertRaises(ValueError),self.select('other'):self.fail()
        with self.assertRaises(ValueError):self.ticket.check(self.end+1)
        self.before=self.raw.generation.revoke
        with self.assertRaises(ValueError),self.select():self.fail()
        with self.assertRaises(BlockingIOError):self.peer.recv(16)
        self.raw.bind.assert_not_called()

    def test_lost_after_send_no_handoff_or_retry(self):
        self.after=self.raw.generation.revoke
        for _ in range(2):
            with self.assertRaises(ValueError),self.select():self.fail()
        self.assertEqual(self.peer.recv(32),b'selected')
        self.raw.bind.assert_not_called()

    def test_prior_lease_record_cannot_select(self):
        self.ticket.identity[-1]-=1
        with self.assertRaises(ValueError),self.select():self.fail()
        with self.assertRaises(BlockingIOError):self.peer.recv(16)
        self.raw.bind.assert_not_called()

    def test_binding_and_inventory_continuity(self):
        t=self.ticket
        with self.select():
            self.assertEqual(self.peer.recv(32),b'selected')
            with self.assertRaises(ValueError):t.bind(self.ep,self.peer,7,self.end)
            with self.assertRaises(ValueError):t.bind(self.ep,self.sock,8,self.end)
            self.raw.bind.assert_not_called()
            self.assertTrue(t.bind(self.ep,self.sock,7,self.end))
            self.raw.installed_on.return_value={}
            with self.assertRaises(ValueError):t.installed(self.end)
            self.raw.installed_on.assert_called_once_with(self.ep,self.sock,7,self.key,self.end)
        self.assertFalse(t.current(self.ep,7,self.end))
        with self.assertRaises(ValueError),self.select():self.fail()

    def lifecycle(self,other):
        t=self.ticket
        with self.select():
            self.assertTrue(t.bind(self.ep,self.sock,7,self.end))
            args=(self.ep,7,self.key,self.end)
            h=t.launch_peer(*args)
            self.raw.peer_instance.return_value=(h,'generation','digest')
            t.peer_instance(*args)
            row=dict(instance=h,endpoint=self.ep,lease=self.key,transport=7,
                     generation='generation',session='inner')
            self.raw.observe_android.return_value=row
            self.assertIs(t.observe_android('started',self.end),row)
            with self.assertRaises(ValueError):t.observe_android('terminal',self.end)
            self.raw.observe_peer_exit.return_value=(h,'generation','inner')
            t.observe_peer_exit(self.end)
            if other:
                self.raw.observe_android.return_value=dict(row,session='other')
                with self.assertRaises(ValueError):t.observe_android('terminal',self.end)
            else:
                self.assertIs(t.observe_android('terminal',self.end),row)
                self.raw.unbind.return_value=self.raw.release.return_value=True
                self.assertTrue(t.unbind(self.end))
        if not other:
            self.assertTrue(t.release(self.end))
            self.assertEqual(t.phase,'closed')
        self.raw.launch_peer.assert_called_once()
        self.raw.observe_peer_exit.assert_called_once()

    def test_terminal_requires_same_live_instance(self):
        self.lifecycle(True)

    def test_same_instance_close(self):
        self.lifecycle(False)
