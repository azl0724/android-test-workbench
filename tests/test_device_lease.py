import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from workbench.device_lease import DeviceLease, LeaseBlocked


class DeviceLeaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.tmp) / "leases"

    def lease(self, serial="synthetic-device"):
        return DeviceLease(serial, self.root)

    def clean(self, lease):
        lease.finish(cleanup_confirmed=True, transport_quarantined=False, server_stopped=True)

    def test_clean_release_allows_next_attempt_without_identity_export(self):
        for _ in range(2):
            with self.lease() as lease:
                self.clean(lease)
        for path in self.root.iterdir():
            self.assertNotIn("synthetic-device", path.name + path.read_text())

    def test_stale_or_missing_commit_never_releases_a_prepared_lease(self):
        for prior in (False,True):
            name=str(prior)
            if prior:
                with self.lease(name) as lease:self.clean(lease)
            with self.lease(name) as lease:
                lease.finish(cleanup_confirmed=True,transport_quarantined=False,
                             server_stopped=True,defer_commit=True)
            with self.assertRaisesRegex(LeaseBlocked,'device_quarantined'):
                self.lease(name).inspect_prior_state()
            with self.assertRaisesRegex(LeaseBlocked,'device_quarantined'):
                with self.lease(name):self.fail('uncommitted state reused')

    def test_live_process_excludes_same_device_but_not_other_device(self):
        code = """
import sys
from workbench.device_lease import DeviceLease
with DeviceLease('synthetic-device', sys.argv[1]):
    print('locked', flush=True)
    sys.stdin.read()
"""
        child = subprocess.Popen([sys.executable, "-c", code, str(self.root)],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "locked")
            with self.assertRaisesRegex(LeaseBlocked, "device_busy"):
                with self.lease(): self.fail("must stop before session creation")
            with self.lease("synthetic-other") as other: self.clean(other)
            child.kill(); child.wait(timeout=5)
            with self.assertRaisesRegex(LeaseBlocked, "device_quarantined"):
                with self.lease(): self.fail("dead owner is not clean")
        finally:
            if child.poll() is None: child.kill(); child.wait(timeout=5)
            child.stdin.close(); child.stdout.close()

    def test_unconfirmed_cleanup_and_exception_persist_quarantine(self):
        for mode in ("no_finish", "unknown", "exception_after_finish"):
            lease = self.lease(mode)
            try:
                with lease:
                    if mode == "unknown":
                        lease.finish(cleanup_confirmed=True, transport_quarantined=True, server_stopped=True)
                    if mode == "exception_after_finish":
                        self.clean(lease)
                        raise RuntimeError("later_failure")
            except (LeaseBlocked, RuntimeError): pass
            with self.assertRaisesRegex(LeaseBlocked, "device_quarantined"):
                with self.lease(mode): self.fail("must preserve isolation")

    def test_corrupt_state_not_replaced(self):
        with self.lease() as lease: self.clean(lease)
        state = next(self.root.glob("*.state")); state.write_text("{")
        with self.assertRaisesRegex(LeaseBlocked, "lease_state_damaged"):
            with self.lease(): pass
        self.assertEqual(state.read_text(), "{")

    def test_finally_during_failed_work_never_publishes_clean(self):
        with self.assertRaisesRegex(RuntimeError,'work_failed'):
            with self.lease() as lease:
                try:raise RuntimeError('work_failed')
                finally:
                    self.clean(lease)
                    state=next(self.root.glob('*.state'))
                    self.assertEqual(json.loads(state.read_text()),dict(
                        schema='device-lease/1',status='active',phase='finish_with_pending_exception'))
        with self.assertRaisesRegex(LeaseBlocked,'device_quarantined'):
            with self.lease():self.fail('released an unverified attempt')

    def test_acceptance_entry_stops_before_device_work_on_busy_resource(self):
        from workbench.driver_session import owned_session
        from unittest.mock import Mock
        profile=dict(serial='synthetic-device',package='com.example.fixture',activity='.Main',system_port=8297,
            runtime={k:self.tmp for k in ('runtime','candidate','node','sdk','java')})
        with self.lease() as held:
            with patch('workbench.driver_session.verify_preinstalled_helpers'), \
                    patch('workbench.driver_session.verify_code'), patch('workbench.driver_session.verify_toolchain'), \
                    patch('workbench.driver_session.DeviceLease',side_effect=lambda serial:self.lease(serial)), \
                    patch('workbench.driver_session.ManagedAppium') as work:
                with self.assertRaisesRegex(LeaseBlocked, "device_busy"):
                    with owned_session(profile,dict(max_seconds=2,max_actions=10),Path(self.tmp),Mock()):pass
                work.assert_not_called()
            self.clean(held)

    def test_symlink_root_or_state_never_followed(self):
        target = Path(self.tmp) / "target"; target.mkdir(mode=0o700)
        self.root.symlink_to(target, target_is_directory=True)
        with self.assertRaises(OSError):
            with self.lease(): pass
        self.assertEqual(list(target.iterdir()), [])
        self.root.unlink()
        with self.lease() as lease: self.clean(lease)
        state = next(self.root.glob("*.state")); state.unlink()
        private = target / "state"; private.write_text("unchanged")
        state.symlink_to(private)
        with self.assertRaises(OSError):
            with self.lease(): pass
        self.assertEqual(private.read_text(), "unchanged")

    def test_non_private_directory_and_hardlinked_lock_blocked(self):
        self.root.mkdir(mode=0o755)
        with self.assertRaisesRegex(LeaseBlocked, "storage_not_private"):
            with self.lease(): pass
        self.root.chmod(0o700)
        with self.lease() as lease: self.clean(lease)
        os.link(next(self.root.glob("*.lock")), self.root / "alias")
        with self.assertRaisesRegex(LeaseBlocked, "storage_not_private"):
            with self.lease(): pass


if __name__ == "__main__": unittest.main()
