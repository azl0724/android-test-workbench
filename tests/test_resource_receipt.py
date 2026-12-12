import concurrent.futures
from dataclasses import replace
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from workbench.device_lease import DeviceLease
from workbench.resource_receipt import issue_challenge,consume


@unittest.skipUnless(Path('/usr/bin/openssl').is_file(),'requires host signature verifier')
class ReceiptTests(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        # Ephemeral synthetic issuer, never installed or loaded by the CLI.
        self.key=root/'test.key'
        self.ssl('genrsa','-out',str(self.key),'2048')
        self.pub=self.ssl('rsa','-in',str(self.key),'-pubout')
        self.lease=self.enterContext(DeviceLease('fixture-a',root/'leases'))
        self.other=self.enterContext(DeviceLease('fixture-b',root/'leases'))
        self.c=issue_challenge(self.lease)

    def ssl(self,*args,data=None):
        return subprocess.run(['/usr/bin/openssl',*args],input=data,capture_output=True,
                              check=True,timeout=5).stdout

    def sign(self,c):
        return self.ssl('dgst','-sha256','-sign',str(self.key),data=c.message())

    def test_only_one_parallel_consumption(self):
        sig=self.sign(self.c)
        def once(_):
            try:consume(self.lease,self.c,sig,issuer_public_pem=self.pub)
            except ValueError as exc:return str(exc)
            return 'consumed'
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(once,range(2)),['consumed','verification_already_reserved_or_unknown'])
        self.assertEqual(once(None),'verification_already_reserved_or_unknown')

    def test_target_generation_expiry_and_tamper(self):
        sig=self.sign(self.c)
        for lease,c,reason in [(self.other,self.c,'binding'),
                               (self.lease,replace(self.c,lease='a'*64),'binding'),
                               (self.lease,replace(self.c,nonce='a'*64),'signature'),
                               (self.lease,replace(self.c,expires_ns=time.monotonic_ns()-1),'expired')]:
            with self.subTest(reason=reason),self.assertRaisesRegex(ValueError,reason):
                consume(lease,c,sig,issuer_public_pem=self.pub)
        with self.assertRaisesRegex(ValueError,'signature'):
            consume(self.lease,self.c,b'invented',issuer_public_pem=self.pub)

    def test_contended_consumption_expires_while_lock_still_held(self):
        c=replace(self.c,expires_ns=time.monotonic_ns()+500_000_000)
        sig=self.sign(c)
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            with self.lease._verification_lock:
                future=pool.submit(consume,self.lease,c,sig,issuer_public_pem=self.pub)
                with self.assertRaisesRegex(ValueError,'guest_grant_expired'):
                    future.result(timeout=1.5)
                self.assertEqual(list(self.lease.directory.glob('*.verification.*')),[])
