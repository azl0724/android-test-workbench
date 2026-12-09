import ast
from helper_terminal_fixture import owned_end
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch
from workbench.driver_session import owned_session, session_inputs


class FoundationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = dict(serial='synthetic-only', package='com.example.fixture', activity='.Main',
            system_port=8297, runtime={k:str(self.root) for k in ('runtime','candidate','node','sdk','java')})
        self.limits = dict(max_seconds=2, max_actions=10)

    def test_code_drift_precedes_lease_and_server(self):
        with patch('workbench.driver_session.verify_code', side_effect=ValueError('drift')), \
             patch('workbench.driver_session.DeviceLease') as lease, \
             patch('workbench.driver_session.ManagedAppium') as server:
            with self.assertRaisesRegex(ValueError, 'drift'):
                with owned_session(self.profile,self.limits,self.root,Mock()): pass
            lease.assert_not_called(); server.assert_not_called()

    def test_bad_inputs_precede_all_runtime_and_lease_activity(self):
        cases = [(dict(self.profile, activity='bad activity'), self.limits),
                 (dict(self.profile, serial=''), self.limits),
                 (dict(self.profile, system_port=True), self.limits),
                 (dict(self.profile, runtime={}), self.limits),
                 (dict(self.profile, runtime={**self.profile['runtime'], 'node':'relative'}), self.limits)]
        for value in (True, 0, -1, 10**1000, float('nan'), float('inf'), '2', None):
            cases.append((self.profile, dict(self.limits, max_seconds=value)))
        for value in (True, 0, 10001, 1.5, None):
            cases.append((self.profile, dict(self.limits, max_actions=value)))
        for profile, limits in cases:
            with self.subTest(profile=profile, limits=limits), \
                 patch('workbench.driver_session.verify_code') as code, \
                 patch('workbench.driver_session.verify_toolchain') as tools, \
                 patch('workbench.driver_session.DeviceLease') as lease, \
                 patch('workbench.driver_session.ManagedAppium') as server, \
                 patch('workbench.driver_session.DeadlineHTTP') as http:
                journal=Mock()
                with self.assertRaises(ValueError):
                    with owned_session(profile,limits,self.root,journal): pass
                for endpoint in (code,tools,lease,server,http,journal.append):
                    endpoint.assert_not_called()

    def test_admitted_values_are_detached_from_caller_mutation(self):
        profile, limits, caps = session_inputs(self.profile,self.limits)
        self.profile['serial']='changed'
        self.profile['runtime']['node']='relative'
        self.limits['max_actions']=0
        self.assertEqual(caps['appium:udid'],'synthetic-only')
        self.assertEqual(profile['serial'],'synthetic-only')
        self.assertTrue(Path(profile['runtime']['node']).is_absolute())
        self.assertEqual(limits['max_actions'],10)

    def lifecycle(self, responses, consumer_error=None):
        lease = MagicMock(); lease.__enter__.return_value = lease
        runtime = MagicMock(); runtime.__enter__.return_value = runtime
        runtime.process.poll.return_value = 0
        lease.verification_key='fixture-lease';runtime.url='fixture-endpoint'
        http = Mock(quarantined=False, may_have_sent=True)
        http.cleanup_exchange=('/session/fixture','a'*32,'http-2',200)
        http.request.side_effect = responses
        journal = Mock(); state = None; error = None
        with patch('workbench.driver_session.verify_preinstalled_helpers'), \
             patch('workbench.driver_session.verify_code'), patch('workbench.driver_session.verify_toolchain'), \
             patch('workbench.driver_session.trusted_receipt',side_effect=owned_end), \
             patch('workbench.driver_session.DeviceLease',return_value=lease), \
             patch('workbench.driver_session.ManagedAppium',return_value=runtime), \
             patch('workbench.driver_session.DeadlineHTTP',return_value=http), \
             patch('workbench.driver_session.record_final') as audit:
            try:
                with owned_session(self.profile,self.limits,self.root,journal) as (_, _, state):
                    if consumer_error: raise consumer_error
            except ValueError as exc: error = exc
        return lease,http,journal,state,error,audit

    def test_cleanup_and_consumer_failure_preserve_original_error(self):
        failure=ValueError('consumer stopped')
        lease,http,journal,state,error,audit=self.lifecycle([{'value':{'sessionId':'fixture'}},{'value':None}],failure)
        self.assertIs(error,failure); self.assertTrue(state['clean'])
        self.assertEqual(http.request.call_args_list[-1].args[:2],('DELETE','/session/fixture'))
        http.close.assert_called_once(); lease.finish.assert_called_once()
        audit.assert_called_once(); journal.append.assert_any_call('health',status='finished')

    def test_bad_ack_and_unknown_creation_never_release_lease(self):
        for responses in ([{'value':{'sessionId':'fixture'}},{'value':'bad'}],[ValueError('unknown')]):
            with self.subTest(responses=responses):
                lease,http,journal,state,error,audit=self.lifecycle(responses)
                lease.finish.assert_not_called(); http.close.assert_called_once()
                journal.append.assert_any_call('health',status='quarantined')

    def test_simultaneous_work_and_cleanup_failure_preserves_first(self):
        for cleanup in (TimeoutError('cleanup timed out'),{'value':'bad'}):
            first=ValueError('work failed')
            lease,http,journal,state,error,audit=self.lifecycle([{'value':{'sessionId':'fixture'}},cleanup],first)
            self.assertIs(error,first)
            self.assertFalse(state['clean']);lease.finish.assert_not_called()
            self.assertEqual(error.driver_cleanup_errors[0]['phase'],'session_delete')

    def test_cleanup_failure_without_work_error_is_visible(self):
        lease,http,journal,state,error,audit=self.lifecycle([{'value':{'sessionId':'fixture'}},{'value':'bad'}])
        self.assertEqual(str(error),'driver_cleanup_unverified')
        self.assertFalse(state['clean']);lease.finish.assert_not_called()

    def test_no_transitive_s1_imports(self):
        root=Path(__file__).resolve().parents[1]/'workbench'
        todo=['driver_session','ui_http','driver_entry']; seen=set()
        while todo:
            name=todo.pop()
            if name in seen:continue
            seen.add(name)
            self.assertNotIn(name,{'ui_dfs','ui_journal','ui_run','ui_transport','ui_fixture_worker'})
            tree=ast.parse((root/(name+'.py')).read_text())
            for node in ast.walk(tree):
                if isinstance(node,ast.ImportFrom) and node.level:
                    self.assertEqual(node.level,1)
                    if node.module:
                        todo.append(node.module)
                    else:
                        for item in node.names:
                            if item.name=='_mac_attended':
                                self.assertTrue((root.parent/'adapters/macos/mac_attended.m').is_file())
                            else:todo.append(item.name)
