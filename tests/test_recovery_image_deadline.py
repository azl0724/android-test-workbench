"""Two deadline regressions through inspect-quarantine, without a real listener."""
import fcntl
import io
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack, redirect_stderr
from unittest.mock import MagicMock, patch

from workbench import recovery_listener as listener
from workbench.cli import main
from workbench.device_lease import DeviceLease
from workbench.reader_config import SCOPE


class DeadlineTests(unittest.TestCase):
    def test_no_dispatch_after_setup_and_no_lock_held_for_reaping(self):
        for mode in ('late_setup','pending_reap'):
            with self.subTest(mode=mode),tempfile.TemporaryDirectory() as tmp,patch.dict(os.environ,HOME=tmp):
                lease=DeviceLease('fixture')
                with lease:pass
                lock=next(lease.directory.glob('*.lock'))
                cfg=Path(tmp)/'cfg';cfg.write_text(json.dumps(dict(SCOPE,serial='fixture',sdk=tmp)));cfg.chmod(0o600)
                clock=[10.0];calls=[];waiter=threading.Event();release=threading.Event();done=threading.Event()
                def argv(pid):
                    if mode=='late_setup':clock[0]+=5
                    return ['isolated-fixture']
                real_popen=subprocess.Popen
                class Child:
                    killed=False
                    def __init__(self,kw):
                        self.proc=real_popen([sys.executable,'-I','-S','-c','import time;time.sleep(30)'],**kw)
                        self.stdout=self.proc.stdout
                    def communicate(self,timeout):
                        self_test.assertLessEqual(timeout,4)
                        clock[0]+=5
                        raise subprocess.TimeoutExpired('fixture',timeout)
                    def poll(self):return None
                    def kill(self):
                        self.proc.kill()
                        self.killed=True
                    def wait(self):
                        waiter.set()
                        release.wait(2)
                        self.proc.wait(timeout=1)
                        done.set()
                self_test=self
                def spawn(*a,**kw):
                    self.assertTrue(kw['close_fds'])
                    child=Child(kw);calls.append(child);return child
                with ExitStack() as s:
                    def mock(obj,name,**kw):return s.enter_context(patch.object(obj,name,**kw))
                    from workbench import lease_recovery as recovery
                    mock(recovery,'automation_listener_snapshot',return_value='fixture')
                    mock(recovery,'host_reader_snapshot',return_value={})
                    mock(listener.sys,'platform',new='darwin')
                    mock(listener,'_listener',return_value=('loopback_visible',(123,0,b'7')))
                    mock(listener,'_image_argv',side_effect=argv)
                    mock(listener.time,'monotonic',side_effect=lambda:clock[0])
                    mock(listener.subprocess,'Popen',side_effect=spawn)
                    mock(select,'kqueue',create=True,return_value=MagicMock())
                    for name in ('kevent','KQ_FILTER_PROC','KQ_EV_ADD','KQ_NOTE_EXEC','KQ_NOTE_EXIT'):
                        mock(select,name,create=True)
                    s.enter_context(redirect_stderr(io.StringIO()))
                    try:
                        self.assertEqual(main(['inspect-quarantine','--guest-read-config',str(cfg),
                                               '--observe-automation-process']),2)
                        with lock.open('rb') as free:fcntl.flock(free,fcntl.LOCK_EX|fcntl.LOCK_NB)
                        self.assertEqual(len(calls),int(mode=='pending_reap'))
                        if calls:
                            self.assertTrue(calls[0].killed and calls[0].stdout.closed)
                            self.assertTrue(waiter.wait(0.5))
                            self.assertFalse(done.is_set())
                    finally:
                        release.set()
                        for child in calls:
                            if not done.wait(1):
                                child.proc.kill();child.proc.wait(timeout=1)
                                self.fail('reaper did not finish')
                            self.assertLess(child.proc.returncode,0)
                r=json.loads(next(lease.directory.glob('*.reconcile.*')).read_bytes())
                self.assertEqual(r['current']['automation_process']['status'],'unobserved')
                self.assertEqual(r['decision'],'quarantine_retained')
