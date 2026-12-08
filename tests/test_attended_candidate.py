import hashlib
import time
import unittest
from dataclasses import FrozenInstanceError,replace
from unittest.mock import Mock,patch

from workbench.attended_identity import _Prepared
from workbench.identity_observation import ReadBinding
from workbench.reader_config import PACKAGE
from workbench.recovery_identity import identity_snapshot


class AttendedCandidateTests(unittest.TestCase):
    def setUp(self):
        resource=hashlib.sha256(b'fixture').hexdigest()
        self.b=ReadBinding(resource,'a'*64,'b'*64,13,0)
        self.channel=Mock()
        self.channel.binding.return_value=self.b
        self.channel.read_fixed_identity.return_value=dict(package=PACKAGE,activity='.Main',
            launcher_label='Fixture',version_code=1,version_name='one')
        self.deadline=time.monotonic()+2

    def ticket(self, **kwargs):
        return _Prepared('fixture',self.b,self.channel,Mock(),kwargs.get('deadline',self.deadline))

    def test_post_auth_consumer_once_and_immutable(self):
        op=self.ticket()
        with self.assertRaises(FrozenInstanceError):op.serial='another'
        self.assertEqual(op._consume()['version_code'],1)
        with self.assertRaisesRegex(ValueError,'already_consumed'):op._consume()
        self.assertEqual(self.channel.read_fixed_identity.call_args.args[:2],(self.b,self.deadline))

    def test_expired_or_replaced_before_send(self):
        with self.assertRaisesRegex(ValueError,'deadline'):self.ticket(deadline=time.monotonic()-1)._consume()
        for field,value in [('transport',14),('user',10),('service_generation','e'*64),
                            ('recovery_generation','f'*64)]:
            self.channel.binding.return_value=replace(self.b,**{field:value})
            with self.assertRaisesRegex(ValueError,'binding_changed'):self.ticket()._consume()
        self.channel.read_fixed_identity.assert_not_called()

    def test_no_channel_means_no_auth_ui(self):
        with patch('workbench.attended_identity.attend') as ui,patch('workbench._mac_attended',None,create=True):
            status=identity_snapshot(self.b.resource,self.b.recovery_generation,Mock(),attended_serial='fixture')
            self.assertEqual(status['reason'],'attended_native_reader_unavailable')
            ui.assert_not_called()

    def test_cancel_closes_ticket_without_read(self):
        from workbench.attended_identity import attend
        def cancel(op):
            self.held=op
            raise ValueError('attended_not_authorized')
        with patch('workbench._mac_attended',Mock(perform=cancel),create=True):
            with self.assertRaisesRegex(ValueError,'not_authorized'):
                attend('fixture',self.b,self.channel,Mock(),self.deadline)
        self.channel.read_fixed_identity.assert_not_called()
        with self.assertRaisesRegex(ValueError,'already_consumed'):self.held._consume()

    def test_attended_branch_retains_original_flock_through_consume_and_close(self):
        import tempfile
        from pathlib import Path
        from contextlib import contextmanager
        from workbench.device_lease import DeviceLease,LeaseBlocked
        from workbench.lease_recovery import inspect_quarantine
        temp=self.enterContext(tempfile.TemporaryDirectory())
        locks=Path(temp)/'leases'; lease=DeviceLease('fixture',locks)
        with lease:pass
        original=next(locks.glob('*.state')).read_bytes()
        events=[]
        def held(phase):
            with self.assertRaisesRegex(LeaseBlocked,'device_busy'):
                with DeviceLease('fixture',locks):self.fail('lock lost')
            events.append(phase)
        @contextmanager
        def open_channel(resource,generation,pkg,deadline):
            held('open')
            self.channel.binding.return_value=replace(self.b,recovery_generation=generation)
            try:yield self.channel
            finally:held('close')
        def synthetic_user(op):
            held('test-approval');return op._consume()
        def read(binding,deadline,final_check):
            final_check()
            held('send')
            return dict(package=PACKAGE,activity='.Main',launcher_label='Fixture',
                        version_code=1,version_name='one')
        self.channel.read_fixed_identity.side_effect=read
        with patch('workbench.recovery_identity._installed_dispatcher',return_value=Mock(open_fixed_identity=open_channel)), \
                patch('workbench._mac_attended',Mock(perform=synthetic_user),create=True), \
                patch('workbench.lease_recovery.host_reader_snapshot',return_value={}), \
                patch('workbench.lease_recovery.automation_listener_snapshot',return_value='unsupported'):
            self.assertEqual(inspect_quarantine(lease,attended_serial='fixture'),'current_handoff_baseline_unverified')
        self.assertEqual(events,['open','test-approval','send','close'])
        self.assertEqual(next(locks.glob('*.state')).read_bytes(),original)
