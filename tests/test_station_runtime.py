"""No enrolled resource. Exercise ownership and call accounting with test tickets."""
import json
import os
import socket
import time
import unittest
from unittest.mock import Mock, patch

from workbench.guest_baseline import ServiceGeneration
from workbench.owned_adb import _Endpoint
from workbench.station_deployment import _INTENT
from workbench.station_runtime import ManagedStation, OwnedTicket


class ManagedTests(unittest.TestCase):
    def test_observers_required_at_ready_and_dispatch(self):
        for missing in ('observe_android','observe_peer_exit',None):
            with self.subTest(missing=missing):
                raw=Mock(generation=ServiceGeneration())
                raw.ready.return_value=raw.bind.return_value=raw.current.return_value=True
                ticket=OwnedTicket(raw,'key')
                end=time.monotonic()+3
                if missing:
                    method=getattr(raw,missing)
                    setattr(raw,missing,None)
                    with self.assertRaises(ValueError):ticket.ready(end)
                    raw.ready.assert_not_called()
                    setattr(raw,missing,method)
                self.assertTrue(ticket.ready(end))
                ep=_Endpoint(None,None,None,ServiceGeneration(),('sealed-unix',1),True)
                a,b=socket.socketpair()
                with a,b:
                    self.assertTrue(ticket.bind(ep,a,7,end))
                    if missing:
                        setattr(raw,missing,None)
                        with self.assertRaises(ValueError):ticket.launch_peer(ep,7,'key',end)
                        raw.launch_peer.assert_not_called()
                    else:
                        self.assertIs(ticket.launch_peer(ep,7,'key',end),raw.launch_peer.return_value)
                        raw.launch_peer.assert_called_once()

    def test_late_current_never_starts(self):
        raw=Mock(generation=ServiceGeneration())
        raw.ready.return_value=raw.bind.return_value=raw.current.return_value=True
        ticket=OwnedTicket(raw,'key')
        ep=_Endpoint(None,None,None,ServiceGeneration(),('sealed-unix',1),True)
        a,b=socket.socketpair()
        with a,b,patch('workbench.station_runtime.time.monotonic',return_value=100) as clock:
            def slow(*args):
                clock.return_value=101
                return True
            self.assertTrue(ticket.ready(101))
            self.assertTrue(ticket.bind(ep,a,7,101))
            raw.current.side_effect=slow
            with self.assertRaises(ValueError):ticket.launch_peer(ep,7,'key',101)
            raw.launch_peer.assert_not_called()

    def test_one_challenge_no_other_reservation_or_replay(self):
        p=Mock()
        p.authorize.return_value=b'fixture'
        p.activate.return_value.generation=ServiceGeneration()
        runtime=ManagedStation(p)
        end=time.monotonic()+3
        body=json.dumps([*_INTENT,'pin','resource','grant','run','intent',os.getpid(),
                         'lease','nonce',int(end*1e9),int(end*1e9),[]]).encode()
        proof=runtime.authorize(body,end)
        for args in ((body,b'other',end),(body,proof,end+10),(b'other',proof,end)):
            with self.assertRaises(ValueError):runtime.activate(*args)
        p.activate.assert_not_called()
        self.assertIsInstance(runtime.activate(body,proof,end),OwnedTicket)
        with self.assertRaises(ValueError):runtime.activate(body,proof,end)
        with self.assertRaises(ValueError):runtime.revoke_reservation('resource','other','nonce',end)
        p.revoke_reservation.assert_not_called()
        self.assertEqual(p.authorize.call_count,1)
        self.assertEqual(p.activate.call_count,1)

    def test_no_unbound_inventory_or_unowned_process(self):
        p=Mock(generation=ServiceGeneration())
        p.bind.return_value=p.current.return_value=True
        t=OwnedTicket(p,'lease')
        end=time.monotonic()+3
        ep=_Endpoint(None,None,None,ServiceGeneration(),('sealed-unix',1),True)
        with self.assertRaises(ValueError):t.installed(end)
        a,b=socket.socketpair()
        with a,b:
            self.assertTrue(t.bind(ep,a,1,end))
            with patch('workbench.station_runtime.os.getpid',return_value=-1):
                with self.assertRaises(ValueError):t.revoke()
            p.revoke.assert_not_called()
            self.assertFalse(t.current(ep,True,end))
            self.assertIs(t.installed(end),p.installed_on.return_value)
            p.installed_on.assert_called_once_with(ep,a,1,'lease',end)
            p.installed.assert_not_called()
            self.assertFalse(t.owns_peer(object(),'g',ep,1,a,end))
            p.owns_peer.assert_not_called()
            p.launch_peer.side_effect=TimeoutError()
            with self.assertRaises(TimeoutError):t.launch_peer(ep,1,'lease',end)
            with self.assertRaises(ValueError):t.launch_peer(ep,1,'lease',end)
            p.launch_peer.assert_called_once()
            a.close()
            with self.assertRaises(ValueError):t.installed(end)
            self.assertEqual(p.installed_on.call_count,1)
