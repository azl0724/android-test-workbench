import json
from contextlib import contextmanager
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from workbench.cli import parser, execute, fingerprint
from workbench.driver_entry import load_scope, ScopedLegacyDevice


class EntryTests(unittest.TestCase):
    def test_normal_routes_use_real_local_recovery_veto_before_runtime(self):
        import os
        from workbench.device_lease import DeviceLease
        rule=dict(id='home',name='Home',steps=[{'expect':{'desc':'home'}}])
        rules=self.root/'rules';rules.write_text(json.dumps({'rules':[rule]}))
        old=self.root/'report';old.write_text(json.dumps(dict(schema=1,package=self.package,
            issues=[dict(id='one',kind='business_assertion',rule_id='home')],rule_hashes={'home':fingerprint(rule)})))
        for status in ('busy','abandoned','finished'):
            home=self.root/status;home.mkdir()
            with patch.dict(os.environ,HOME=str(home)):
                lease=DeviceLease(self.profile['serial'])
                lease.__enter__()
                try:
                    if status=='finished':
                        lease.finish(cleanup_confirmed=True,transport_quarantined=False,server_stopped=True)
                    if status!='busy':lease.release()
                    state=next(lease.directory.glob('*.state'))
                    before=state.stat().st_mtime_ns,state.read_bytes()
                    for command in ('run','retest'):
                        with self.subTest(status=status,command=command):
                            args=self.args(command,extra=['--rules',str(rules)]+(
                                ['--issue','one','--report',str(old)] if command=='retest' else []))
                            with patch('workbench.driver_session.verify_code') as codecheck,patch(
                                    'workbench.driver_session.verify_toolchain'),patch(
                                    'workbench.driver_session.ManagedAppium') as appium,patch(
                                    'workbench.driver_session.DeadlineHTTP') as http,patch(
                                    'workbench.driver_session.DeviceLease') as normal_lease:
                                code,folder=execute(args)
                            self.assertEqual(code,2)
                            errors=json.loads((folder/'report.json').read_bytes())['errors']
                            expected={'busy':'device_busy','abandoned':'device_quarantined',
                                      'finished':'helper_live_verifier_unavailable: no session created'}[status]
                            self.assertEqual(errors,[expected])
                            self.assertEqual(codecheck.called,status=='finished')
                            for obj in (normal_lease,appium,http):obj.assert_not_called()
                            # Unpatched production CLI in a fresh process. Only the
                            # local handoff can pass: the fixture has no Appium runtime.
                            dest=self.root/('child-'+status+'-'+command)
                            cmd=[sys.executable,'-B','-m','workbench',command,
                                 '--device-profile',str(self.p),'--task-config',str(self.t),
                                 '--rules',str(rules),'--output',str(dest)]
                            cmd+=['--package',self.package] if command=='run' else ['--report',str(old),'--issue','one']
                            p=subprocess.run(cmd,capture_output=True,timeout=5)
                            self.assertEqual(p.returncode,2)
                            report,=dest.glob('*/report.json')
                            child=json.loads(report.read_bytes())
                            if status=='finished':
                                ledger,=dest.glob('*-driver-private/journal.jsonl')
                                events=[json.loads(line) for line in ledger.read_bytes().splitlines()]
                                self.assertIn({'status':'prior_clean_record','evidence_kind':'host_observation_only'},
                                              [x['data'] for x in events if x['kind']=='prior_lease'])
                                self.assertIn('package.json',child['errors'][0])
                            else:self.assertEqual(child['errors'],[expected])
                            self.assertEqual(before,(state.stat().st_mtime_ns,state.read_bytes()))
                finally:lease.release()

    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.package='com.example.fixture'
        self.profile=dict(schema='android-ui-device/1',profile_id='fixture-profile',authorization_ref='fixture-grant',
            serial='synthetic-device',package=self.package,activity='.Main',system_port=8297,
            runtime={k:str(self.root) for k in ('runtime','candidate','node','sdk','java')},
            navigation=[['content-desc','Open']],home_anchor=['content-desc','home'],data_scope='read_only',
            allowed_operations=['session','activate','observe','navigate','back','cleanup','restart'],
            helper_packages=['io.appium.uiautomator2.server','io.appium.uiautomator2.server.test',
                             'io.appium.settings'])
        self.task=dict(schema='android-ui-task/1',strategy='legacy',package=self.package,
            driver_profile_ref='fixture-profile',authorization_ref='fixture-grant',start={'anchor':{'id':'home'}})
        self.p,self.t=self.root/'profile.json',self.root/'task.json'
        self.write()

    def write(self):
        self.p.write_text(json.dumps(self.profile));self.p.chmod(0o600)
        self.t.write_text(json.dumps(self.task))

    def args(self, command='run', extra=()):
        first=['run','--package',self.package,'--max-depth','0','--max-actions','0'] if command=='run' else ['retest']
        return parser().parse_args(first+['--device-profile',str(self.p),'--task-config',str(self.t),
                                          '--output',str(self.root/'out'),*extra])

    def test_private_file_and_explicit_scope_fail_before_session(self):
        for fault in ('mode','symlink','binding','write','fields','home','budget'):
            with self.subTest(fault=fault):
                self.write()
                if fault=='mode':self.p.chmod(0o644)
                elif fault=='symlink':
                    original=self.root/'original';self.p.rename(original);self.p.symlink_to(original)
                else:
                    task=dict(self.task)
                    if fault=='binding':task['authorization_ref']='other'
                    if fault=='write':task['data_scope']='dedicated_test_data'
                    if fault=='fields':task['extra']=True
                    if fault=='home':task['start']={'anchor':{'id':'other'}}
                    if fault=='budget':task['limits']={'max_seconds':True}
                    self.t.write_text(json.dumps(task))
                with patch('workbench.driver_entry.owned_session') as session:
                    code,folder=execute(self.args())
                    self.assertEqual(code,2);session.assert_not_called()
                if self.p.is_symlink():self.p.unlink()

    def test_route_a_stops_before_b_or_any_factory(self):
        factory=Mock()
        with patch('workbench.driver_entry.ScopedLegacyDevice') as protected:
            code,folder=execute(self.args(extra=['--driver-route','A']),device_factory=factory)
            self.assertEqual(code,2)
            errors=json.loads((folder/'report.json').read_text())['errors']
            self.assertEqual(len(errors),1)
            self.assertIn('driver_route_a_not_admitted',errors[0])
            protected.assert_not_called()
            factory.assert_not_called()
            self.assertEqual(self.args().driver_route,'B')
            protected.side_effect=ValueError('synthetic_b_entry')
            code,_=execute(self.args(extra=['--driver-route','B']))
            self.assertEqual(code,2)
            protected.assert_called_once()

    def test_run_and_retest_use_profile_adapter_and_preserve_schema_one(self):
        rule=dict(id='home',name='Home visible',steps=[{'expect':{'desc':'home'}}])
        rules=self.root/'rules.json';rules.write_text(json.dumps({'rules':[rule]}))
        old=self.root/'old.json';old.write_text(json.dumps(dict(schema=1,package=self.package,
            issues=[dict(id='one',kind='business_assertion',rule_id='home')],rule_hashes={'home':fingerprint(rule)})))
        for command,extra in [('run',['--rules',str(rules)]),
                              ('retest',['--report',str(old),'--issue','one','--rules',str(rules)])]:
            closed=[]
            http=Mock();http.request.return_value={'value':True}
            @contextmanager
            def session(*args):
                try:yield http,'synthetic-session',{'clean':True}
                finally:closed.append(True)
            observer=Mock();observer.request.return_value=self.package
            observer.snapshot.return_value=dict(allowed=True,page='H',viewport=0)
            observer.last_links=dict(before='http-1',inventory='http-2',after='http-3')
            observer.nodes=[('one',dict(package=self.package,**{'content-desc':'home','text':'','displayed':True}))]
            adapter=Mock();adapter.request.return_value={'anchors':['home']}
            with patch('workbench.driver_entry.owned_session',session), \
                 patch('workbench.driver_entry.ScopedObserver',return_value=observer), \
                 patch('workbench.driver_entry.AndroidExplorerTransport',return_value=adapter):
                code,folder=execute(self.args(command,extra))
            self.assertEqual(code,0,json.loads((folder/'report.json').read_text()))
            report=json.loads((folder/'report.json').read_text())
            self.assertEqual(report['schema'],1);self.assertEqual(closed,[True])
            self.assertEqual(report['validation']['coverage'][0]['status'],'passed')
            self.assertTrue(adapter.request.called)
            self.assertTrue(folder.with_name(folder.name+'-driver-private').joinpath('journal.jsonl').exists())

    def test_unadmitted_cli_is_zero_device_io_and_exit_two(self):
        args=parser().parse_args(['run','--package',self.package,'--output',str(self.root/'out')])
        with patch('workbench.android.AndroidDevice.__enter__') as enter:
            code,_=execute(args)
        self.assertEqual(code,2);enter.assert_not_called()
        result=subprocess.run([sys.executable,'-m','workbench','run','--package',self.package,
            '--output',str(self.root/'child')],capture_output=True,text=True,timeout=5)
        self.assertEqual(result.returncode,2)

    def test_rule_write_gate_precedes_session_and_capture_has_no_fallback(self):
        device=ScopedLegacyDevice(self.package,self.p,self.t,self.root/'ledger')
        device.validate_rules([dict(steps=[{'back':True},{'restart':True},{'expect':{'desc':'home'}}])])
        with self.assertRaisesRegex(ValueError,'driver_rule_scope'):
            device.validate_rules([dict(steps=[{'input':{'selector':{'id':'field'},'value':'test'}}])])
        with self.assertRaisesRegex(ValueError,'screenshot_unavailable'):device.screenshot()
        self.assertFalse((self.root/'ledger').exists())

    def test_duplicate_json_key_is_not_authorization(self):
        self.t.write_text('{"schema":"android-ui-task/1","schema":"other"}')
        with self.assertRaisesRegex(ValueError,'duplicate_key'):load_scope(self.package,self.p,self.t)

    def test_unconfirmed_cleanup_is_exit_two_with_partial_report(self):
        @contextmanager
        def session(*args):
            yield Mock(),'synthetic-session',{'clean':False}
        with patch('workbench.driver_entry.owned_session',session), \
             patch('workbench.cli.explore',return_value=dict(pages=[{'id':'H','title':'Home'}],coverage=[],issues=[])):
            code,folder=execute(self.args())
        self.assertEqual(code,2)
        report=json.loads((folder/'report.json').read_text())
        self.assertEqual(report['exploration']['pages'],[{'id':'H','title':'Home'}])
        self.assertEqual(report['errors'],['driver_cleanup_unverified'])
        ledger=folder.with_name(folder.name+'-driver-private')/'journal.jsonl'
        self.assertEqual(json.loads(ledger.read_text().splitlines()[-1])['data']['complete'],False)
