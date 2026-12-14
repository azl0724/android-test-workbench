"""Offline local-session state tests. No private key, platform or transport."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from workbench import first_site as site, station_deployment as dep
from workbench.device_lease import DeviceLease
from workbench.local_first import _no_collision
from workbench.local_run_provider import Preparation, serve_run
import threading


class FirstSiteTests(unittest.TestCase):
    def test_forward_inventory(self):
        _no_collision(b'', 'synthetic', 8190)
        _no_collision(b'other tcp:8191 tcp:6790\n', 'synthetic', 8190)
        for data in (b'other tcp:8190 tcp:6790\n',b'synthetic tcp:8191 tcp:6790\n',
                     b'unknown tcp:8189 tcp:6790\n',b'other tcp:8191 tcp:6790', b'\n'):
            with self.assertRaises(ValueError):_no_collision(data,'synthetic',8190)

    def test_fixed_observer(self):
        q=site.observer_check(('workbench.diagnostics.observer','f'*64,'b'*64))
        self.assertIn('${sum%% *}',q)
        self.assertIn('f'*64,q)
        with self.assertRaises(ValueError):
            site.observer_check(('other','f'*64,'b'*64))

    def test_coordinator_reservation_and_release(self):
        with tempfile.TemporaryDirectory() as d, patch.object(site,'enabled',return_value=True):
            root=Path(d).resolve()
            with patch('workbench.device_lease.operator_root',return_value=root),DeviceLease('synthetic',root) as lease:
                owner=site.Site()
                owner.final=site.Identity('a'*64,1,('foreground-only','a'*64),(),(),(),(),(),owner)
                end=time.monotonic()+30
                plan=dep._Deployment(owner,lease.key,'scope',b'',('image','pin'),owner.final.policy,
                                     owner,'run','intent',os.getpid(),final=owner.final,initial_only=True)
                with self.assertRaises(ValueError):plan.reserve(lease,end)
                owner.plan,owner.end=plan,end
                prep=Preparation(plan,lease.key,plan.grant,os.getpid(),threading.get_ident())
                # Replace the cryptographic boundary only; no live-signer test.
                with patch.object(owner,'_issue',return_value=b'opaque') as issue,serve_run(prep,lease,end) as ch:
                    business=end-dep.CLEANUP_SECONDS
                    with ch.phase('reserve',dict(resource=lease.key,lease=lease.verification_key),
                                  'release',end,startup_end=business):
                        lifetime=ch.coordinator.lifetime
                        self.assertEqual(lifetime,min(end,ch.coordinator.ticket.raw.end))
                        self.assertGreater(lifetime,business)
                        self.assertEqual(ch.coordinator.ticket.run_ns,int(end*1e9))
                        ch.exchange('ready',{},lifetime-dep.CLEANUP_SECONDS)
                        owner.check_ticket(plan,ch.coordinator.ticket,end)
                        with self.assertRaises(ValueError):plan.reserve(lease,end)
                        with self.assertRaises(ValueError):owner.check_ticket(plan,object(),end)
                    self.assertEqual(issue.call_count,1)
                    self.assertTrue(owner.stop.is_set())
                    self.assertEqual(ch.coordinator.state,'released')
                    with self.assertRaises(ValueError):owner.commit(end)

    @unittest.skipUnless(sys.platform=='darwin' and sys.version_info[:2]==(3,12),
                         'real macOS exchange objects')
    def test_matching_mode_only(self):
        subprocess.run([sys.executable,'-I','-S','-c',"""
from pathlib import Path
import os,sys,tempfile
sys.path.insert(0,str(Path.cwd()))
from scripts.build_exchange_object import build
from scripts.stage_operator_build import verified_exchange
os.umask(0o077)
with tempfile.TemporaryDirectory() as root:
    for selected in (False,True):
        path=Path(root)/str(selected)
        build(path,development=selected,quiet=True)
        verified_exchange(path,development=selected)
        try:verified_exchange(path,development=not selected)
        except ValueError as error:assert str(error)=='operator_build_inputs'
        else:raise AssertionError('cross-mode object')
"""],cwd=Path(__file__).resolve().parents[1],timeout=60,check=True)

    @unittest.skipUnless(sys.platform=='darwin' and sys.version_info[:2]==(3,12),
                         'isolated Mac build')
    def test_real_host_no_registration(self):
        import json
        from test_driver_entry import EntryTests
        from workbench.driver_session import FIRST_OPERATIONS, FIRST_SCOPE
        from workbench.local_operator import FIRST_PREFIX
        from workbench.peer_observation import TARGET
        case=EntryTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        out=case.root/'first'
        subprocess.run([sys.executable,'-I','-S','scripts/build_station_host.py',
                        '--first-observation',out],cwd=Path(__file__).resolve().parents[1],
                       timeout=90,check=True,capture_output=True)
        for initial in (False,True):
            if initial:
                case.package=TARGET
                grant=FIRST_PREFIX+'a'*64
                case.profile.update(operation_scope=FIRST_SCOPE,authorization_ref=grant,
                    home_anchor=[],navigation=[],allowed_operations=list(FIRST_OPERATIONS),package=TARGET)
                case.task.update(operation_scope=FIRST_SCOPE,authorization_ref=grant,package=TARGET,
                    data_scope='read_only',limits=dict(max_seconds=60,max_actions=6),
                    start=dict(mode='initial_observation'))
                case.write()
            dest=case.root/str(initial)
            result=subprocess.run([out/'workbench-host','run','--package',case.package,
                '--device-profile',case.p,'--task-config',case.t,'--max-pages','1','--max-depth','0',
                '--max-actions','0','--html-report','--output',dest],cwd='/',env={},timeout=10,
                capture_output=True)
            self.assertEqual(result.returncode,2)
            report,=dest.rglob('report.json')
            self.assertEqual(json.loads(report.read_bytes())['errors'],
                ['first_site_registration_missing' if initial else 'local_first_scope'])
