import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from concurrent.futures import ThreadPoolExecutor
from workbench.device_lease import DeviceLease,LeaseBlocked
from workbench.helper_admission import PACKAGES,LeaseBoundHelperVerificationAttempt


class HelperLeaseRetryTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))/'leases'
        self.lease=self.enterContext(DeviceLease('synthetic-device',self.root))
        self.expected={p:dict(version_code=1,signer_sha256='a'*64,authorization_ref='grant') for p in PACKAGES}
        self.clock=Mock(return_value=10)
        self.provider=Mock(side_effect=lambda c:dict(c,observed_at=9,expires_at=20,components=copy.deepcopy(self.expected)))

    def attempt(self,**overrides):
        args=dict(lease=self.lease,attempt_key='one',authorization_ref='grant',provider=self.provider,
                  clock=self.clock,deadline=20)
        args.update(overrides)
        args.setdefault('authority',lambda:dict(authorization_ref=args['authorization_ref'],components=copy.deepcopy(self.expected)))
        return LeaseBoundHelperVerificationAttempt(self.expected,**args)

    def test_two_objects_same_attempt_query_once(self):
        first,second=self.attempt(),self.attempt()
        self.assertTrue(first.consume())
        with self.assertRaisesRegex(LeaseBlocked,'reserved'):second.consume()
        self.provider.assert_called_once()
        files=list(self.root.glob('*.verification.*'));self.assertEqual(len(files),1)
        self.assertIn(b'"status": "reserved"',files[0].read_bytes())

    def test_concurrent_objects_query_at_most_once(self):
        attempts=[self.attempt() for _ in range(8)]
        def call(a):
            try:return a.consume()
            except LeaseBlocked:return False
        with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(call,attempts))
        self.assertEqual(sum(results),1);self.provider.assert_called_once()

    def test_unknown_provider_failure_never_redispatched(self):
        self.provider.side_effect=TimeoutError('unknown')
        with self.assertRaises(TimeoutError):self.attempt().consume()
        with self.assertRaisesRegex(LeaseBlocked,'reserved'):self.attempt().consume()
        self.provider.assert_called_once()

    def test_fsync_failure_retains_reservation_and_zero_dispatch(self):
        with patch('workbench.device_lease.os.fsync',side_effect=OSError('disk')):
            with self.assertRaises(OSError):self.attempt().consume()
        self.assertTrue(list(self.root.glob('*.verification.*')))
        with self.assertRaisesRegex(LeaseBlocked,'reserved'):self.attempt().consume()
        self.provider.assert_not_called()

    def test_durable_write_crosses_deadline_without_dispatch(self):
        self.clock.side_effect=[10,21]
        with self.assertRaisesRegex(LeaseBlocked,'deadline'):self.attempt().consume()
        self.clock.side_effect=None;self.clock.return_value=10
        with self.assertRaisesRegex(LeaseBlocked,'reserved'):self.attempt().consume()
        self.provider.assert_not_called()

    def test_changed_authorization_resource_or_new_lease_does_not_reuse_attempt(self):
        self.assertTrue(self.attempt().consume())
        self.expected[PACKAGES[0]]['version_code']=2
        with self.assertRaisesRegex(LeaseBlocked,'reserved'):self.attempt().consume()
        for identity in self.expected.values():identity['authorization_ref']='new-grant'
        with self.assertRaisesRegex(LeaseBlocked,'reserved'):self.attempt(authorization_ref='new-grant').consume()
        self.lease.finish(cleanup_confirmed=True,transport_quarantined=False,server_stopped=True)
        self.lease.release()
        with DeviceLease('synthetic-device',self.root) as other:
            with self.assertRaisesRegex(LeaseBlocked,'reserved'):
                self.attempt(lease=other,authorization_ref='new-grant').consume()
        self.provider.assert_called_once()

    def test_authority_changes_before_or_during_query_fail_closed(self):
        first=self.attempt()
        self.expected[PACKAGES[0]]['version_code']=2
        with self.assertRaisesRegex(ValueError,'authority_changed'):first.consume()
        self.provider.assert_not_called()
        def query(context):
            observed=dict(context,observed_at=9,expires_at=20,components=copy.deepcopy(self.expected))
            self.expected[PACKAGES[0]]['version_code']=3
            return observed
        self.provider.side_effect=query
        with self.assertRaisesRegex(ValueError,'authority_changed'):self.attempt(attempt_key='two').consume()
        self.provider.assert_called_once()
        with self.assertRaisesRegex(LeaseBlocked,'reserved'):self.attempt(attempt_key='two').consume()
