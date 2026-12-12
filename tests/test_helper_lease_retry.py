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

    def test_zero_build_authority_must_be_typed_at_each_read(self):
        self.expected[PACKAGES[1]].update(version_code=0,
            signer_sha256='a40da80a59d170caa950cf15c18c454d47a39b26989d8b640ecd745ba71bf5dc',
            installed_apk_sha256s=['f18ce4e6fc9ca7606875bca4f9739b2e1d3f0bf3544c432e071ff2d24f43ed31'])
        good=dict(authorization_ref='grant',components=self.expected)
        for index,value in enumerate((False,0.0)):
            for phase in (0,1):
                with self.subTest(value=value,phase=phase):
                    replies=[copy.deepcopy(good),copy.deepcopy(good)]
                    replies[phase]['components'][PACKAGES[1]]['version_code']=value
                    key=f'bad-{index}-{phase}'
                    self.provider.reset_mock()
                    with self.assertRaisesRegex(ValueError,'authority_changed'):
                        self.attempt(attempt_key=key,authority=Mock(side_effect=replies)).consume()
                    with self.assertRaises(LeaseBlocked):self.attempt(attempt_key=key).consume()
                    self.assertEqual(self.provider.call_count,phase)
        self.provider.reset_mock()
        reads=Mock(side_effect=[copy.deepcopy(good),copy.deepcopy(good)])
        self.assertTrue(self.attempt(authority=reads).consume())
        self.assertEqual(reads.call_count,2)
        self.provider.assert_called_once()

    def deadline_scenario(self, first_return, final_return, deadline, expires, error, calls,
                          provider_return=None):
        """Authority I/O advances time, independently of provider observation TTL."""
        reads=[]
        def authority():
            reads.append(len(reads)+1)
            self.clock.return_value=first_return if len(reads)==1 else final_return
            return dict(authorization_ref='grant',components=copy.deepcopy(self.expected))
        def query(context):
            if provider_return is not None:self.clock.return_value=provider_return
            return dict(context,observed_at=9,expires_at=expires,
                        components=copy.deepcopy(self.expected))
        self.provider.side_effect=query
        attempt=self.attempt(authority=authority,deadline=deadline)
        if error:
            with self.assertRaisesRegex(ValueError,error):attempt.consume()
        else:
            self.assertTrue(attempt.consume())
        self.assertEqual(self.provider.call_count,calls)
        self.assertEqual(len(reads),1 if calls==0 else 2)
        reservation=list(self.root.glob('*.verification.*'))
        self.assertEqual(len(reservation),1)
        before=reservation[0].read_bytes()
        self.assertIn(b'"status": "reserved"',before)
        # Reset the test clock to isolate durable retry denial from time denial.
        self.clock.return_value=10
        with self.assertRaisesRegex(LeaseBlocked,'reserved'):attempt.consume()
        with self.assertRaisesRegex(LeaseBlocked,'reserved'):
            self.attempt(authority=authority,deadline=deadline).consume()
        self.assertEqual(reservation[0].read_bytes(),before)
        self.assertEqual(self.provider.call_count,calls)

    def test_first_authority_crosses_attempt_deadline_zero_provider(self):
        self.deadline_scenario(21,21,20,30,'verification_deadline',0)

    def test_final_authority_crosses_attempt_deadline_one_provider(self):
        self.deadline_scenario(10,21,20,30,'verification_deadline',1)

    def test_provider_returns_after_attempt_deadline_one_provider(self):
        self.deadline_scenario(10,21,20,30,'verification_deadline',1,provider_return=21)

    def test_final_authority_crosses_observation_expiry(self):
        self.deadline_scenario(10,16,40,15,'helper_observation_expired',1)

    def test_final_authority_before_deadline_and_expiry_succeeds_once(self):
        self.deadline_scenario(10,19,20,30,None,1)

    def test_exact_attempt_deadline_is_closed(self):
        self.deadline_scenario(10,20,20,30,'verification_deadline',1)

    def test_exact_observation_expiry_is_closed(self):
        self.deadline_scenario(10,15,40,15,'helper_observation_expired',1)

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
