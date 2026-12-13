"""Issuer-side mechanics only: no signer, registered peer or launcher."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
import os
from pathlib import Path
import platform
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from workbench import custody_receiver as receiver
from workbench import station_deployment as dep
from workbench import station_exchange as client
from workbench.device_lease import DeviceLease


class ReceiverTests(unittest.TestCase):
    def test_state_only_same_peer_once(self):
        binding = object()
        attempt = receiver._Attempt()
        attempt.begin(0,binding,None)
        attempt.commit(0,binding,b'opaque')
        for identity,proof in ((object(),b'opaque'),(binding,b'different')):
            with self.assertRaises(ValueError):
                attempt.begin(1,identity,proof)
        attempt.begin(1,binding,b'opaque')
        with self.assertRaises(ValueError):
            attempt.begin(1,binding,b'opaque')
        attempt.commit(1,binding,b'opaque')
        self.assertEqual(attempt.stage,'redeemed')
        attempt.begin(2,binding,None)
        attempt.commit(2,binding,b'opaque')
        self.assertEqual(attempt.stage,'cancelled')
        self.assertIsNone(attempt.proof)

    def test_stop_fences_pending_consuming_and_lost_cancel(self):
        for op in (0,1):
            binding = object()
            attempt = receiver._Attempt()
            attempt.begin(0,binding,None)
            if op:
                attempt.commit(0,binding,b'opaque')
                attempt.begin(1,binding,b'opaque')
            attempt.begin(2,binding,None)
            with self.assertRaises(ValueError):
                attempt.commit(op,binding,b'late')
            with self.assertRaises(ValueError):
                attempt.begin(2,binding,None)
            self.assertEqual(attempt.stage,'stopping')

    def test_no_public_owner(self):
        with self.assertRaisesRegex(ValueError,'custody_client_not_enrolled'):
            receiver.Receiver(None,None)

    def test_wire_half_close_and_deadline(self):
        def parse(peer,end):
            with peer:
                args = receiver._request(peer,end)
                # No decision. Only check the existing client's byte framing.
                peer.sendall(struct.pack('!4sBH',b'WBA1',args[0],1)+b'x')
                return args
        with ThreadPoolExecutor(1) as pool:
            for op in range(3):
                left,right = socket.socketpair()
                end = time.monotonic()+2
                proof = b'opaque' if op==1 else None
                future = pool.submit(parse,right,end)
                with left:
                    sent = client._frame(op,b'body',proof,end)
                    self.assertEqual(client._transfer(left,sent,nullcontext,end),b'x')
                result = future.result(timeout=3)
                self.assertEqual(result[:4],(op,int(end*1e9),b'body',proof or b''))
                self.assertLessEqual(result[4],end)

    def test_no_processing_partial_or_extra_frame(self):
        end = time.monotonic()+2
        frame = client._frame(0,b'opaque',None,end)
        for data in (frame[:-1],frame+b'x',client._frame(0,b'opaque',None,end-3)):
            left,right = socket.socketpair()
            with left,right:
                left.sendall(data)
                left.shutdown(socket.SHUT_WR)
                with self.assertRaises(ValueError):
                    receiver._request(right,end)

    def test_exact_live_lease_marker_and_release(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch('workbench.device_lease.operator_root',return_value=root))
        self.enterContext(patch.object(receiver,'operator_root',return_value=root))
        lease = self.enterContext(DeviceLease('synthetic',root))
        end = time.monotonic()+3
        identity = ['workbench.held-lease/1',*lease.bind_station()]
        row = [*dep._INTENT,'a'*64,lease.key,'scope','run','b'*64,os.getpid(),
               lease.verification_key,'c'*64,int(end*1e9),int(end*1e9),identity]
        body = dep._encode(row)
        expected = (os.getpid(),os.getuid(),row[7],lease.key,'scope')
        self.assertEqual(receiver._claim(body,*expected),row)
        with self.assertRaises(ValueError):
            receiver._claim(body,os.getpid()+1,*expected[1:])
        with self.assertRaises(FileNotFoundError):
            receiver._live(row,body,end)
        with lease.verification_claim('station:'+lease.verification_key,dep._sha(body),end,time.monotonic):
            lease.check_station()
        before = {p:p.read_bytes() for p in root.iterdir()}
        receiver._live(row,body,end)
        with self.assertRaises(ValueError):
            receiver._live(row,body+b' ',end)
        self.assertEqual(before,{p:p.read_bytes() for p in root.iterdir()})
        lease.release()
        with self.assertRaisesRegex(ValueError,'custody_lease_not_held'):
            receiver._live(row,body,end)

    @unittest.skipUnless(sys.platform=='darwin' and platform.machine()=='arm64'
                         and sys.version_info[:2]==(3,12),'Mac arm64')
    def test_build_builtin_only(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/'built'
            subprocess.run([sys.executable,'-I','-S',root/'scripts/build_custody_receiver.py',out],
                           check=True,capture_output=True,timeout=45)
            self.assertEqual([p.name for p in out.iterdir()],['custody_receiver.o'])
