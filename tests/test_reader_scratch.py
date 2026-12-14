"""Host-only disposal, independent from device lifecycle decisions."""
import fcntl
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from local_station_fixture import Station
from workbench.device_lease import DeviceLease
from workbench.local_run_provider import Preparation, serve_run
from workbench.reader_scratch import ReaderScratch


class ScratchTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.scratch=ReaderScratch(self.root)
        self.other=self.root/'installation'
        self.other.mkdir()
        (self.other/'keep').write_bytes(b'original')

    def build(self):
        core=self.scratch.create()
        core.mkdir()
        (core/'probe').write_bytes(b'owned')
        (core/'deps').symlink_to(self.other,target_is_directory=True)
        self.scratch.seal()
        return core

    def test_dispose_only_owned(self):
        with self.scratch:
            core=self.build()
        self.assertFalse(core.parent.exists())
        self.assertEqual(list(self.root.iterdir()),[self.other])
        self.assertEqual((self.other/'keep').read_bytes(),b'original')

    def test_swapped_root_not_adopted(self):
        with self.assertRaisesRegex(ValueError,'reader_cleanup_failed'), self.scratch:
            core=self.build()
            core.parent.rename(self.root/'moved')
            core.parent.symlink_to(self.other,target_is_directory=True)
        self.assertTrue((self.root/'moved/reader/probe').exists())
        self.assertTrue((self.other/'keep').exists())
        self.assertTrue((self.root/self.scratch.marker).exists())

    def test_timeout_retains_attribution_and_primary(self):
        started,release,done=threading.Event(),threading.Event(),threading.Event()
        close=self.scratch._close
        def finish():
            close()
            done.set()
        def stalled(*args,**kwargs):
            started.set()
            release.wait(3)
            raise OSError('private path')
        self.scratch.budget=.15
        with patch.object(self.scratch,'_close',finish), patch('os.unlink',stalled):
            try:
                with self.assertRaisesRegex(ValueError,'primary') as caught, self.scratch:
                    core=self.build()
                    start=time.monotonic()
                    raise ValueError('primary')
                self.assertLess(time.monotonic()-start,1)
                self.assertTrue(started.is_set())
                self.assertEqual(caught.exception.driver_cleanup_errors,
                    [dict(phase='reader_cleanup',type='TimeoutError',reason='reader_cleanup_pending')])
            finally:
                release.set()
                self.assertTrue(done.wait(2))
        self.assertTrue(core.exists())
        self.assertTrue((self.root/self.scratch.marker).exists())

    def test_delay_past_station_deadline(self):
        station=Station('healthy')
        plan=Preparation(station,station.resource,station.grant,os.getpid(),threading.get_ident())
        locks=self.root/'leases'
        lease=DeviceLease('synthetic',locks)
        unlink=os.unlink
        samples=[]
        def slow(name,**kwargs):
            if name=='probe':
                time.sleep(max(0,end+.125-time.monotonic()))
                with next(locks.glob('*.lock')).open('rb') as lock:
                    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    samples.append((station.events.copy(),lease.acquired))
            return unlink(name,**kwargs)
        end=time.monotonic()+.4
        with patch('os.unlink',slow), self.assertRaisesRegex(ValueError,'primary') as caught:
            with self.scratch,lease,serve_run(plan,lease,end) as channel:
                with channel.phase('reserve',dict(resource=lease.key,lease=lease.verification_key),'release',end):
                    channel.exchange('ready',{},end)
                    self.build()
                    raise ValueError('primary')
        self.assertEqual(caught.exception.driver_provider_release,{'status':'confirmed'})
        self.assertEqual(samples,[(['reserve','release'],False)])
        self.assertFalse(getattr(caught.exception,'driver_cleanup_errors',[]))
        with self.assertRaisesRegex(ValueError,'device_quarantined'),DeviceLease('synthetic',locks):
            self.fail('unexpected admission')
