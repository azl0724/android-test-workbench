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
    def test_retained_scope_witness_continuity_and_release(self):
        token,peer=socket.socketpair();self.addCleanup(token.close);self.addCleanup(peer.close)
        events=[]; invalid=[]; lease=object()
        def live():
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
        with patch.object(rr,'retained_selection',selection):
            sources=Mock(phase=bind,exchange=lambda op,fields,end: fields if op=='terminal' else live())
            binding_end=time.monotonic()+10
            with rr._selected_scope('fixture',lease,sources,live,binding_end) as (check,terminal):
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
