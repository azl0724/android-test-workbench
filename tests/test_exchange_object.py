"""Wire-only exchange tests. No enrolled peer, grants, signatures or devices."""
from contextlib import nullcontext, contextmanager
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

from scripts.build_station_host import ROOT, _compile, _file
from scripts.station_exchange import _Link
from workbench import station_exchange as wire


class ClientTests(unittest.TestCase):
    def test_no_route_without_sealed_peer(self):
        with patch.object(socket,'socket') as connect:
            with self.assertRaisesRegex(ValueError,'station_exchange_peer_missing'):
                wire.dispatch(0,b'opaque',None,None,time.monotonic()+1,'','',b'',None)
            connect.assert_not_called()

    def test_wire_operations_no_ticket_serialization(self):
        # Transport framing only: opaque reply bytes are not verified evidence.
        end = time.monotonic()+2
        for op in (0,1,2):
            proof = b'opaque' if op==1 else None
            frame = wire._frame(op,b'intent',proof,end)
            left,right = socket.socketpair()
            with left,right:
                right.sendall(struct.pack('!4sBH',b'WBA1',op,3)+b'raw')
                right.shutdown(socket.SHUT_WR)
                self.assertEqual(wire._transfer(left,frame,nullcontext,end),b'raw')
                right.settimeout(1)
                expected = struct.pack('!4sBQHH',b'WBC1',op,int(end*1e9),6,len(proof or b''))
                self.assertEqual(right.recv(4096),expected+b'intent'+(proof or b''))
                right.setblocking(False)
                with self.assertRaises(BlockingIOError):
                    right.recv(1)

    def test_lease_at_send(self):
        from workbench.device_lease import DeviceLease
        with (tempfile.TemporaryDirectory() as tmp,
              patch('workbench.device_lease.operator_root',return_value=Path(tmp)),
              DeviceLease('synthetic',Path(tmp)) as lease):
            end = time.monotonic()+2
            @contextmanager
            def held():
                with lease._claim_lock(end,time.monotonic):
                    lease.check_station()
                    yield
            left,right = socket.socketpair()
            with left,right:
                with lease._claim_lock(end,time.monotonic):
                    lease.bind_station()
                request = wire._frame(0,b'opaque',None,end)
                right.sendall(b'WBA1\x00\x00\x01x')
                right.shutdown(socket.SHUT_WR)
                self.assertEqual(wire._transfer(left,request,held,end),b'x')
                self.assertEqual(right.recv(4096),request)

    def test_stopped_or_late_never_sent(self):
        @contextmanager
        def stopped():
            raise ValueError('withdrawn')
            yield
        for commit,end in ((stopped,time.monotonic()+1),(nullcontext,time.monotonic()-1)):
            left,right = socket.socketpair()
            with left,right:
                with self.assertRaises(ValueError):
                    wire._transfer(left,wire._frame(2,b'intent',None,end),commit,end)
                right.setblocking(False)
                with self.assertRaises(BlockingIOError):
                    right.recv(1)

    def test_reply_incomplete_unrelated_extra_or_pending(self):
        for reply in (b'',b'WBA1\x02\x00\x01x',b'WBA1\x00\x00\x02x',
                      b'WBA1\x00\x00\x01xx',None):
            left,right = socket.socketpair()
            with left,right:
                if reply is not None:
                    right.sendall(reply)
                    right.shutdown(socket.SHUT_WR)
                end = time.monotonic()+0.1
                request = wire._frame(0,b'intent',None,end)
                with self.assertRaises((TimeoutError,ValueError)):
                    wire._transfer(left,request,nullcontext,end)
                right.settimeout(1)
                self.assertEqual(right.recv(4096),request)

    @unittest.skipUnless(sys.platform=='darwin' and platform.machine()=='arm64'
                         and sys.version_info[:2]==(3,12),'Mac arm64 host')
    def test_real_client_object_links_without_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root/'client'
            subprocess.run([sys.executable,'-I','-S',ROOT/'scripts/build_exchange_object.py',
                            out],check=True,timeout=45)
            # Deliberately absent authority fields. Never activate this link.
            header = (b'#define WB_RESOURCE_DIGEST ((char[65]){0})\n'
                      b'#define WB_GRANT NULL\n#define WB_ISSUER_PEM NULL\n')
            policy = ROOT/'workbench/station_deployment.py'
            link = _Link({},header,(out/'exchange.o').read_bytes(),_file(policy)[0])
            worker = Path(sys.executable).resolve(strict=True)
            image = root/'client-link'
            _compile(image,ROOT,{},worker,_file(worker,worker=True)[0],link)
            self.assertEqual(image.stat().st_mode & 0o777,0o600)
            print('unsigned client link only, sha256:',_file(image)[0])
