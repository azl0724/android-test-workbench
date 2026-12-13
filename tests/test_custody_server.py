"""Local decision accounting, with real temporary leases, no signing or issuer."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from workbench.custody_server import CustodyServer, _Transaction
from workbench.device_lease import DeviceLease
from workbench.guest_baseline import ServiceGeneration
from workbench.station_receipt import _message
from workbench.station_runtime import IssuedTicket


class TranscriptTests(unittest.TestCase):
    def test_android_checks_the_same_preimage(self):
        if not shutil.which('javac') or not shutil.which('java') or subprocess.run(
                ['javac', '-version'], capture_output=True, timeout=10).returncode:
            self.skipTest('JDK needed')
        source = Path(__file__).resolve().parents[1]/'adapters/android/observer/RedemptionProof.java'
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        case = root/'Transcript.java'
        case.write_text('''package workbench.runner;
public class Transcript {
    public static void main(String[] args) throws Exception {
        System.out.write(RedemptionProof.message(args[0], args[1]));
        try {
            RedemptionProof.message(args[0], "bad");
            throw new AssertionError();
        } catch (IllegalArgumentException expected) {}
        try {
            RedemptionProof.verify(null, args[0], args[1], new byte[]{1});
            throw new AssertionError();
        } catch (java.security.GeneralSecurityException expected) {}
    }
}''')
        subprocess.run(['javac', '-proc:none', '-d', root, source, case], check=True, timeout=30)
        body, proof = b'synthetic intent', b'opaque reservation bytes'
        actual = subprocess.check_output(['java', '-cp', root, 'workbench.runner.Transcript',
                                          hashlib.sha256(body).hexdigest(),
                                          hashlib.sha256(proof).hexdigest()], timeout=15)
        self.assertEqual(actual, _message('redeem', body, proof))
        self.assertNotEqual(actual, _message('cancel', body, None))


class DecisionTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch('workbench.device_lease.operator_root', return_value=root))
        self.lease = self.enterContext(DeviceLease('synthetic', root))
        self.lease.bind_station()
        self.end = time.monotonic() + 3
        self.intent = b'synthetic'
        self.marker = object()
        self.ticket = SimpleNamespace(generation=ServiceGeneration())
        self.tx = _Transaction()
        self.tx.begin(self.intent, self.lease, self.end, original=self.ticket.generation)

    def step(self, op, ticket=None, marker=None):
        ticket = self.ticket if ticket is None else ticket
        with self.tx.decision(self.lease, ticket, self.end) as generation:
            return self.tx.commit(op, self.intent, self.lease,
                                  self.marker if marker is None else marker, ticket, generation, self.end)

    def test_generation_change_before_commit(self):
        original = self.step('issue')
        self.step('redeem')
        with self.tx.decision(self.lease, self.ticket, self.end):
            self.ticket.generation = ServiceGeneration()
            with self.assertRaises(ValueError):
                self.tx.commit('deliver', self.intent, self.lease, self.marker, self.ticket,
                               original, self.end)
        self.assertEqual(self.tx.stage, 'consuming')
        self.tx.cancel(self.intent, self.end)
        with self.assertRaises(ValueError):
            original.check_live()
        self.ticket.generation.check_live()

    def test_delivery_expired_while_wrapping(self):
        original = self.step('issue')
        self.step('redeem')
        self.assertIs(self.step('deliver'), original)
        original.revoke()
        with self.assertRaisesRegex(ValueError, 'guest_service_changed'):
            IssuedTicket(self.ticket, self.lease.verification_key, self.lease.key,
                         int(self.end*1e9), self.lease.bind_station(),
                         activation=b'opaque', original=original)
        self.tx.cancel(self.intent, self.end)
        self.assertEqual(self.tx.stage, 'cancelled')

    def test_stop_requested_before_delivery_commit(self):
        original = self.step('issue')
        self.step('redeem')
        with self.tx.decision(self.lease, self.ticket, self.end):
            self.assertFalse(original.revoke_until(time.monotonic()))
            with self.assertRaisesRegex(ValueError, 'guest_service_changed'):
                self.tx.commit('deliver', self.intent, self.lease, self.marker, self.ticket,
                               original, self.end)
        self.tx.cancel(self.intent, self.end)
        self.assertEqual(self.tx.stage, 'cancelled')

    def test_wrap_uses_only_transaction_generation(self):
        original = self.step('issue')
        self.step('redeem')
        self.assertIs(self.step('deliver'), original)
        args = (self.ticket, self.lease.verification_key, self.lease.key,
                int(self.end*1e9), self.lease.bind_station())
        wrapper = IssuedTicket(*args, activation=b'opaque', original=original)
        wrapper.check_delivery(self.end)
        self.ticket.generation = ServiceGeneration()
        with self.assertRaises(ValueError):
            wrapper.check_delivery(self.end)
        with self.assertRaises(ValueError):
            IssuedTicket(*args, activation=b'opaque', original=original)
        with self.assertRaises(ValueError):
            IssuedTicket(*args, activation=b'opaque')
        self.tx.cancel(self.intent, self.end)
        self.ticket.generation.check_live()

    def test_consumption_and_delivery_once(self):
        self.step('issue')
        with self.assertRaises(ValueError):
            self.step('deliver')
        barrier = threading.Barrier(2)
        def compete():
            barrier.wait(1)
            try:
                self.step('redeem')
                return 1
            except ValueError:
                return 0
        with ThreadPoolExecutor(2) as pool:
            results = [pool.submit(compete) for _ in range(2)]
            self.assertEqual(sum(f.result() for f in results), 1)
        self.step('deliver')
        self.assertEqual(self.tx.stage, 'redeemed')
        with self.assertRaises(ValueError):
            self.step('deliver')
        self.tx.cancel(self.intent, self.end)
        self.assertEqual(self.tx.stage, 'cancelled')
        self.assertIsNone(self.tx.ticket)
        with self.assertRaises(ValueError), self.ticket.generation.sending(self.end):
            self.fail()

    def test_no_reconstruction_or_object_substitution(self):
        with self.assertRaisesRegex(ValueError, 'already_reserved'):
            _Transaction().begin(self.intent, self.lease, self.end, original=self.ticket.generation)
        self.step('issue')
        with self.assertRaises(ValueError):
            self.step('redeem', SimpleNamespace(generation=self.ticket.generation))
        with self.assertRaises(ValueError):
            self.step('redeem', marker=object())
        with self.assertRaises(ValueError):
            self.tx.fence(b'other')
        self.step('redeem')
        self.ticket.generation = ServiceGeneration()
        with self.assertRaises(ValueError):
            self.step('deliver')

    def test_cancel_during_redemption_or_lost_response(self):
        self.step('issue')
        self.step('redeem')
        self.tx.fence(self.intent)
        for op in ('deliver', 'redeem'):
            with self.assertRaises(ValueError):
                self.step(op)
        self.tx.cancel(self.intent, self.end)
        self.assertEqual(self.tx.stage, 'cancelled')

    def test_expiry_and_generation_loss(self):
        self.step('issue')
        with patch('time.monotonic', return_value=self.end), self.assertRaises(ValueError):
            self.step('redeem')
        self.ticket.generation.revoke()
        with self.assertRaises(ValueError):
            self.step('redeem')
        self.assertEqual(self.tx.stage, 'reserved')

    def test_expired_cancel_fences_without_confirmation(self):
        self.step('issue')
        with self.assertRaises(ValueError):
            self.tx.cancel(self.intent, time.monotonic())
        self.assertTrue(self.tx.stop.is_set())
        self.assertNotEqual(self.tx.stage, 'cancelled')
        with self.assertRaises(ValueError):
            self.step('redeem')

    def test_no_dispatch_and_no_lease(self):
        with self.assertRaises(ValueError):
            CustodyServer().reserve(self.intent, b'', self.ticket, self.end)
        self.lease.release()
        with self.assertRaises(ValueError):
            self.step('issue')
