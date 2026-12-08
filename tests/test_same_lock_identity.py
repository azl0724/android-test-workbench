from contextlib import contextmanager
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench.device_lease import DeviceLease,LeaseBlocked
from workbench.identity_observation import ReadBinding
from workbench.lease_recovery import inspect_quarantine
from workbench.reader_config import PACKAGE


class SameLockIdentityTests(unittest.TestCase):
    def scenario(self, fault):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))/'locks'
        self.lease=DeviceLease('fixture',root)
        with self.lease:pass
        state=next(root.glob('*.state'))
        before=(state.stat().st_ino,state.stat().st_mtime_ns,state.read_bytes())
        events=[]
        def locked():
            with self.assertRaisesRegex(LeaseBlocked,'device_busy'):
                with DeviceLease('fixture',root): self.fail('recovery lock lost')
        case=self
        class Channel:
            def binding(self):
                locked();events.append('binding')
                if fault=='source':return replace(self.b,resource='b'*64)
                if fault=='revoked' and 'read' in events:return replace(self.b,service_generation='c'*64)
                return self.b
            def read_fixed_identity(self,binding,deadline):
                locked();events.append('read')
                case.assertEqual(binding,self.b)
                if fault=='permission':raise PermissionError('do not publish this message')
                return dict(package=PACKAGE,activity='.Main',launcher_label='Fixture',
                            version_code=4,version_name='test')
        class Provider:
            @contextmanager
            def open_fixed_identity(self,key,nonce,package,deadline):
                locked();events.append('open')
                case.assertEqual(package,PACKAGE)
                c=Channel();c.b=ReadBinding(key,nonce,'a'*64,123,0)
                try:yield c
                finally:locked();events.append('close')
        with patch('workbench.recovery_identity._installed_dispatcher',
                   return_value=None if fault=='absent' else Provider()), \
                patch('workbench.lease_recovery.host_reader_snapshot',return_value={}), \
                patch('workbench.lease_recovery.automation_listener_snapshot',return_value='unsupported'):
            reason=inspect_quarantine(self.lease,read_installed_identity=True)
        report=json.loads(next(root.glob('*.reconcile.*')).read_text())
        sample=report['current']['installed_identity']
        self.assertEqual(report['decision'],'quarantine_retained')
        self.assertEqual(before,(state.stat().st_ino,state.stat().st_mtime_ns,state.read_bytes()))
        self.assertNotIn('do not publish',str(report))
        if fault is None:
            self.assertEqual(events,['open','binding','binding','read','binding','close'])
            self.assertEqual(sample['fields']['version_code'],4)
            self.assertEqual(reason,'current_handoff_baseline_unverified')
        else:
            self.assertNotIn('fields',sample)
            self.assertEqual(reason,{'source':'identity_handoff_mismatch','revoked':'identity_binding_changed',
                'permission':'identity_reader_unconfirmed','absent':'identity_dispatcher_unavailable'}[fault])
            self.assertEqual(events.count('read'),int(fault in ('permission','revoked')))
        with self.assertRaisesRegex(LeaseBlocked,'device_quarantined'):
            with DeviceLease('fixture',root): self.fail()

    def test_recovery_lock_order_and_failures(self):
        for fault in (None,'absent','source','revoked','permission'):
            with self.subTest(fault=fault):self.scenario(fault)
