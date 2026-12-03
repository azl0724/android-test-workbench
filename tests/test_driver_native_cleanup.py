import json
from unittest.mock import Mock,MagicMock,patch
import unittest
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
                runtime=MagicMock();runtime.__enter__.return_value=runtime;runtime.process.poll.return_value=0
                http=Mock(quarantined=False,may_have_sent=True)
                http.request.side_effect=[{'value':{'sessionId':'synthetic-session'}},cleanup]
                with patch('workbench.driver_session.verify_code'),patch('workbench.driver_session.verify_toolchain'), \
                     patch('workbench.driver_session.verify_preinstalled_helpers'), \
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
