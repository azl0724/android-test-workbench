"""Isolated receiver state tests. No enrollment, signer or OS listener."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os
import platform
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from workbench import custody_receiver as rx, station_exchange as client
from workbench import station_deployment as dep, station_receipt
from workbench.custody_issuer import OwnerIssuer
from workbench.custody_journal import Journal, initialize
from workbench.device_lease import DeviceLease


class OwnerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.end = time.monotonic()+5

    def receiver(self):
        # Keep the real lease check, framing, locks and durable state. Only
        # the test process uses opaque operation labels in place of crypto.
        self.enterContext(patch('workbench.device_lease.operator_root',return_value=self.root))
        self.enterContext(patch.object(rx,'operator_root',return_value=self.root))
        lease = self.enterContext(DeviceLease('synthetic',self.root))
        instance = rx.Receiver.__new__(rx.Receiver)
        instance.pid = os.getpid()
        instance.profile = (os.getuid(),None,None,lease.key,'scope',None)
        instance.identity = lambda *args:(os.getpid(),'local-test')
        instance._profile_current = lambda:None
        instance.pin = 'a'*64
        instance.lock = threading.Lock()
        instance.attempt = rx._Attempt()
        self.path = self.root/'ledger'
        initialize(self.path)
        instance.journal = Journal(self.path)
        self.calls = []
        def label(message,end):
            self.calls.append(message)
            return b'event'
        issuer = OwnerIssuer.__new__(OwnerIssuer)
        issuer.lock = threading.Lock()
        issuer.body = issuer.proof = None
        issuer.stage = 'fresh'
        issuer.hardware = label
        issuer._check = lambda *args,**kwargs:None
        instance.issuer = issuer
        self.enterContext(patch.object(dep,'_verify',return_value=None))
        self.enterContext(patch.object(station_receipt,'verify',return_value=True))
        self.rx = instance
        identity = ['workbench.held-lease/1',*lease.bind_station()]
        self.body = dep._encode([*dep._INTENT,instance.pin,lease.key,'scope','run','b'*64,
            os.getpid(),lease.verification_key,'c'*64,int(self.end*1e9),int(self.end*1e9),identity])
        with lease.verification_claim('station:'+lease.verification_key,dep._sha(self.body),
                                      self.end,time.monotonic):
            lease.check_station()

    def request(self,op,end=None):
        end = end or self.end
        left,right = socket.socketpair()
        with left,right:
            left.settimeout(2)
            left.sendall(client._frame(op,self.body,b'event' if op==1 else None,end))
            left.shutdown(socket.SHUT_WR)
            try:
                result = self.rx.serve(right,end)
            except BaseException:
                self.assertEqual(left.recv(64),b'')
                raise
            self.assertEqual(left.recv(64),b'WBA1'+bytes([op,0,5])+b'event')
            self.assertEqual(result,op)

    def test_registered_sender_close_through_receiver(self):
        from contextlib import nullcontext
        from workbench import deployment_identity as ids, owner_activation
        from workbench.guest_baseline import ServiceGeneration
        self.receiver()
        policy=('release','scope')
        self.enterContext(patch.object(dep,'_RELEASE_POLICY',{policy}))
        final=self.rx.final=ids.Identity('a'*64,3,policy,(),(),(),(),())
        boot=self.rx.issuer.activation=owner_activation.Boot(final,b'',self.end+5)
        boot.approve(b'')
        gate=ServiceGeneration()
        for op in (0,1,2):
            a,b=socket.socketpair()
            with a,b,ThreadPoolExecutor(max_workers=1) as pool:
                pending=pool.submit(self.rx.serve,b,self.end)
                wire=client._frame(op,self.body,b'event' if op==1 else None,self.end)
                wire=b'WBC2'+wire[4:17]+bytes.fromhex(final.digest)+wire[17:]
                def retain(sock):
                    owner_activation.retain(sock,self.body,gate,final,self.end)
                self.assertEqual(client._transfer(a,wire,nullcontext,self.end,
                                 retain=retain if op==1 else None),b'event')
                self.assertEqual(pending.result(),op)
                if op==1:gate.check_live()
        self.assertTrue(boot.confirmed.is_set())
        with self.assertRaises(ValueError):gate.check_live()
        self.assertEqual(self.rx.attempt.stage,'cancelled')

    def test_complete_receiver(self):
        self.receiver()
        for op in (0,1,2):
            self.request(op)
        self.assertEqual(self.calls,[self.body,
            station_receipt._message('redeem',self.body,b'event'),
            station_receipt._message('cancel',self.body,None)])
        self.assertEqual(self.rx.attempt.stage,'cancelled')
        with self.assertRaises(ValueError):
            self.request(1)
        self.assertEqual(len(self.calls),3)

    def contention(self,stage,op):
        self.receiver()
        if op:
            self.request(0)
        owner = self.rx.journal
        original = getattr(owner,stage)
        entered = threading.Event()
        def pause(operation,*args,**kwargs):
            if operation==op:
                entered.set()
            return original(operation,*args,**kwargs)
        db = sqlite3.connect(self.path,check_same_thread=False)
        self.addCleanup(db.close)
        def block(operation,*args,**kwargs):
            if operation==op:
                db.execute('BEGIN IMMEDIATE')
            return pause(operation,*args,**kwargs)
        setattr(owner,stage,block)
        with ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.request,op)
            try:
                self.assertTrue(entered.wait(2))
                with self.assertRaises((ValueError,sqlite3.OperationalError)):
                    self.request(2,time.monotonic()+.05)
                self.assertEqual(self.rx.attempt.stage,'stopping')
            finally:
                db.rollback()
            with self.assertRaises(ValueError):
                pending.result(2)
        self.assertEqual(len(self.calls),op+int(stage in ('complete','delivery')))
        self.assertFalse(self.rx.lock.locked())
        if stage!='start':
            self.assertNotEqual(db.execute('SELECT stage FROM attempts').fetchone(),('stopped',))

    def test_wait_before_reserve(self):
        self.contention('start',0)

    def test_wait_before_redeem(self):
        self.contention('dispatch',1)

    def test_wait_after_submission(self):
        self.contention('complete',1)

    def test_wait_before_publication(self):
        self.contention('delivery',0)

    def test_cancel_during_opaque_operation(self):
        self.receiver()
        waiting,release = threading.Event(),threading.Event()
        record = self.rx.issuer.hardware
        def delayed(message,end):
            reply = record(message,end)
            if message==self.body:
                waiting.set()
                self.assertTrue(release.wait(2))
            return reply
        self.rx.issuer.hardware = delayed
        with ThreadPoolExecutor(1) as pool:
            result = pool.submit(self.request,0)
            try:
                self.assertTrue(waiting.wait(2))
                self.request(2)
            finally:
                release.set()
            with self.assertRaises(ValueError):
                result.result(2)
        self.assertEqual(self.rx.issuer.stage,'cancelled')
        self.assertIsNone(self.rx.issuer.proof)
        self.assertEqual(len(self.calls),2)

    def test_public_issuer_no_hardware(self):
        with self.assertRaisesRegex(ValueError,'custody_owner_not_approved'):
            OwnerIssuer(None,lambda *a:self.fail('unexpected key lookup'),self.end)

    def test_expiry_after_database_wait(self):
        self.receiver()
        original = self.rx.journal.dispatch
        def expired(*args,**kwargs):
            original(*args,**kwargs)
            self.clock = self.end+1
        self.rx.journal.dispatch = expired
        self.clock = time.monotonic()
        with patch.object(time,'monotonic',side_effect=lambda:self.clock):
            with self.assertRaises(ValueError):
                self.request(0)
        self.assertEqual(self.calls,[])
        self.request(2)
        self.assertEqual(self.rx.attempt.stage,'cancelled')

    @unittest.skipUnless(sys.platform=='darwin' and platform.machine()=='arm64'
                         and sys.version_info[:2]==(3,12),'Mac arm64')
    def test_no_input_executable(self):
        build = Path(__file__).resolve().parents[1]/'scripts/build_custody_service.py'
        out = self.root/'built'
        subprocess.run([sys.executable,'-I','-S',build,out],check=True,timeout=60,capture_output=True)
        proc = subprocess.run([out/'workbench-custody-owner'],cwd='/',env={},capture_output=True,timeout=8)
        self.assertEqual((proc.returncode,proc.stderr.strip()),(2,b'custody_service_not_enrolled'))
