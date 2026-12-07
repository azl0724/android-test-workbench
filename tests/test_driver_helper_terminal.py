"""Offline helper ownership and end-state checks; optional pinned Node integration."""
import json
import os
from queue import Queue
from threading import Thread
import secrets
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
        ctx=dict(owner='fixture-lease',endpoint='fixture-endpoint',session='/session/synthetic',
                 exchange=('/session/synthetic','a'*32,'http-2',200))
        self.assertTrue(terminal_confirmed(r,**ctx))
        self.assertFalse(terminal_confirmed(trusted_receipt(None,None,None),**ctx))
        for k in ctx:
            self.assertFalse(terminal_confirmed(r,**dict(ctx,**{k:'different'})))
        for i in range(len(r['events'])):
            self.assertFalse(terminal_confirmed(dict(r,events=r['events'][:i]+r['events'][i+1:]),**ctx))
        pre=r['events'][:4]
        for perm in ([0,1,3,2],[1,3,0,2],[1,0,2,3]):
            self.assertTrue(terminal_confirmed(dict(r,events=[pre[i] for i in perm]+r['events'][4:]),**ctx))
        for bad in ([pre[0],pre[0],*pre[2:]], [pre[2],pre[1],pre[0],pre[3]],
                    [*pre[:3],pre[2]], [*pre[:3],pre[3][:2]+['other-lease']]):
            self.assertFalse(terminal_confirmed(dict(r,events=bad+r['events'][4:]),**ctx))
        tail=r['events'][-4:]
        for perm in ([1,0,3,2],[1,3,0,2]):
            self.assertTrue(terminal_confirmed(dict(r,events=r['events'][:-4]+[tail[i] for i in perm]),**ctx))
        for bad in ([tail[0],tail[0],*tail[2:]], [*tail[:3],['terminal_idle',tail[3][1],'foreign']],
                    [tail[2],tail[0],tail[1],tail[3]]):
            self.assertFalse(terminal_confirmed(dict(r,events=r['events'][:-4]+bad),**ctx))

    def exercise(self,scenario,node_paths=None):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root=Path(tmp)
            profile=dict(serial='SYNTHETIC',package='com.example.fixture',activity='.MainActivity',
                         system_port=8299,runtime={k:tmp for k in ('runtime','candidate','node','sdk','java')})
            lease=DeviceLease(profile['serial'],root/'leases')
            runtime=MagicMock(url='fixture-endpoint');runtime.process.poll.return_value=0
            http=Mock(quarantined=False,may_have_sent=True)
            receipt={}
            proc=None
            messages=Queue()
            def collect(stream):
                try:
                    for line in stream:
                        if line.startswith('HOST_'):messages.put(line)
                finally:messages.put(None)
            def message():
                line=messages.get(timeout=10)
                self.assertIsNotNone(line,'missing helper transcript')
                kind,raw=line.split(' ',1)
                return kind,json.loads(raw)
            def request(method,url,*args,**kw):
                nonlocal proc
                if method=='POST':
                    if node_paths:
                        node, candidate=node_paths
                        proc=subprocess.Popen([node, str(Path(__file__).with_name('driver_helper_io.mjs')),
                            candidate,json.dumps(args[0]['capabilities']['alwaysMatch']),lease.verification_key,
                            runtime.url,scenario],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,text=True)
                        stack.enter_context(proc)
                        stack.callback(lambda:proc.kill() if proc.poll() is None else None)
                        Thread(target=collect,args=(proc.stdout,),daemon=True).start()
                        kind, payload=message()
                        if kind=='HOST_CREATED':return {'value':{'sessionId':payload}}
                        receipt.update(payload)
                        if receipt['firstError']: raise ValueError(receipt['firstError'])
                        return {'value':{'sessionId':receipt['outerId']}}
                    return {'value':{'sessionId':'synthetic'}}
                self.assertEqual(method,'DELETE')
                nonce=secrets.token_hex(16)
                if proc is not None and not receipt:
                    proc.stdin.write(json.dumps(dict(route=url,nonce=nonce))+'\n');proc.stdin.flush()
                    kind,payload=message();self.assertEqual(kind,'HOST_RECEIPT');receipt.update(payload)
                    self.assertEqual(proc.wait(timeout=5),0)
                http.cleanup_exchange=(url,nonce,'http-2',200)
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
            healthy=scenario in ('normal','reverse')
            if healthy:
                order=[e[1] for e in receipt['events'] if e[0]=='preflight_stop_idle']
                names=['io.appium.uiautomator2.server','io.appium.uiautomator2.server.test']
                self.assertEqual(order,names if scenario=='normal' else names[::-1])
            self.assertEqual(state['status'],'clean' if healthy else 'active')
            if healthy:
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
        for name in ('normal','reverse','early','delete-failed','partial-start','missing-end','foreign-helper'):
            with self.subTest(name=name):self.exercise(name,(node,candidate))
