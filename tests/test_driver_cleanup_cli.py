import json
from helper_terminal_fixture import owned_end
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, MagicMock, patch

from workbench.cli import execute, parser
from workbench.driver_session import owned_session


class CleanupCliTests(unittest.TestCase):
    def test_first_error_and_cleanup_error_are_separate_in_formal_report(self):
        cases=[('work',ValueError('first-work'),{'value':None},2,True),
               ('cleanup',None,TimeoutError('cleanup-timeout'),2,False),
               ('both-timeout',ValueError('first-work'),TimeoutError('cleanup-timeout'),2,False),
               ('both-ack',ValueError('first-work'),{'value':'bad'},2,False),
               ('clean',None,{'value':None},0,True)]
        for name,first,reply,expected,clean in cases:
            with self.subTest(name=name),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp);profile=dict(serial='synthetic',package='fixture.app',activity='.Main',
                    system_port=8297,runtime={k:tmp for k in ('runtime','candidate','sdk','node','java')})
                lease=MagicMock();lease.__enter__.return_value=lease
                runtime=MagicMock();runtime.__enter__.return_value=runtime;runtime.process.poll.return_value=0
                lease.verification_key='fixture-lease';runtime.url='fixture-endpoint'
                http=Mock(quarantined=False,may_have_sent=True)
                http.cleanup_exchange=('/session/synthetic','a'*32,'http-2',200)
                http.request.side_effect=[{'value':{'sessionId':'synthetic'}},reply]
                class Device:
                    metadata={}
                    def __enter__(self):
                        self.context=owned_session(profile,dict(max_seconds=3,max_actions=10),root,Mock())
                        self.context.__enter__();return self
                    def __exit__(self,*exc):return self.context.__exit__(*exc)
                args=parser().parse_args(['run','--package','fixture.app','--output',str(root/'out')])
                with patch('workbench.driver_session.verify_code'),patch('workbench.driver_session.verify_toolchain'), \
                     patch('workbench.driver_session.verify_preinstalled_helpers'), \
                     patch('workbench.driver_session.trusted_receipt',side_effect=owned_end), \
                     patch('workbench.driver_session.DeviceLease',return_value=lease), \
                     patch('workbench.driver_session.ManagedAppium',return_value=runtime), \
                     patch('workbench.driver_session.DeadlineHTTP',return_value=http), \
                     patch('workbench.driver_session.record_final'), \
                     patch('workbench.cli.explore',side_effect=first,
                           return_value=dict(pages=[{'id':'H','title':'Home'}],coverage=[],issues=[])):
                    code,folder=execute(args,lambda *a,**kw:Device())
                data=json.loads((folder/'report.json').read_text())
                self.assertEqual(code,expected)
                if first:self.assertEqual(data['errors'],['first-work'])
                if not clean:
                    lease.finish.assert_not_called()
                    self.assertEqual(data['cleanup_errors'][0]['phase'],'session_delete')
                else:lease.finish.assert_called_once()
