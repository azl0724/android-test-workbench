import json
from helper_terminal_fixture import owned_end
from unittest.mock import Mock,MagicMock,patch
import unittest
from contextlib import ExitStack
import test_driver_entry as entry
from workbench.cli import execute


class NativeCleanupTests(unittest.TestCase):
    setUp=entry.EntryTests.setUp
    write=entry.EntryTests.write
    args=entry.EntryTests.args

    def test_actual_scoped_device_exit_reports_both_errors(self):
        for name,work,cleanup,code,clean in (
            ('clean',None,{'value':None},0,True),
            ('work',ValueError('original-work'),{'value':None},2,True),
            ('cleanup',None,TimeoutError('cleanup-timeout'),2,False),
            ('double-timeout',ValueError('original-work'),TimeoutError('cleanup-timeout'),2,False),
            ('double-ack',ValueError('original-work'),{'value':'bad'},2,False)):
            with self.subTest(name=name):
                lease=MagicMock();lease.__enter__.return_value=lease
                lease.decision='1'*64
                runtime=MagicMock();runtime.__enter__.return_value=runtime;runtime.process.poll.return_value=0
                lease.verification_key='fixture-lease';runtime.url='fixture-endpoint'
                http=Mock(quarantined=False,may_have_sent=True)
                http.request.side_effect=[{'value':{'sessionId':'synthetic-session'}},cleanup]
                http.cleanup_exchange=('/session/synthetic-session','a'*32,'http-2',200)
                with patch('workbench.driver_session.verify_code'),patch('workbench.driver_session.verify_toolchain'), \
                     patch('workbench.driver_session.verify_preinstalled_helpers'), \
                     patch('workbench.driver_session.trusted_receipt',side_effect=owned_end), \
                     patch('workbench.driver_session.DeviceLease',return_value=lease), \
                     patch('workbench.driver_session.ManagedAppium',return_value=runtime), \
                     patch('workbench.driver_session.DeadlineHTTP',return_value=http), \
                     patch('workbench.driver_session.record_final'), \
                     patch('workbench.driver_entry.ScopedObserver'), \
                     patch('workbench.driver_entry.AndroidExplorerTransport'), \
                     patch('workbench.cli.explore',side_effect=work,
                           return_value=dict(pages=[dict(id='H',title='Home')],coverage=[],issues=[])):
                    actual,folder=execute(self.args())
                report=json.loads((folder/'report.json').read_text())
                self.assertEqual(actual,code)
                if work:self.assertEqual(report['errors'],['original-work'])
                if clean:
                    lease.finish.assert_called_once();self.assertNotIn('cleanup_errors',report)
                else:
                    lease.finish.assert_not_called()
                    self.assertEqual(report['cleanup_errors'][0]['phase'],'session_delete')

    def test_virtual_clock_watchdog_after_delete_preserves_full_evidence(self):
        from workbench.driver_session import ProcessDeadline
        for already_stopped in (False,True):
            with self.subTest(already_stopped=already_stopped),ExitStack() as stack:
                clock=[100.0];timers=[]
                class Timer:
                    def __init__(self,delay,fn,args):self.fn,self.args=fn,args;timers.append(self)
                    def start(self):pass
                    def cancel(self):pass
                stack.enter_context(patch('workbench.driver_session.time.monotonic',side_effect=lambda:clock[0]))
                stack.enter_context(patch('workbench.driver_session.threading.Timer',Timer))
                lease=MagicMock();lease.__enter__.return_value=lease
                lease.decision='2'*64
                runtime=MagicMock();runtime.__enter__.return_value=runtime
                runtime.process.poll.return_value=None
                lease.verification_key='fixture-lease';runtime.url='fixture-endpoint'
                stack.enter_context(patch('workbench.driver_session.trusted_receipt',side_effect=owned_end))
                runtime.process.kill.side_effect=lambda:setattr(runtime.process.poll,'return_value',-9)
                http=Mock(quarantined=False,may_have_sent=True)
                http.request.side_effect=[{'value':{'sessionId':'synthetic'}},{'value':None}]
                http.cleanup_exchange=('/session/synthetic','a'*32,'http-2',200)
                def exit_runtime(*args):
                    if already_stopped:runtime.process.poll.return_value=0
                    clock[0]+=6
                    timers[-1].fn(*timers[-1].args)
                    return False
                runtime.__exit__.side_effect=exit_runtime
                for name,value in [('verify_code',None),('verify_toolchain',None),('verify_preinstalled_helpers',None),
                                   ('DeviceLease',lease),('ManagedAppium',runtime),('DeadlineHTTP',http),('record_final',None)]:
                    stack.enter_context(patch('workbench.driver_session.'+name,return_value=value))
                stack.enter_context(patch('workbench.driver_entry.ScopedObserver'))
                stack.enter_context(patch('workbench.driver_entry.AndroidExplorerTransport'))
                stack.enter_context(patch('workbench.cli.explore',side_effect=ValueError('original-work')))
                code,folder=execute(self.args())
                report=json.loads((folder/'report.json').read_text())
                self.assertEqual(code,2);self.assertEqual(report['errors'],['original-work'])
                self.assertTrue(report['cleanup_status']['delete_confirmed'])
                self.assertTrue(report['cleanup_status']['server_stopped'])
                if already_stopped:
                    self.assertNotIn('cleanup_errors',report);lease.finish.assert_called_once()
                    self.assertFalse(report['cleanup_status']['quarantined'])
                    runtime.process.kill.assert_not_called()
                else:
                    self.assertEqual(report['cleanup_errors'],[dict(phase='server_shutdown',type='ValueError',
                                     reason='driver_server_shutdown_deadline')])
                    self.assertTrue(report['cleanup_status']['quarantined'])
                    self.assertTrue(report['cleanup_status']['watchdog_expired'])
                    lease.finish.assert_not_called();runtime.process.kill.assert_called_once()
