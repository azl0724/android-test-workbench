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

    def test_component_publication_and_cleanup_have_no_mutable_path_operation(self):
        with self.lease:pass
        state=next(self.locks.glob('*.state'));before=state.read_bytes()
        other=self.locks/'other'
        other.write_bytes(b'external fixture')
        identity=other.stat()
        held=self.locks/'held'
        original_write=os.write
        def swap_on_terminal(fd,data):
            if json.loads(data)['event']=='candidate':
                named,=self.locks.glob('*.reconcile.*')
                os.rename(named,held)
                os.rename(other,named)
            return original_write(fd,data)
        def publish(serial,resource,stable,save,*,stage):
            journal,=self.locks.glob('*.reconcile.*')
            intent=json.loads(journal.read_bytes())
            self.assertEqual(intent['send_phase'],'possibly_sent')
            value={'status':'observed','send_phase':'confirmed','fields':{'launcher_component':'fixture'}}
            from workbench.component_commit import _InvalidPublication
            try:save(value,lambda:None)
            except _InvalidPublication as exc:
                raise exc.__cause__
            return value
        with patch('workbench.component_commit.observe_and_publish',publish), \
                patch('workbench.component_journal.os.write',swap_on_terminal), \
                patch('workbench.lease_recovery.os.link',side_effect=AssertionError('unexpected link')), \
                patch('workbench.lease_recovery.os.unlink',side_effect=AssertionError('unexpected unlink')):
            result=inspect_quarantine(self.lease,component_serial='fixture-A')
            self.assertEqual(result.outcome['status'],'unconfirmed')
            self.assertNotIn('component',json.loads(result.receipt))
        replacement,=self.locks.glob('*.reconcile.*')
        self.assertTrue(os.path.samestat(identity,replacement.stat()))
        self.assertEqual(replacement.read_bytes(),b'external fixture')
        own=[json.loads(line) for line in held.read_bytes().splitlines()]
        self.assertEqual(own[0]['inode'],[held.stat().st_dev,held.stat().st_ino])
        self.assertEqual([e['event'] for e in own],['intent','received','candidate'])
        self.assertEqual(state.read_bytes(),before)

    def test_collision_preserves_existing_evidence_before_dispatch(self):
        with self.lease:pass
        p=self.locks/(self.lease.key+'.reconcile.'+'a'*24)
        p.write_bytes(b'previous evidence')
        with patch('workbench.lease_recovery.secrets.token_hex',return_value='a'*24), \
                patch('workbench.component_commit.observe_and_publish') as dispatch:
            with self.assertRaises(FileExistsError):
                inspect_quarantine(self.lease,component_serial='fixture-A')
            dispatch.assert_not_called()
        self.assertEqual(p.read_bytes(),b'previous evidence')

    def test_intent_sync_failure_never_dispatches(self):
        with self.lease:pass
        with patch('workbench.component_journal.os.fsync',side_effect=OSError('fixture sync error')), \
                patch('workbench.component_commit.observe_and_publish') as dispatch:
            with self.assertRaisesRegex(OSError,'fixture sync error'):
                inspect_quarantine(self.lease,component_serial='fixture-A')
            dispatch.assert_not_called()
        p,=self.locks.glob('*.reconcile.*')
        intent=json.loads(p.read_bytes())
        self.assertEqual((intent['event'],intent['send_phase']),('intent','possibly_sent'))

    def test_short_terminal_write_keeps_intent_and_never_replays(self):
        with self.lease:pass
        write=os.write
        def short(fd,data):
            return write(fd,data[:1]) if json.loads(data)['event']=='candidate' else write(fd,data)
        def publish(serial,resource,stable,save,*,stage):
            save({'status':'observed','send_phase':'confirmed','fields':{'launcher_component':'com.pengyou.cloneapp/.Main'}},lambda:None)
        with patch('workbench.component_journal.os.write',short), \
                patch('workbench.component_commit.observe_and_publish',side_effect=publish) as dispatch:
            result=inspect_quarantine(self.lease,component_serial='fixture-A')
            self.assertEqual(result.outcome['send_phase'],'committed_unconfirmed')
            self.assertNotIn('component',json.loads(result.receipt))
            dispatch.assert_called_once()
        p,=self.locks.glob('*.reconcile.*')
        complete,partial=p.read_bytes().rsplit(b'\n',1)
        self.assertEqual(partial,b'{')
        self.assertEqual([json.loads(line)['event'] for line in complete.splitlines()],['intent','received'])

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
