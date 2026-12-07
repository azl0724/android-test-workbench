"""Offline helper ownership and end-state checks; optional pinned Node integration."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from contextlib import ExitStack
from unittest.mock import MagicMock, Mock, patch

from helper_terminal_fixture import owned_end
from workbench.device_lease import DeviceLease
from workbench.driver_runtime import verify_code
from workbench.driver_session import owned_session
from workbench.helper_terminal import terminal_confirmed, trusted_receipt


class HelperTerminalTests(unittest.TestCase):
    def test_only_complete_bound_observation_is_evidence(self):
        r=owned_end(Mock(),Mock(),'/session/synthetic')
        ctx=dict(owner='fixture-lease',endpoint='fixture-endpoint',session='/session/synthetic')
        self.assertTrue(terminal_confirmed(r,**ctx))
        self.assertFalse(terminal_confirmed(trusted_receipt(None,None,None),**ctx))
        for k in ctx:
            self.assertFalse(terminal_confirmed(r,**dict(ctx,**{k:'different'})))
        for i in range(len(r['events'])):
            self.assertFalse(terminal_confirmed(dict(r,events=r['events'][:i]+r['events'][i+1:]),**ctx))

    def exercise(self,scenario,node_paths=None):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root=Path(tmp)
            profile=dict(serial='SYNTHETIC',package='com.example.fixture',activity='.MainActivity',
                         system_port=8299,runtime={k:tmp for k in ('runtime','candidate','node','sdk','java')})
            lease=DeviceLease(profile['serial'],root/'leases')
            runtime=MagicMock(url='fixture-endpoint');runtime.process.poll.return_value=0
            http=Mock(quarantined=False,may_have_sent=True)
            receipt={}
            def request(method,url,*args,**kw):
                if method=='POST':
                    if node_paths:
                        node, candidate=node_paths
                        proc=subprocess.run([node, str(Path(__file__).with_name('driver_helper_io.mjs')),
                            candidate,json.dumps(args[0]['capabilities']['alwaysMatch']),lease.verification_key,
                            runtime.url,scenario],capture_output=True,text=True,timeout=20,check=True)
                        raw,=[s for s in proc.stdout.splitlines() if s.startswith('HOST_RECEIPT ')]
                        receipt.update(json.loads(raw.partition(' ')[2]))
                        if receipt['firstError']: raise ValueError(receipt['firstError'])
                        return {'value':{'sessionId':receipt['outerId']}}
                    return {'value':{'sessionId':'synthetic'}}
                self.assertEqual(method,'DELETE')
                return {'value':None}  # Same outer success even when the peer failed.
            http.request.side_effect=request
            for target, replacement in [('ManagedAppium',runtime),('DeviceLease',lease),('DeadlineHTTP',http),
                    ('verify_preinstalled_helpers',None),('verify_code',None),('verify_toolchain',None),
                    ('record_final',None),('trusted_receipt',receipt)]:
                stack.enter_context(patch('workbench.driver_session.'+target,return_value=replacement))
            error=None
            try:
                with owned_session(profile,dict(max_seconds=25,max_actions=10),root,Mock()):
                    if scenario=='delete-failed': raise ValueError('first_work_error')
            except ValueError as exc:
                error=exc
            state=json.loads(next((root/'leases').glob('*.state')).read_text())
            self.assertEqual(state['status'],'clean' if scenario=='normal' else 'active')
            if scenario=='normal':
                self.assertIsNone(error)
            else:
                self.assertIsNotNone(error)
                self.assertTrue(error.driver_cleanup_status['quarantined'])
                if scenario=='delete-failed':
                    self.assertEqual(str(error),'first_work_error')
                    self.assertEqual(error.driver_cleanup_errors[0]['phase'],'helper_terminal')
                if scenario=='partial-start':self.assertEqual(str(error),'fixture_partial_start')
                if scenario=='foreign-helper':self.assertEqual(str(error),'fixture_foreign_helper')

    def test_outer_success_without_observer_never_releases(self):
        self.exercise('delete-failed')

    @unittest.skipUnless(os.getenv('WB_HOST_DRIVER_CANDIDATE'),'pinned host candidate not supplied')
    def test_real_driver_core_and_durable_lease(self):
        candidate=os.environ['WB_HOST_DRIVER_CANDIDATE']
        node=shutil.which('node')
        verify_code(os.environ['WB_HOST_DRIVER_RUNTIME'],candidate,node)
        for name in ('normal','delete-failed','partial-start','missing-end','foreign-helper'):
            with self.subTest(name=name):self.exercise(name,(node,candidate))
