import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from workbench.device_lease import DeviceLease,LeaseBlocked
from workbench.lease_recovery import inspect_quarantine
from workbench.reader_config import SCOPE


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.locks=self.root/'.local/state/android-test-workbench/device-leases'
        self.lease=DeviceLease('fixture-A',self.locks)

    def test_busy_wrong_resource_and_missing_evidence(self):
        with self.lease:
            with self.assertRaisesRegex(LeaseBlocked,'device_busy'):
                inspect_quarantine(self.lease)
        with self.assertRaises(FileNotFoundError):
            inspect_quarantine(DeviceLease('fixture-B',self.locks))
        state=next(self.locks.glob('*.state'))
        before=state.read_bytes();inode=state.stat().st_ino
        config=self.root/'config'
        config.write_text(json.dumps(dict(SCOPE,serial='fixture-A',sdk=str(self.root))))
        config.chmod(0o600)
        r=subprocess.run([sys.executable,'-m','workbench','inspect-quarantine','--guest-read-config',str(config)],
                         capture_output=True,text=True,env=dict(os.environ,HOME=str(self.root)))
        self.assertEqual(r.returncode,2)
        self.assertIn('current_handoff_baseline_unverified',r.stderr)
        self.assertNotIn('fixture-A',r.stderr+r.stdout)
        record=json.loads(next(self.locks.glob('*.reconcile.*')).read_text())
        self.assertEqual(base64.b64decode(record['original_b64']),before)
        self.assertEqual(record['decision'],'quarantine_retained')
        self.assertEqual(record['historical_writer'],'unknown')
        self.assertEqual(record['current']['workbench_flock'],'exclusion_confirmed')
        self.assertEqual(record['current']['transport_forwards'],'unobserved')
        self.assertEqual((state.read_bytes(),state.stat().st_ino),(before,inode))
        with self.assertRaisesRegex(LeaseBlocked,'device_quarantined'):
            with self.lease:self.fail()

    def test_same_bytes_replaced_during_snapshot(self):
        with self.lease:pass
        state=next(self.locks.glob('*.state'));orig=os.pread
        def replace(fd,size,pos):
            result=orig(fd,size,pos)
            if not hasattr(replace,'done'):
                replace.done=True
                other=self.locks/'replace';other.write_bytes(result);os.replace(other,state)
            return result
        with patch('workbench.lease_recovery.os.pread',side_effect=replace):
            with self.assertRaisesRegex(LeaseBlocked,'generation_changed'):
                inspect_quarantine(self.lease)
        self.assertFalse(list(self.locks.glob('*.reconcile.*')))

    def test_foreign_replacement_is_neither_published_nor_unlinked(self):
        with self.lease:pass
        state=next(self.locks.glob('*.state'));before=state.read_bytes()
        other=self.locks/'other'
        other.write_bytes(b'external fixture')
        identity=other.stat()
        def publish(serial,resource,stable,save):
            def replace():
                tmp,=self.locks.glob('*.reconcile.*.tmp')
                os.replace(other,tmp)
            save({'status':'observed'},replace)
        with patch('workbench.component_commit.observe_and_publish',publish):
            with self.assertRaisesRegex(LeaseBlocked,'generation_changed'):
                inspect_quarantine(self.lease,component_serial='fixture-A')
        remaining,=self.locks.glob('*.reconcile.*')
        self.assertTrue(remaining.name.endswith('.tmp'))
        self.assertTrue(os.path.samestat(identity,remaining.stat()))
        self.assertEqual(remaining.read_bytes(),b'external fixture')
        self.assertEqual(state.read_bytes(),before)

    def test_observer_executes_under_the_original_exclusive_lock(self):
        with self.lease:pass
        def observe():
            with self.assertRaisesRegex(LeaseBlocked,'device_busy'):
                with DeviceLease('fixture-A',self.locks):self.fail()
            return {'listener':'unreadable','image':'not_verified'}
        with patch('workbench.lease_recovery.host_reader_snapshot',side_effect=observe) as observer:
            self.assertEqual(inspect_quarantine(self.lease),'current_handoff_baseline_unverified')
            observer.assert_called_once()
        report=json.loads(next(self.locks.glob('*.reconcile.*')).read_text())
        self.assertEqual(report['current']['host_reader']['listener'],'unreadable')
        self.assertEqual(report['decision'],'quarantine_retained')

    def test_default_endpoint_is_sampled_under_lock_never_confers_session_ownership(self):
        with self.lease:pass
        for visibility in ('loopback_visible','not_visible','unreadable'):
            def sample():
                with self.assertRaisesRegex(LeaseBlocked,'device_busy'):
                    with DeviceLease('fixture-A',self.locks):self.fail()
                return visibility
            before=set(self.locks.glob('*.reconcile.*'))
            with patch('workbench.lease_recovery.automation_listener_snapshot',side_effect=sample), \
                    patch('workbench.lease_recovery.host_reader_snapshot',return_value={}):
                inspect_quarantine(self.lease)
            path,=set(self.locks.glob('*.reconcile.*'))-before
            report=json.loads(path.read_text())
            self.assertEqual(report['current']['default_ipv4_automation_listener'],visibility)
            self.assertEqual(report['current']['appium_sessions'],'unobserved')
            self.assertEqual(report['current']['helper_owners'],'unobserved')
            self.assertEqual(report['decision'],'quarantine_retained')
