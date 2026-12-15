"""Temporary real lease and private Unix pair. No credential or device."""
from contextlib import contextmanager
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import ANY, Mock, patch
from local_station_fixture import Station
from helper_terminal_fixture import owned_end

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

    def test_unbind_withdrawn_after_ready(self):
        self.raw.unbind=None
        with self.assertRaises(ValueError),self.select():self.fail('selection opened')
        with self.assertRaises(BlockingIOError):self.peer.recv(16)
        self.raw.bind.assert_not_called()

    def test_unbind_withdrawn_at_first_write(self):
        self.before=lambda:setattr(self.raw,'unbind',None)
        with self.assertRaises(ValueError),self.select():self.fail('selection written')
        with self.assertRaises(BlockingIOError):self.peer.recv(16)

    def test_unbind_withdrawn_by_final_current(self):
        self.lifecycle('withdraw')

    def test_late_start(self):
        self.lifecycle('late-start')

    def test_late_exit(self):
        self.lifecycle('late-exit')

    def test_late_terminal(self):
        self.lifecycle('late-terminal')

    def revoke_now(self,generation):
        # External work must not hold either generation against revocation.
        worker=threading.Thread(target=generation.revoke)
        worker.start()
        worker.join(1)
        self.assertFalse(worker.is_alive())

    def revoke_during(self,provider,generation,operation):
        def reply(*args):
            self.revoke_now(generation)
            return provider.return_value
        provider.side_effect=reply
        with self.assertRaises(ValueError):operation()

    def test_revoked_first_inventory(self):
        self.lifecycle('first-batch')

    def test_revoked_second_inventory(self):
        self.lifecycle('second-batch')

    def test_revoked_start(self):
        self.lifecycle('revoke-start')

    def test_revoked_exit(self):
        self.lifecycle('revoke-exit')

    def test_revoked_terminal(self):
        self.lifecycle('revoke-terminal')

    def expires_during_final_check(self,operation):
        with patch('workbench.station_runtime.time.monotonic',return_value=self.end-1) as clock:
            calls=self.raw.current.call_count
            def current(*args):
                if self.raw.current.call_count==calls+2:
                    clock.return_value=self.end
                return True
            self.raw.current.side_effect=current
            with self.assertRaises(ValueError):operation()
            self.assertEqual(clock.return_value,self.end)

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
            self.raw.installed_on.assert_called_once_with(self.ep,self.sock,7,self.key,ANY,self.end)
        self.assertFalse(t.current(self.ep,7,self.end))
        with self.assertRaises(ValueError),self.select():self.fail()

    def test_replay_cannot_arm_peer(self):
        with self.select():
            t=self.ticket
            t.bind(self.ep,self.sock,7,self.end)
            station=Station('healthy')
            self.raw.installed_on.side_effect=lambda *args: station.measured_batch(*args[-2:])
            t.installed(self.end)
            replay=station.watch
            self.raw.installed_on.side_effect=lambda *args:station.measured_batch(replay,self.end)
            with self.assertRaises(ValueError):t.installed(self.end)
            with self.assertRaises(ValueError):t.installed(self.end)
            with self.assertRaises(ValueError):t.launch_peer(self.ep,7,self.key,self.end)
            self.raw.launch_peer.assert_not_called()

    def lifecycle(self,other):
        t=self.ticket
        with self.select():
            self.assertTrue(t.bind(self.ep,self.sock,7,self.end))
            args=(self.ep,7,self.key,self.end)
            station=Station('healthy')
            if other in ('first-batch','second-batch'):
                if other=='second-batch':
                    self.raw.installed_on.side_effect=lambda *a: station.measured_batch(*a[-2:])
                    t.installed(self.end)
                previous=t.inventory,t.reads
                def read(*a):
                    result=station.measured_batch(*a[-2:])
                    self.revoke_now(self.raw.generation)
                    return result
                self.raw.installed_on.side_effect=read
                with self.assertRaises(ValueError):t.installed(self.end)
                self.assertEqual((t.inventory,t.reads),previous)
                self.assertIsNone(t.watch)
                return
            self.raw.installed_on.side_effect=lambda *args: station.measured_batch(*args[-2:])
            t.installed(self.end)
            first=station.watch
            t.installed(self.end)
            self.assertNotEqual(first,station.watch)
            if other=='withdraw':
                def withdraw(*args):
                    self.raw.unbind=None
                    return True
                self.raw.current.side_effect=withdraw
                with self.assertRaises(ValueError):t.launch_peer(*args)
                self.raw.launch_peer.assert_not_called()
                self.assertFalse(t.launched)
                return
            h=t.launch_peer(*args)
            self.raw.peer_instance.return_value=(h,'G','digest')
            t.peer_instance(*args)
            events=owned_end(None,None,None)['events']
            for e in events[:4]:e[2]=self.key
            events[6:8]=[['peer_delete','G']]
            row=dict(instance=h,endpoint=self.ep,lease=self.key,transport=7,
                     generation='G',session='inner',events=events[:6],
                     lifetime=dict(challenge=station.watch,opened=1,started=2))
            self.raw.observe_android.return_value=row
            if other=='revoke-start':
                self.revoke_during(self.raw.observe_android,self.ep.generation,
                                   lambda:t.observe_android('started',self.end))
                self.assertIsNone(t.started)
                self.assertIsNone(t.session)
                return
            if other=='late-start':
                self.expires_during_final_check(lambda:t.observe_android('started',self.end))
                self.assertIsNone(t.session)
                self.assertIsNone(t.started)
                return
            self.assertNotIn('lifetime',t.observe_android('started',self.end))
            with self.assertRaises(ValueError):t.observe_android('terminal',self.end)
            self.raw.observe_peer_exit.return_value=(h,'G','inner')
            if other=='revoke-exit':
                self.revoke_during(self.raw.observe_peer_exit,t.generation,
                                   lambda:t.observe_peer_exit(self.end))
                self.assertFalse(t.exited)
                self.assertEqual(t.session,'inner')
                return
            if other=='late-exit':
                self.expires_during_final_check(lambda:t.observe_peer_exit(self.end))
                self.assertFalse(t.exited)
                self.assertEqual(t.session,'inner')
                return
            t.observe_peer_exit(self.end)
            row['events']=events
            row['lifetime'].update(deleted=3,dead=4)
            if other=='revoke-terminal':
                prior=t.started
                self.revoke_during(self.raw.observe_android,t.generation,
                                   lambda:t.observe_android('terminal',self.end))
                self.assertTrue(t.exited)
                self.assertIs(t.started,prior)
                self.assertFalse(t.terminal)
                return
            if other=='late-terminal':
                self.expires_during_final_check(lambda:t.observe_android('terminal',self.end))
                self.assertTrue(t.exited)
                self.assertFalse(t.terminal)
                return
            if other:
                if other=='other':row['session']='other'
                if other=='early':row['lifetime']['dead']=2
                if other=='missing':events.pop()
                if other=='stale':row['lifetime']['challenge']=first
                with self.assertRaises(ValueError):t.observe_android('terminal',self.end)
                with self.assertRaises(ValueError):t.observe_android('terminal',self.end)
                self.assertEqual(self.raw.observe_android.call_count,2)
                self.assertFalse(t.terminal)
            else:
                self.assertEqual(t.observe_android('terminal',self.end)['events'],events)
                self.assertTrue(t.terminal)
                self.raw.unbind.return_value=self.raw.release.return_value=True
                self.assertTrue(t.unbind(self.end))
        if not other:
            self.assertTrue(t.release(self.end))
            self.assertEqual(t.phase,'closed')
        self.raw.launch_peer.assert_called_once()
        self.raw.observe_peer_exit.assert_called_once()

    def test_terminal_requires_same_live_instance(self):
        self.lifecycle('other')

    def test_death_before_deletion(self):
        self.lifecycle('early')

    def test_missing_helper_terminal(self):
        self.lifecycle('missing')

    def test_stale_observer(self):
        self.lifecycle('stale')

    def test_same_instance_close(self):
        self.lifecycle(False)
