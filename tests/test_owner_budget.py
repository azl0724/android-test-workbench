"""Local clock, task and lifecycle controls; no credentials or device."""
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from workbench.cli import execute, fingerprint
from workbench.custody_issuer import OwnerIssuer
from workbench.station_deployment import _Deployment, OWNER_SECONDS
from workbench.ui_http import DeadlineHTTP, Halt


def local_plan(profile):
    # Only the two profile comparisons are possible. No host, keys or ticket.
    return _Deployment(None, hashlib.sha256(profile['serial'].encode()).hexdigest(),
                       profile['authorization_ref'], b'', (), (), None, 'run', '', os.getpid())


class BudgetTests(unittest.TestCase):
    def test_normal_entry_before_lease(self):
        from test_driver_entry import EntryTests
        for command in ('run','retest'):
            for seconds in (None,900,120,90,89,60,5):
                with self.subTest(command=command,seconds=seconds):
                    e=EntryTests(); e.setUp(); self.addCleanup(e.doCleanups)
                    e.package=e.profile['package']=e.task['package']='com.pengyou.cloneapp'
                    if seconds is not None:
                        e.task['limits']={'max_seconds':seconds}
                    e.write()
                    before=e.t.read_bytes()
                    rule=dict(id='home',name='Home',steps=[{'expect':{'desc':'home'}}])
                    rules=e.root/'rules'; rules.write_text(json.dumps({'rules':[rule]}))
                    old=e.root/'report'; old.write_text(json.dumps(dict(schema=1,package=e.package,
                        issues=[dict(id='one',kind='business_assertion',rule_id='home')],
                        rule_hashes={'home':fingerprint(rule)})))
                    args=e.args(command,extra=['--rules',str(rules)]+(
                        ['--issue','one','--report',str(old)] if command=='retest' else []))
                    with patch.dict(os.environ,HOME=str(e.root)), patch(
                            'workbench.driver_session.verify_code'), patch(
                            'workbench.driver_session.verify_toolchain'), patch(
                            'workbench.local_run_provider._installed_station',return_value=local_plan(e.profile)), patch(
                            'workbench.driver_session.DeviceLease',side_effect=ValueError('fixture_lease_boundary')) as lease:
                        code,folder=execute(args)
                    self.assertEqual(code,2)
                    errors=json.loads((folder/'report.json').read_bytes())['errors']
                    self.assertEqual(e.t.read_bytes(),before)
                    if seconds in (60,89):
                        lease.assert_called_once()
                        self.assertEqual(errors,['fixture_lease_boundary'])
                    else:
                        lease.assert_not_called()
                        self.assertIn('driver_owner_budget_incompatible',errors[0])
                        self.assertIn('max_seconds='+str(seconds or 900),errors[0])

    def test_actual_owner_window_not_nominal_duration(self):
        source=Path(__file__).resolve().parents[1]/'adapters/macos/custody_owner.m'
        self.assertIn(f'WBRunProductOwner(hardware,monotonic()+{OWNER_SECONDS}.0)',source.read_text())
        owner=OwnerIssuer.__new__(OwnerIssuer)
        owner.service_end=190.0
        ns=10**9
        with patch('workbench.custody_issuer.time.monotonic_ns',return_value=100*ns) as clock:
            owner._window(189*ns,89*ns)
            owner._window(160*ns,60*ns)
            for stop in (190,220,1000,105):
                with self.assertRaises(ValueError):owner._window(stop*ns,1000*ns)
            with self.assertRaises(ValueError):owner._window(160*ns,59*ns)
            clock.return_value=130*ns
            with self.assertRaises(ValueError):owner._window(190*ns,60*ns)
            clock.return_value=155*ns
            with self.assertRaises(ValueError):owner._window(160*ns,60*ns)

    def test_setup_consumes_budget_and_cleanup_never_renews(self):
        with patch('workbench.ui_http.time.monotonic',return_value=112.) as clock, patch.object(
                DeadlineHTTP,'arm') as arm:
            def open_http():
                return DeadlineHTTP('http://127.0.0.1:1',None,60,1,lifecycle_end=160.)
            http=open_http()
            self.assertEqual(http.deadline,155.)
            arm.assert_called_once_with(155.,False)
            clock.return_value=155.
            with self.assertRaises(Halt):http.check_business()
            with self.assertRaisesRegex(ValueError,'driver_owner_cleanup_window'):open_http()
            clock.return_value=156.
            http.begin_cleanup()
            clock.return_value=158.
            http.begin_cleanup()
            self.assertEqual(http.cleanup_deadline,160.)
            arm.assert_called_with(160.,True)
            http.close()
