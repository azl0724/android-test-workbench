import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from workbench.device_lease import DeviceLease, LeaseBlocked


class HostInstrumentationTests(unittest.TestCase):
    def test_locked_host_generation_is_not_a_device_terminal(self):
        with tempfile.TemporaryDirectory() as tmp:
            with DeviceLease('fixture', Path(tmp)) as lease:
                with self.assertRaises(LeaseBlocked):
                    with DeviceLease('fixture', Path(tmp)):
                        self.fail('competing lease entered')
                result = subprocess.run(
                    ['node', str(Path(__file__).with_name('instrumentation_observer.mjs'))],
                    input=json.dumps([lease.key, lease.verification_key]), text=True,
                    capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('device ownership and terminal unknown', result.stdout)
                # No independent device terminal has been supplied: no finish().
            with self.assertRaisesRegex(LeaseBlocked, 'quarantined'):
                with DeviceLease('fixture', Path(tmp)):
                    self.fail('unknown device state reused')
