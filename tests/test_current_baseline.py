"""Real temporary flock and framed local streams, no Android or live owner."""
from contextlib import contextmanager, suppress
from dataclasses import replace
import json
from pathlib import Path
import socket
import struct
import tempfile
import time
import unittest
from unittest.mock import patch

from scripts import review_current_baseline as review
from workbench.device_lease import DeviceLease, LeaseBlocked
from workbench.guest_baseline import ServiceGeneration


class Fixture:
    def __init__(self, lease, fault):
        self.bound = review.Binding(lease.key, 'a'*64, 7, 12,
                                    (10001,10002,10003,10004), ('b'*64,'c'*64), ('d'*64,))
        self.generation = ServiceGeneration()
        self.fault = fault
        self.reads = self.closed = 0
        self.lease = lease

    @contextmanager
    def exclude(self, identity, end):
        self.identity = identity
        try:
            yield self.bound
        finally:
            self.closed += 1

    def current(self, challenge, end):
        if challenge[0] != self.identity:raise AssertionError('binding')
        if self.fault=='epoch' and self.reads:
            return replace(self.bound,epoch=13)
        return self.bound

    @contextmanager
    def read_idle(self, query, challenge, current, end):
        if query!=review.QUERY or challenge[1]!=self.reads+1:raise AssertionError('query')
        if self.fault=='revoked':self.generation.revoke()
        current()
        self.reads += 1
        ids = self.bound.uids
        if self.fault=='changed' and self.reads==2:ids=ids[::-1]
        if self.fault=='collision':ids=ids[:-1]+ids[:1]
        state='2 (TOP)' if self.fault=='busy' else '20 (NONEXISTENT)'
        data=''.join(f'{pkg} {uid} {state}\n' for pkg,uid in zip(review.ROLES,ids)).encode()
        left,right=socket.socketpair()
        with left,right:
            right.sendall(struct.pack('<BI',1,len(data))+data)
            if self.fault!='truncated':right.sendall(struct.pack('<BIB',3,1,0))
            right.shutdown(socket.SHUT_WR)
            yield left

    def sessions(self, challenge, end):
        result=dict.fromkeys(self.bound.sessions,())
        if self.fault=='missing':result.popitem()
        if self.fault=='session':result['b'*64]=('active',)
        if self.fault=='unknown':result['c'*64]=None
        if self.fault=='stale':challenge=(challenge[0],0)
        return challenge,'sessions',result

    def forwards(self, challenge, end):
        if self.fault=='extra':return challenge,'forwards',{'d'*64:(), 'e'*64:()}
        if self.fault=='forward':return challenge,'forwards',{'d'*64:('occupied',)}
        if self.fault=='late':time.sleep(.03)
        if self.fault=='stop' and self.reads==2:self.generation.revoke()
        return challenge,'forwards',{'d'*64:()}


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lease=DeviceLease('fixture',self.path)
        self.expected=Fixture(self.lease,None).bound
        with self.lease:pass
        self.state=next(self.path.glob('*.state'))
        self.old=self.state.read_bytes()
        self.inode=self.state.stat().st_ino

    def retained(self):
        self.assertEqual((self.state.read_bytes(),self.state.stat().st_ino),(self.old,self.inode))
        self.assertFalse(list(self.path.glob('*.commit')))
        with self.assertRaisesRegex(LeaseBlocked,'device_quarantined'):
            self.lease.inspect_prior_state()

    def test_idle_is_current_not_historical_or_an_admission(self):
        for _ in range(2):
            owner=Fixture(self.lease,None)
            def sessions(challenge,end):
                with self.assertRaisesRegex(LeaseBlocked,'device_busy'):
                    with DeviceLease('fixture',self.path):self.fail()
                return Fixture.sessions(owner,challenge,end)
            owner.sessions=sessions
            self.assertEqual(review.assess(self.lease,self.expected,owner,time.monotonic()+1),
                             'current_idle_observed_quarantine_retained')
            self.assertEqual((owner.reads,owner.closed),(2,1))
            self.retained()
        audits=list(self.path.glob('*.baseline.*'))
        self.assertEqual(len(audits),2)
        for item in audits:
            row=json.loads(item.read_bytes())
            self.assertEqual((row['samples'],row['historical_terminal'],row['decision']),
                             (2,'unknown','quarantine_retained'))
            self.assertEqual([r['round'] for r in row['rounds']],[1,2])
            for r in row['rounds']:
                self.assertEqual(r['idle_uids'],list(self.expected.uids))
                self.assertEqual(r['empty_sessions'],sorted(self.expected.sessions))
                self.assertEqual(r['empty_forwards'],sorted(self.expected.forwards))
            self.assertEqual(row['epoch'],self.expected.epoch)
            self.assertEqual(item.stat().st_mode & 0o777,0o600)

    def test_fresh_descriptor_required_before_and_after_exclusion(self):
        for at in (1,2):
            owner=Fixture(self.lease,None)
            reread=review._reread
            calls=[]
            def check(*args):
                calls.append(owner.closed)
                if len(calls)==at:raise OSError('readback unavailable')
                return reread(*args)
            with patch.object(review,'_reread',check),self.assertRaises(OSError):
                review.assess(self.lease,self.expected,owner,time.monotonic()+1)
            self.assertEqual(calls,[0,1][:at])
            self.retained()

    def test_incomplete_or_stale(self):
        for fault in ('epoch','changed','collision','busy','truncated','missing','unknown',
                      'session','extra','forward','late','stop','revoked','resource','domain','stale','subset'):
            with self.subTest(fault=fault):
                owner=Fixture(self.lease,fault)
                if fault=='resource':owner.bound=replace(owner.bound,resource='f'*64)
                if fault=='domain':owner.bound=replace(owner.bound,sessions=())
                if fault=='subset':owner.bound=replace(owner.bound,sessions=('b'*64,))
                end=time.monotonic()+(.02 if fault=='late' else 1)
                with self.assertRaises(ValueError):review.assess(self.lease,self.expected,owner,end)
                if fault in ('revoked','resource','domain'):self.assertEqual(owner.reads,0)
                self.assertEqual(owner.closed,1)
                self.retained()

    def test_stop_during_sync(self):
        owner=Fixture(self.lease,None)
        with patch.object(review.os,'fsync',side_effect=lambda fd:owner.generation.revoke()):
            with self.assertRaises(ValueError):review.assess(self.lease,self.expected,owner,time.monotonic()+1)
        self.retained()

    def test_suppressed_failure_is_not_completion(self):
        @contextmanager
        def suppressing(scope):
            with scope as value, suppress(ValueError, OSError):
                yield value

        for fault,reads in [('busy',1),('changed',2),('truncated',1),
                            ('session',1),('forward',1),('sync',2)]:
            with self.subTest(fault=fault):
                owner=Fixture(self.lease,fault)
                read,exclude=owner.read_idle,owner.exclude
                if fault in ('busy','changed','truncated'):
                    owner.read_idle=lambda *args:suppressing(read(*args))
                else:
                    owner.exclude=lambda *args:suppressing(exclude(*args))
                with patch.object(review.os,'fsync',side_effect=(
                        OSError('sync unavailable') if fault=='sync' else review.os.fsync)):
                    with self.assertRaisesRegex(LeaseBlocked,'current_baseline_unverified'):
                        review.assess(self.lease,self.expected,owner,time.monotonic()+1)
                self.assertEqual((owner.reads,owner.closed),(reads,1))
                self.retained()
