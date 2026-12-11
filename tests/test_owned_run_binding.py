"""Host plumbing only: no LA approval, guest service or real device session."""
from contextlib import contextmanager
import json
import os
import socket
import time
import unittest
from unittest.mock import Mock,patch
from workbench import run_resource as rr


class OwnedBindingTests(unittest.TestCase):
    def test_no_generation_exits_before_runtime_and_unbinds(self):
        from pathlib import Path
        import tempfile
        from workbench.device_lease import DeviceLease
        token,peer=socket.socketpair()
        self.addCleanup(token.close)
        self.addCleanup(peer.close)
        phases=[]
        @contextmanager
        def selection(*args):
            yield token,dict(reply='OKAY',transport_id=7),lambda limit=None:None,lambda:None
        @contextmanager
        def bind(begin,fields,finish,end):
            phases.append(begin)
            try:yield
            finally:phases.append(finish)
        with tempfile.TemporaryDirectory() as root, DeviceLease('fixture',Path(root)) as lease:
            with patch.object(rr,'retained_selection',selection), patch('workbench.run_helper_builds._open_peer') as opened:
                with self.assertRaisesRegex(ValueError,'guest_service_owner_generation_unavailable'):
                    with rr._selected_scope('fixture',lease,Mock(phase=bind),lambda:None,time.monotonic()+5):
                        self.fail('unverified session admitted')
                self.assertEqual(phases,['bind','unbind'])
                opened.assert_not_called()
                peer.setblocking(False)
                with self.assertRaises(BlockingIOError):peer.recv(1)

    def test_retained_scope_witness_continuity_and_release(self):
        token,peer=socket.socketpair();self.addCleanup(token.close);self.addCleanup(peer.close)
        from workbench.device_lease import DeviceLease
        import tempfile
        events=[]; invalid=[]
        lease=self.enterContext(DeviceLease('fixture',self.enterContext(tempfile.TemporaryDirectory())))
        def live(limit=None):
            if invalid:raise ValueError('changed')
        @contextmanager
        def selection(*args):
            events.append('open')
            try:yield token,dict(reply='OKAY',transport_id=7),live,live
            finally:events.append('close')
        @contextmanager
        def bind(begin,fields,finish,end):
            self.assertEqual((begin,fields['transport'],finish),('bind',7,'unbind'))
            events.append('bind')
            try:yield
            finally:events.append('unbind')
        with patch.object(rr,'retained_selection',selection), patch.object(rr,'observe_builds') as builds:
            sources=Mock(phase=bind,exchange=lambda op,fields,end: fields if op=='terminal' else live())
            binding_end=time.monotonic()+10
            builds.return_value.deadline=binding_end
            with rr._selected_scope('fixture',lease,sources,live,binding_end) as (check,terminal):
                builds.assert_called_once_with('fixture',lease,token,7,check,binding_end)
                self.assertEqual(check(binding_end+10),binding_end)
                self.assertEqual(events,['open','bind'])
                self.assertEqual(terminal(Mock(url='endpoint'),'fixture','exchange'),
                                 dict(endpoint='endpoint',session='fixture',exchange='exchange'))
                invalid.append(1)
                with self.assertRaisesRegex(ValueError,'changed'):check()
                invalid.clear();peer.close()
                with self.assertRaisesRegex(ValueError,'selection_changed'):check()
            with self.assertRaisesRegex(ValueError,'released'):check()
            with self.assertRaisesRegex(ValueError,'released'):terminal('runtime','fixture','exchange')
            self.assertEqual(events,['open','bind','unbind','close'])

    def test_measurement_rechecked_after_last_provider_round_trip(self):
        import tempfile
        from workbench.device_lease import DeviceLease
        from workbench.guest_baseline import ServiceGeneration
        from workbench.run_helper_builds import Measurement, _BUILDS
        for stage in ('during_handoff','after_handoff','expired'):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as root, DeviceLease('fixture',root) as lease:
                token,peer=socket.socketpair()
                generation=ServiceGeneration()
                @contextmanager
                def selection(*args):
                    yield token,dict(reply='OKAY',transport_id=7),lambda limit=None:None,lambda:None
                @contextmanager
                def bind(*args):
                    yield
                def exchange(*args):
                    if observed.called and stage=='during_handoff':
                        generation.revoke()
                end=time.monotonic()+5
                m=Measurement(_BUILDS,generation,0 if stage=='expired' else end)
                with token,peer,patch.object(rr,'retained_selection',selection),patch.object(
                        rr,'observe_builds',return_value=m) as observed:
                    with self.assertRaisesRegex(ValueError,'service_changed|deadline'):
                        with rr._selected_scope('fixture',lease,Mock(phase=bind,exchange=exchange),
                                                lambda:None,end) as (check,_):
                            self.assertEqual(stage,'after_handoff')
                            check()
                            generation.revoke()
                            check()

    def test_private_watch_pins_generation_and_never_consumes_selection(self):
        import tempfile
        from workbench.device_lease import DeviceLease
        for fault in ('data','eof','lease','inode','deadline'):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as root, DeviceLease('fixture',root) as lease:
                selected, peer=socket.socketpair()
                end=time.monotonic()+5
                with selected, peer, rr.watch_selection(lease,selected,17,end) as check:
                    check(end)
                    if fault=='data':
                        peer.sendall(b'x')
                    elif fault=='eof':
                        peer.close()
                    elif fault=='lease':
                        lease.verification_key='changed'
                    elif fault=='inode':
                        os.rename(lease.directory/(lease.key+'.lock'),lease.directory/'old')
                        (lease.directory/(lease.key+'.lock')).touch(mode=0o600)
                    with self.assertRaises((ValueError,OSError)):
                        check(0 if fault=='deadline' else end)
                    if fault=='data':
                        selected.settimeout(1)
                        self.assertEqual(selected.recv(1),b'x')
                    with self.assertRaises((ValueError,OSError)):check(end)

    def test_normal_run_missing_production_verifier_precedes_lock_prompt_or_start(self):
        from test_driver_entry import EntryTests
        from workbench.cli import main
        e=EntryTests();e.setUp()
        try:
            e.package='com.pengyou.cloneapp';e.profile['package']=e.task['package']=e.package;e.write()
            with patch.dict(os.environ,HOME=str(e.root)),patch('workbench.driver_session.verify_code'),patch(
                    'workbench.driver_session.verify_toolchain'),patch('workbench.driver_session.ManagedAppium') as runtime,patch(
                    'workbench.driver_session.DeviceLease') as acquire,patch.object(rr,'bound_run') as prompt:
                code=main(['run','--package',e.package,'--device-profile',str(e.p),'--task-config',str(e.t),
                           '--output',str(e.root/'out')])
                self.assertEqual(code,2)
                r=json.loads(next((e.root/'out').glob('*/report.json')).read_bytes())
                self.assertEqual(r['errors'],['helper_live_verifier_unavailable: no session created'])
                for activity in (prompt,acquire,runtime):activity.assert_not_called()
        finally:e.doCleanups()
