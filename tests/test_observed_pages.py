"""CLI and scoped device, in-memory synthetic replies only. No server or device."""
import copy
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import json
import signal
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from workbench.cli import execute
from workbench.observed_html import render
from workbench.observed_trace import page_evidence
from workbench.ui_elements import ELEMENT, FIELDS, fingerprint


class PageTests(unittest.TestCase):
    def run_case(self, mode, *, combined=False):
        from test_observed_home import setup_case
        stack = self.enterContext(ExitStack())
        f = setup_case(stack)
        calls, moves = [], []

        class LocalReplies:
            def check_business(self):
                pass

            def request(self, method, path, body=None, **kwargs):
                calls.append(path)
                self.last_completed_dispatch = 'http-'+str(len(calls))
                if path.endswith('/current_package'):
                    return {'value':f.package}
                if path.endswith('/elements'):
                    if moves==['tap','back'] and mode=='sigint':
                        signal.raise_signal(signal.SIGINT)
                    if moves==['tap','back'] and mode=='read_error':
                        raise ValueError('synthetic_read_failure')
                    if moves==['tap','back'] and mode=='interrupt':
                        raise KeyboardInterrupt
                    transient = mode=='drift' and moves==['tap'] and calls[-3].endswith('/click')
                    home = moves!=['tap'] or transient
                    def node(label, button):
                        row = {'attribute/'+k:None for k in FIELDS}
                        row.update({ELEMENT:'opaque-'+label, 'attribute/package':f.package,
                                    'attribute/content-desc':label,'attribute/clickable':button,
                                    'attribute/displayed':True,'attribute/enabled':True,
                                    'attribute/checkable':False,'attribute/scrollable':False})
                        return row
                    rows = [node('home',False),node('Help',True)] if home else [node('Detail',False)]
                    if mode=='drift' and home and not transient:
                        rows[0]['attribute/selected']=False
                    if mode=='foreign' and moves:
                        rows[0]['attribute/package']='other.fixture'
                    if mode=='wrong_home':
                        rows[0]['attribute/content-desc']='other'
                    return {'value':rows}
                if path.endswith('/click'):
                    moves.append('tap')
                elif path.endswith('/back'):
                    moves.append('back')
                    if mode=='lost':
                        kwargs['delivery'].update(downstream_write='complete',
                                                  dispatch_id=self.last_completed_dispatch)
                        raise KeyboardInterrupt
                elif not path.endswith('/settings'):
                    raise AssertionError('unexpected request')
                return {'value':None}

        @contextmanager
        def bound(*args):
            yield LocalReplies(),'session/private',dict(clean=True,cleanup_status=dict(
                session=fingerprint('session%2Fprivate'),quarantined=mode=='lost'))

        stack.enter_context(patch('workbench.device_lease.DeviceLease.inspect_prior_state',
                                  return_value='synthetic'))
        stack.enter_context(patch('workbench.driver_entry.owned_session',bound))
        screenshot = stack.enter_context(patch('workbench.driver_entry.ScopedLegacyDevice.screenshot'))
        if mode=='retest':
            from workbench.cli import fingerprint as rule_hash
            rule = dict(id='home',name='Home',steps=[{'expect':{'desc':'home'}}])
            rules = f.root/'rules'
            rules.write_text(json.dumps({'rules':[rule]}))
            old = f.root/'baseline'
            old.write_text(json.dumps(dict(schema=1,package=f.package,
                issues=[dict(id='one',kind='business_assertion',rule_id='home')],
                rule_hashes={'home':rule_hash(rule)})))
            args = f.args('retest',['--rules',str(rules),'--report',str(old),'--issue','one'])
        else:
            args = f.args(extra=['--max-depth','1','--max-actions','0' if mode=='only_home' else '1'])
        args.html_report = combined
        code, folder = execute(args)
        if combined:
            from workbench.business_html import render as business
            rebuilt = business(json.loads((folder/'report.json').read_bytes()), run_root=folder)
            self.assertEqual((folder/'report.html').read_text(), rebuilt)
            self.assertIn('结构 XML #1', rebuilt)
            self.assertNotIn('opaque-', rebuilt)
        self.requests = len(calls)
        if mode == 'ok':
            from collections import Counter
            from workbench.sealed_listener import SealedListener
            self.assertEqual(self.requests, SealedListener.SESSION)
            self.assertEqual(Counter(path.rsplit('/', 1)[-1] for path in calls),
                             dict(current_package=17, elements=7, settings=1, click=1, back=1))
        data = json.loads((folder/'report.json').read_bytes())
        html = (folder/'observed-home.html').read_text()
        self.assertEqual(html,render(data))
        self.assertEqual(folder.stat().st_mode & 0o777,0o700)
        self.assertFalse(list(folder.rglob('*.png')))
        screenshot.assert_not_called()
        self.assertFalse(any(p.endswith(('/screenshot','/source')) for p in calls))
        self.assertNotIn('opaque-',html)
        self.assertNotIn('session%2Fprivate',html)
        self.assertEqual(moves,[] if mode in ('only_home','retest','wrong_home') else
                         ['tap'] if mode=='foreign' else ['tap','back'])
        self.assertEqual(code,0 if mode in ('ok','only_home','retest') else 2,data['errors'])
        self.assertEqual(data['exit_code'],code)
        if mode=='drift':
            self.assertIn('导航关联待证',(folder/'coverage.md').read_text())
        return data,html

    def test_actual_exploration_target_not_intermediate_snapshot(self):
        data,html = self.run_case('drift')
        events = data['observed_trace']['events']
        self.assertEqual(events[0]['xml'],events[4]['xml'])
        self.assertNotEqual(events[0]['page'],events[4]['page'])
        self.assertNotEqual(events[4]['page'],events[5]['page'])
        nav = data['page_evidence']['first_navigation']
        self.assertEqual(nav['exploration_observation'],6)
        self.assertEqual(nav['observation'],6)
        self.assertEqual(nav['outcome'],'unverified')
        self.assertIn('结构 XML #6',html)
        self.assertNotIn('随后观察到不同页面',html)
        self.assertNotIn('随后再次观察到首页',html)

    def test_navigation_binding(self):
        original,_ = self.run_case('ok')
        for field in ('page','target','path','selector','missing','observation','fingerprint','dispatch'):
            with self.subTest(field=field):
                data = copy.deepcopy(original)
                row = data['exploration']['coverage'][0]
                receipt = row['action_receipt']
                if field=='missing':
                    del receipt['selector_sha256']
                elif field=='selector':
                    receipt['selector_sha256']=fingerprint(('content-desc','Other'))
                elif field=='dispatch':
                    del data['observed_trace']['events'][3]['selector_sha256']
                elif field=='path':
                    row['path']=[{'tap':{'desc':'Other'}}]
                elif field in ('observation','fingerprint'):
                    data['exploration']['pages'][1][field]=5 if field=='observation' else 'a'*64
                else:
                    row[field]='other'
                index=page_evidence(data)
                for key in ('first_navigation','back'):
                    self.assertEqual(index[key]['outcome'],'unverified')
                self.assertNotIn('随后再次观察到首页',render(data))

    def test_page_fingerprint_requires_stable_structure_across_trace(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from workbench.cli import status
        from workbench.observed_trace import valid_structure
        from workbench.report import write_report

        original,_ = self.run_case('drift')
        self.assertEqual(status(original),2)
        self.assertEqual(page_evidence(original)['status'],'indexed')
        # Same projection for distinct fingerprints is fine. The reverse
        # contradicts a repeated page, including non-adjacent observations.
        for changed,reference in ((5,6),(2,6),(9,6)):
            with self.subTest(changed=changed), TemporaryDirectory() as tmp:
                data = copy.deepcopy(original)
                events = data['observed_trace']['events']
                left,right = events[changed-1],events[reference-1]
                left['page'] = right['page']
                self.assertTrue(valid_structure(left) and valid_structure(right))
                self.assertNotEqual(left['sha256'],right['sha256'])
                self.assertEqual(status(data),2)
                folder = Path(tmp)
                write_report(folder,data)
                saved = json.loads((folder/'report.json').read_bytes())
                self.assertEqual(saved['page_evidence'],{'status':'inconsistent_evidence'})
                for key in ('observed_trace','exploration','cleanup_status'):
                    self.assertEqual(saved[key],data[key])
                md = (folder/'coverage.md').read_text()
                html = (folder/'observed-home.html').read_text()
                self.assertEqual(html,render(saved))
                self.assertIn('未关联页面',html)
                self.assertIn('页面关联待证',md)
                self.assertNotIn('到达新页面',md)
                self.assertNotIn('随后观察到不同页面',html)
                self.assertNotIn('随后再次观察到首页',html)

    def test_back_read_interruption_preserves_exploration(self):
        for mode in ('read_error','sigint'):
            with self.subTest(mode=mode):
                data,html=self.run_case(mode)
                self.assertEqual(self.requests,26)
                self.assertEqual(len(data['observed_trace']['events']),8)
                self.assertEqual(len(data['exploration']['coverage']),2)
                self.assertEqual(data['page_evidence']['first_navigation']['outcome'],'different_page_observed')
                self.assertEqual(data['page_evidence']['back']['action'],'acknowledged')
                self.assertEqual(data['page_evidence']['back']['outcome'],'unverified')
                self.assertNotIn('随后再次观察到首页',html)
                if mode=='sigint':
                    self.assertIn('KeyboardInterrupt',data['errors'])

    def test_home_flag_requires_boolean(self):
        from workbench.report import _trace_lines
        data,_=self.run_case('ok')
        for bad in (1,0,'true',[]):
            data['observed_trace']['events'][0]['home_verified']=bad
            index=page_evidence(data)
            self.assertIsNone(index['first_screen']['home_verified'])
            self.assertIn('首屏 · 首页待核',render(data))
            self.assertIn('首页待核','\n'.join(_trace_lines(data['observed_trace'])))

    def test_retest_assertion_is_not_navigation(self):
        data,html = self.run_case('retest')
        self.assertTrue(data['page_evidence']['first_screen']['home_verified'])
        self.assertEqual(data['page_evidence']['back']['action'],'not_observed')
        self.assertIn('首页断言匹配',html)
        self.assertNotIn('随后再次观察到首页',html)

    def test_first_screen_is_not_necessarily_home(self):
        data,html = self.run_case('wrong_home')
        first = data['page_evidence']['first_screen']
        self.assertEqual(first['status'],'observed')
        self.assertIs(first['home_verified'],False)
        self.assertNotIn('首页已核对',html)
        self.assertIn('与首页不符',html)

    def test_integrated_html_and_observed_home(self):
        for mode in ('ok', 'sigint', 'drift'):
            self.run_case(mode, combined=True)

    def test_controlled_options_stop_before_factory(self):
        from test_observed_home import setup_case
        for option in (['--appium-port', '49177'], ['--page-evidence']):
            with self.subTest(option=option), ExitStack() as stack:
                case = setup_case(stack)
                with patch('workbench.driver_entry.ScopedLegacyDevice') as driver:
                    rc, folder = execute(case.args(extra=option))
                    driver.assert_not_called()
                report = json.loads((folder/'report.json').read_bytes())
                self.assertEqual((rc, report['errors']), (2, ['driver_scope_option_conflict']))
                self.assertNotIn('retry_recipe', report)

    def test_round_trip(self):
        data,html = self.run_case('ok')
        index = data['page_evidence']
        self.assertEqual(index['first_launch_prompts'],'not_tested')
        self.assertEqual([index[k]['observation'] for k in ('first_screen','first_navigation','back')],[1,5,9])
        self.assertEqual(index['first_navigation']['exploration_observation'],6)
        self.assertIn('首启提示未测',html)
        self.assertTrue(index['first_screen']['home_verified'])
        self.assertEqual(index['first_navigation']['outcome'],'different_page_observed')
        self.assertEqual(index['back']['outcome'],'home_observed')
        self.assertIn('随后再次观察到首页',html)
        events = data['observed_trace']['events']
        for name in ('first_screen','first_navigation','back'):
            page = index[name]
            n = page['observation']
            event = events[n-1]
            self.assertEqual(event['session'],index['session'])
            self.assertEqual(sha256(event['xml'].encode()).hexdigest(),page['xml_sha256'])
            self.assertEqual(ET.fromstring(event['xml']).get('source'),'scoped-structure/1')
            self.assertIn('href="#s'+str(n)+'"',html)
            self.assertEqual(page['screenshot'],'scoped_screenshot_unavailable')
            if name!='first_screen':
                self.assertEqual(page['action_event'],n-1)
                self.assertEqual(page['source'],n-2)

    def test_unobserved_foreign_and_interrupted(self):
        for mode in ('only_home','foreign','interrupt','lost'):
            with self.subTest(mode=mode):
                data,html = self.run_case(mode)
                index = data['page_evidence']
                self.assertTrue(index['first_screen']['home_verified'])
                if mode in ('only_home','foreign'):
                    self.assertEqual(index['first_navigation']['status'],'not_observed')
                self.assertEqual(index['back']['status'],'not_observed')
                expected = {'interrupt':'acknowledged','lost':'execution_unknown'}
                self.assertEqual(index['back']['action'],expected.get(mode,'not_observed'))
                self.assertNotIn('随后再次观察到首页',html)
                self.assertIn('页面未观察到',html)
                if mode=='lost':
                    self.assertTrue(data['cleanup_status']['quarantined'])

    def test_no_cross_session_or_cached_result(self):
        from unittest.mock import Mock
        from workbench.observed_trace import ObservedTrace
        from workbench.ui_observation import ScopedObserver
        from workbench.driver_errors import Halt
        http = Mock()
        observer = ScopedObserver(http,'original','fixture.app')
        observer.trace = ObservedTrace('original',observer=observer)
        observer.session = '/session/other'
        with self.assertRaises(Halt):observer.snapshot()
        http.request.assert_not_called()
        original,_ = self.run_case('ok')
        for field in ('session','package','sha256'):
            data = copy.deepcopy(original)
            data['observed_trace']['events'][-1][field]='b'*64
            self.assertEqual(page_evidence(data)['status'],'inconsistent_evidence')
            self.assertNotIn('&lt;hierarchy',render(data))
            self.assertNotIn('随后再次观察到首页',render(data))
        row = original['exploration']['coverage'][0]
        row['return_observation']['receipt']['session']='b'*64
        self.assertEqual(page_evidence(original)['back']['outcome'],'unverified')
        self.assertNotIn('随后再次观察到首页',render(original))
        row['status']='blocked'
        self.assertNotIn('随后观察到不同页面',render(original))
