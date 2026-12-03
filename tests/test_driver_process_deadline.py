import subprocess
import sys
import threading
import time
import unittest
import tempfile
from pathlib import Path
from unittest.mock import Mock, MagicMock, patch
from workbench.driver_session import ProcessDeadline, owned_session


class ProcessDeadlineTests(unittest.TestCase):
    def child(self):
        p=subprocess.Popen([sys.executable,'-c','import sys;sys.stdin.buffer.read()'],stdin=subprocess.PIPE)
        def cleanup():
            if p.poll() is None:p.kill()
            p.wait(timeout=2);p.stdin.close()
        self.addCleanup(cleanup);return p

    def test_blocked_writer_does_not_hold_owned_process_past_deadline(self):
        p=self.child();blocked=threading.Event();release=threading.Event()
        def writer():blocked.set();release.wait(3)
        thread=threading.Thread(target=writer);thread.start()
        watchdog=ProcessDeadline(p,10)
        try:
            self.assertTrue(blocked.wait(1));watchdog.shorten(.1)
            p.wait(timeout=2)
            self.assertTrue(thread.is_alive());self.assertFalse(release.is_set())
            self.assertTrue(watchdog.expired);self.assertNotEqual(p.returncode,0)
        finally:
            watchdog.close();release.set();thread.join(2)

    def test_later_cleanup_call_never_extends_existing_deadline(self):
        p=self.child();watchdog=ProcessDeadline(p,.1)
        try:
            deadline=watchdog.deadline;watchdog.shorten(5)
            self.assertEqual(deadline,watchdog.deadline);p.wait(timeout=2)
            self.assertTrue(watchdog.expired)
        finally:watchdog.close()

    def test_disarm_preserves_healthy_process(self):
        p=self.child();watchdog=ProcessDeadline(p,.1);watchdog.close();time.sleep(.2)
        self.assertIsNone(p.poll());self.assertFalse(watchdog.expired)

    def test_owned_session_cleanup_intent_block_quarantines_after_storage_recovers(self):
        p=self.child();blocked=threading.Event();release=threading.Event();errors=[]
        runtime=MagicMock(process=p);runtime.__enter__.return_value=runtime
        def stop_runtime(*args):
            p.wait(timeout=2)
            return None  # Match ManagedAppium; never suppress the cleanup error.
        runtime.__exit__.side_effect=stop_runtime
        lease=MagicMock();lease.__enter__.return_value=lease
        journal=Mock()
        def persist(kind,**data):
            if kind=='intent' and data.get('category')=='cleanup':
                blocked.set();release.wait(3)
        journal.append.side_effect=persist
        http=Mock(quarantined=False,may_have_sent=True)
        def request(method,*args,**kwargs):
            if method=='POST':return {'value':{'sessionId':'fixture'}}
            journal.append('intent',category='cleanup')
            raise ValueError('cleanup_unconfirmed')
        http.request.side_effect=request
        with tempfile.TemporaryDirectory() as d:
            profile=dict(serial='synthetic-only',package='fixture.app',activity='.Main',system_port=8297,
                         runtime={k:d for k in ('runtime','candidate','node','sdk','java')})
            def run():
                try:
                    with owned_session(profile,dict(max_seconds=10,max_actions=10),Path(d),journal):pass
                except Exception as error:errors.append(str(error))
            with patch('workbench.driver_session.verify_preinstalled_helpers'), \
                 patch('workbench.driver_session.verify_code'),patch('workbench.driver_session.verify_toolchain'), \
                 patch('workbench.driver_session.ManagedAppium',return_value=runtime), \
                 patch('workbench.driver_session.DeviceLease',return_value=lease), \
                 patch('workbench.driver_session.DeadlineHTTP',return_value=http), \
                 patch('workbench.driver_session.CLEANUP_SECONDS',.1), \
                 patch('workbench.driver_session.record_final'):
                thread=threading.Thread(target=run);thread.start()
                try:
                    self.assertTrue(blocked.wait(1));p.wait(timeout=2)
                    self.assertTrue(thread.is_alive());self.assertFalse(release.is_set())
                finally:release.set();thread.join(3)
        self.assertFalse(thread.is_alive());self.assertEqual(errors,['cleanup_unconfirmed'])
        lease.finish.assert_not_called();self.assertTrue(http.quarantined)
        journal.append.assert_any_call('health',status='quarantined')
