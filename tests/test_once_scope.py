"""Scope-only host checks. No runtime, key, issuance or device operations."""
from contextlib import ExitStack
from copy import deepcopy
import json
import os
import time
import unittest
from unittest.mock import Mock, patch

from test_observed_home import setup_case, TARGET
from workbench import custody_issuer as issuer, station_deployment as dep
from workbench.cli import execute
from workbench.driver_entry import ScopedLegacyDevice
from workbench.driver_errors import Halt
from workbench.driver_session import once_intent
from workbench.observed_trace import ObservedTrace
from workbench.ui_android import AndroidExplorerTransport


class OnceScopeTests(unittest.TestCase):
    def setUp(self):
        self.f = f = setup_case(self.enterContext(ExitStack()))
        f.profile['allowed_operations'].remove('restart')
        f.profile['operation_scope'] = 'observed-home-once/1'
        f.task.update(operation_scope='observed-home-once/1', data_scope='read_only',
                      limits=dict(max_seconds=60, max_actions=27))
        f.write()

    def args(self):
        return self.f.args(extra=['--max-pages','2','--max-depth','1','--max-actions','1','--html-report'])

    def device(self):
        f = self.f
        return ScopedLegacyDevice(TARGET,f.p,f.t,f.root/'session')

    def test_explicit_pair_only_and_legacy_unchanged(self):
        f = self.f
        p,t = deepcopy(f.profile),deepcopy(f.task)
        self.assertTrue(self.device().observed_home)
        for side,key,value in [
                ('task','operation_scope',None), ('profile','operation_scope',None),
                ('task','operation_scope','other'), ('task','start',{'anchor':t['start']['anchor']}),
                ('task','authorization_ref','other'), ('task','driver_profile_ref','other'),
                ('task','limits',None), ('task','limits',dict(max_seconds=900,max_actions=27)),
                ('task','limits',dict(max_seconds=60,max_actions=28)),
                ('profile','navigation',p['navigation']*2), ('profile','scroll_grants',[]),
                ('profile','allowed_operations',p['allowed_operations']+['restart']),
                ('profile','allowed_operations',p['allowed_operations'][:-1]),
                ('profile','_invocation',{'command':'run'}), ('task','intent','a'*64)]:
            with self.subTest(side=side,key=key,value=value):
                f.profile,f.task = deepcopy(p),deepcopy(t)
                obj = getattr(f,side)
                if value is None:del obj[key]
                else:obj[key]=value
                f.write()
                with self.assertRaises(ValueError):self.device()
        f.profile,f.task = p,t
        del p['operation_scope'], t['operation_scope']
        f.write()
        with self.assertRaisesRegex(ValueError,'lifecycle_scope'):self.device()
        p['allowed_operations'].append('restart')
        f.write()
        self.assertTrue(self.device().observed_home)
        del t['start']['mode'], t['limits']
        f.write()
        device=self.device()
        self.assertFalse(device.observed_home)
        self.assertEqual(device.limits['max_seconds'],900)

    def capture(self):
        # Exercise the production factory, stopping before the toolchain or lease.
        f = self.f
        with patch('workbench.device_lease.operator_root',return_value=f.root), \
             patch('workbench.driver_session.verify_code',side_effect=ValueError('stop_at_local_build')), \
             patch('workbench.driver_session.once_intent',wraps=once_intent) as bind:
            code,out = execute(self.args())
        self.assertEqual(code,2)
        self.assertIn('stop_at_local_build',str(json.loads((out/'report.json').read_text())['errors']))
        bind.assert_called_once()
        profile,limits = bind.call_args.args
        self.assertEqual(profile['_task_digest'],dep._sha(dep._encode(f.task)))
        return profile,limits

    def test_cli_exact_intent_and_no_ambient_grant(self):
        profile,limits = self.capture()
        digest = once_intent(profile,limits)
        self.assertEqual(digest,dep._sha(dep._encode(profile)))
        with patch('workbench.device_lease.operator_root',return_value=self.f.root), \
             patch('workbench.driver_session.verify_code'), patch('workbench.driver_session.verify_toolchain'), \
             patch('workbench.device_lease.DeviceLease.__enter__') as acquire:
            code,out = execute(self.args())
        self.assertEqual(code,2)
        self.assertIn('helper_live_verifier_unavailable',(out/'report.json').read_text())
        acquire.assert_not_called()

    def test_unbound_preparation_stops_before_lease(self):
        with patch('workbench.device_lease.operator_root',return_value=self.f.root), \
             patch('workbench.driver_session.verify_code'), patch('workbench.driver_session.verify_toolchain'), \
             patch('workbench.driver_session.prepare_run_channel',return_value=None), \
             patch('workbench.device_lease.DeviceLease.__enter__') as acquire:
            code,out = execute(self.args())
        self.assertEqual(code,2)
        self.assertIn('driver_once_station_binding',(out/'report.json').read_text())
        acquire.assert_not_called()

    def test_cli_other_scope_stops_before_lease(self):
        with patch('workbench.device_lease.DeviceLease.inspect_prior_state') as prior, \
             patch('workbench.mac_guest_preflight.read_preflight') as read:
            for change in [dict(max_actions=40),dict(max_pages=3),dict(max_depth=2),
                           dict(repeats=2),dict(html_report=False),dict(guest_read_preflight=True)]:
                args=self.args()
                vars(args).update(change)
                code,out=execute(args)
                self.assertEqual(code,2)
                self.assertIn('driver_once_', (out/'report.json').read_text())
            prior.assert_not_called()
            read.assert_not_called()
        device=self.device()
        with self.assertRaisesRegex(ValueError,'once_run_scope'):
            device.validate_start(self.f.args('retest',['--report','unused','--issue','unused']),[{'steps':[{'expect':{}}]}])
        with self.assertRaisesRegex(ValueError,'once_run_scope'):
            device.validate_start(self.args(),[{'steps':[{'restart':True}]}])

    def test_action_snapshot_and_restart(self):
        profile,limits = self.capture()
        d=self.device()
        d.profile['_invocation']=profile['_invocation']
        d._check_once()
        d.http=Mock()
        d.adapter=Mock()
        d.observed_home=False
        with self.assertRaisesRegex(ValueError,'restart_forbidden'):d.restart()
        d.observed_home=True
        d.profile['navigation'][0][1]='Changed'
        for action in [lambda:d.tap({'desc':'Changed'}),d.rule_back,d.back]:
            with self.assertRaisesRegex(ValueError,'once_changed'):action()
        observer=Mock(trace=ObservedTrace('synthetic'))
        with self.assertRaisesRegex(Halt,'restart_forbidden'):
            AndroidExplorerTransport(d.http,observer,Mock()).request('restart')
        d.http.request.assert_not_called()
        d.adapter.request.assert_not_called()
        for field,val in [('command','retest'),('rules','a'*64),('exploration',[2,1,40])]:
            other=deepcopy(profile)
            other['_invocation'][field]=val
            with self.assertRaisesRegex(ValueError,'once_intent'):once_intent(other,limits)

    def test_owner_compares_independent_intent_before_issuance(self):
        # Exercise only the real Owner comparison, not enrollment or a signer.
        profile,limits=self.capture()
        original=once_intent(profile,limits)
        owner=issuer.OwnerIssuer.__new__(issuer.OwnerIssuer)
        owner.policy='unit'
        owner.pin='a'*64
        owner.client=(os.getuid(),'b'*64,'scope',None)
        owner.entry=(None,None,'run',original,60*10**9)
        owner.service_end=time.monotonic()+90
        owner.final,owner.activation=Mock(),Mock()
        end=time.monotonic()+1
        def check(digest):
            row=[*dep._INTENT,owner.pin,'b'*64,'scope','run',digest,os.getpid(),
                 'c'*64,'d'*64,int(end*1e9)+1,int((end+30)*1e9),
                 ['workbench.held-lease/1',os.getuid(),1,2,3,4,5,6,7]]
            owner._check(dep._encode(row),end)
        with (patch.object(dep,'_RELEASE_POLICY',frozenset({'unit'})),
              patch.dict(issuer._OWNER,unit=owner.entry),patch.dict(issuer._CLIENTS,unit=owner.client)):
            check(original)
            for change in [dict(authorization_ref='old'),dict(navigation=[['text','Other']]),
                           dict(_task_digest='a'*64),dict(serial='other'),
                           dict(allowed_operations=profile['allowed_operations']+['restart'])]:
                with self.assertRaises(ValueError):check(dep._sha(dep._encode(dict(profile,**change))))
            owner.activation.check.assert_called_once()
