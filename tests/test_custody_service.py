"""Service scheduling and budgets only. No enrollment, authority or signer."""
from contextlib import contextmanager
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from workbench import custody_service as service
from workbench import station_exchange as client

ROOT = Path(__file__).resolve().parents[1]


class ServiceTests(unittest.TestCase):
    def test_no_unregistered_inputs(self):
        with self.assertRaisesRegex(ValueError,'custody_service_not_enrolled'):
            service.run(None,None,time.monotonic()+90)

    @unittest.skipUnless(shutil.which('cc'),'C compiler')
    def test_native_wait_budget(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        case = root/'case.c'
        case.write_text('''#include "custody_budget.h"
#include <assert.h>
int main(void) {
    struct timespec start = {100,0}, prepared = {100,90000000};
    assert(peer_wait_ns(190.0,start)==30000000000LL);
    assert(peer_wait_ns(100.125,start)==125000000);
    assert(peer_wait_ns(100.125,prepared)<=35000001);
    assert(peer_wait_ns(100.125,prepared)>=34999999);
    assert(!peer_wait_ns(100.05,prepared));
    assert(!peer_wait_ns(100.0,start));
    assert(!peer_wait_ns(NAN,start));
}''')
        subprocess.run(['cc','-I',ROOT/'adapters/macos',case,'-lm','-o',root/'case'],
                       check=True,timeout=20)
        subprocess.run([root/'case'],check=True,timeout=5)

    def test_cancel_wire_long_and_expired(self):
        for duration in (90,0,-1,0.01):
            end = time.monotonic()+duration
            request = client._frame(2,b'opaque',None,end)
            @contextmanager
            def guard():
                if duration==0.01:
                    time.sleep(0.02)
                yield
            a,b = socket.socketpair()
            with a,b:
                b.settimeout(1)
                if duration==90:
                    b.sendall(b'WBA1\x02\x00\x01x')
                    b.shutdown(socket.SHUT_WR)
                    self.assertEqual(client._transfer(a,request,guard,end),b'x')
                    self.assertEqual(b.recv(4096),request)
                    self.assertEqual(b.recv(1),b'')
                else:
                    with self.assertRaises(ValueError):
                        client._transfer(a,request,guard,end)
                    b.setblocking(False)
                    with self.assertRaises(BlockingIOError):
                        b.recv(1)

    def test_service_concurrent_drain(self):
        # Scheduling only: opaque one-byte work labels, not WBC1 evidence.
        pending = []
        for op in (0,1,2):
            a,b = socket.socketpair()
            self.enterContext(a)
            self.enterContext(b)
            a.sendall(bytes([op]))
            pending.append(b)
        stop = threading.Event()
        seen = []
        def handle(peer,end):
            op = peer.recv(1)[0]
            seen.append(op)
            if op==2:
                stop.set()
            elif not stop.wait(1):
                raise TimeoutError()
            return op
        self.assertTrue(service._serve(lambda _:pending.pop(0),handle,time.monotonic()+2))
        self.assertEqual(sorted(seen),[0,1,2])

    def test_late_accept_never_dispatches(self):
        a,b = socket.socketpair()
        with a,b:
            def accept(timeout):
                time.sleep(timeout+0.01)
                return a
            calls = []
            with self.assertRaisesRegex(ValueError,'custody_service_unconfirmed'):
                service._serve(accept,lambda *args:calls.append(1),time.monotonic()+0.015)
            self.assertEqual(calls,[])
            self.assertEqual(a.fileno(),-1)

    @unittest.skipUnless(sys.platform=='darwin' and platform.machine()=='arm64'
                         and sys.version_info[:2]==(3,12),'Mac arm64')
    def test_archive_entry_not_enrolled(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))/'build'
        subprocess.run([sys.executable,'-I','-S',ROOT/'scripts/build_custody_service.py',root],
                       check=True,capture_output=True,timeout=60)
        proc = subprocess.run([root/'check-custody-service','--check-service'],
                              cwd='/',env={},capture_output=True,timeout=8)
        self.assertEqual((proc.returncode,proc.stderr.strip()),(2,b'custody_service_not_enrolled'))
