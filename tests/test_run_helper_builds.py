"""Real local lease and socket frames. No guest, ADB, Appium or LA."""
from contextlib import ExitStack, nullcontext
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from workbench import run_helper_builds as builds
from workbench.device_lease import DeviceLease
from workbench.guest_baseline import ServiceGeneration


class BuildWitnessTests(unittest.TestCase):
    def setup_attempt(self, stack):
        self.stack = stack
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.lease = stack.enter_context(DeviceLease('fixture', root))
        self.generation = ServiceGeneration()
        self.selection = object()
        self.requests = []

    def read(self):
        return builds.observe_builds('fixture', self.lease, self.selection, 17,
                                     lambda deadline: None, time.monotonic()+3)

    def test_missing_owner_is_a_veto_before_open(self):
        self.setup_attempt(self.enterContext(ExitStack()))
        with patch.object(builds, '_open_peer') as opened:
            with self.assertRaisesRegex(ValueError, 'guest_service_owner_generation_unavailable'):
                self.read()
            opened.assert_not_called()

    def test_locked_read_and_one_shot(self):
        self.setup_attempt(self.enterContext(ExitStack()))
        # Parse the fixed command; do not execute it on the host or a guest.
        subprocess.run(['/bin/sh','-n'], input=builds._SCRIPT, text=True, check=True)
        result = self.exchange('ok')
        self.assertEqual([b.version for b in result], [285, 0, 203])
        self.assertEqual([b.package for b in result], list(builds.PACKAGES))
        self.assertEqual(self.requests, [b'host:tport:serial:fixture', builds._SERVICE.encode()])
        with self.assertRaisesRegex(ValueError, 'verification_already_reserved'):
            self.read()

    def test_stale_before_selection_never_opens(self):
        self.setup_attempt(self.enterContext(ExitStack()))
        with patch.object(builds, '_open_peer') as opened:
            with self.assertRaisesRegex(ValueError, 'guest_read_deadline'):
                builds.observe_builds('fixture', self.lease, self.selection, 17,
                                      lambda deadline: None, time.monotonic()-1)
            with self.assertRaisesRegex(ValueError, 'helper_build_binding'):
                builds.observe_builds('other', self.lease, self.selection, 17,
                                      lambda deadline: None, time.monotonic()+1)
            opened.assert_not_called()

    def test_mismatch_or_incomplete_never_yields_builds(self):
        for mode in ('wrong_transport','changed_image','missing','split','digest','version',
                     'lost','duplicate','wrong_user','late','revoked','trailing'):
            with self.subTest(mode=mode), ExitStack() as stack:
                self.setup_attempt(stack)
                with self.assertRaises((ValueError, OSError)):
                    self.exchange(mode)
                self.assertEqual(len(self.requests), 0 if mode in ('changed_image','revoked') else
                                 1 if mode=='wrong_transport' else 2)
                # Each failure permanently consumes this lease's one observation.
                with self.assertRaisesRegex(ValueError, 'verification_already_reserved'):
                    self.read()

    def exchange(self, mode):
        def replace(name, **options):
            return self.stack.enter_context(patch.object(builds, name, **options))
        replace('_service_owner_generation', return_value=self.generation)
        image = self.stack.enter_context(open(__file__,'rb'))
        replace('official_qt_adb', return_value=nullcontext((image, lambda: None)))
        client, peer = socket.socketpair()
        self.stack.callback(client.close)
        replace('_open_peer', return_value=client)
        replace('_peer', side_effect=lambda s,*a: 2 if mode=='changed_image' and s is client else 1)
        if mode=='revoked':
            self.generation.revoke()
        errors = []

        def serve():
            try:
                with peer, peer.makefile('rb') as stream:
                    peer.settimeout(3)
                    def frame():
                        prefix = stream.read(4)
                        if not prefix:
                            return False
                        self.requests.append(stream.read(int(prefix,16)))
                        return True
                    if not frame():
                        return
                    peer.sendall(b'OKAY'+struct.pack('=Q', 18 if mode=='wrong_transport' else 17))
                    if not frame():
                        return
                    lines = [f'{b.package} {b.version} {b.sha256}\n' for b in builds._BUILDS]
                    if mode=='missing': lines.pop()
                    if mode=='duplicate': lines[1]=lines[0]
                    if mode=='version': lines[1]=lines[1].replace(' 0 ',' 1 ')
                    if mode=='digest': lines[2]=lines[2][:-2]+'0\n'
                    if mode=='split': lines.append('split\n')
                    if mode=='late': self.generation.revoke()
                    raw = ''.join(lines).encode()
                    peer.sendall(b'OKAY'+struct.pack('<BI',1,len(raw))+raw)
                    if mode!='lost':
                        peer.sendall(struct.pack('<BIB',3,1,51 if mode=='wrong_user' else 0)
                                     + (b'x' if mode=='trailing' else b''))
            except Exception as exc:
                errors.append(exc)

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        try:
            return self.read()
        finally:
            client.close()
            worker.join(4)
            self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])
