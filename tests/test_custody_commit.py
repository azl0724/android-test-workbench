"""Real temporary lease; only the existing offline issuer test environment."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from test_station_deployment import Station, enroll
from workbench import station_deployment as dep
from workbench.device_lease import DeviceLease
from workbench.station_runtime import ManagedStation
from workbench.local_run_provider import prepare


@unittest.skipUnless(Path('/usr/bin/openssl').is_file(),'host verifier')
class CustodyCommitTests(unittest.TestCase):
    def exercise(self,case):
        with ExitStack() as stack:
            root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
            issuer=enroll(stack,root,Station('healthy'))
            station=ManagedStation(issuer)
            lookup=issuer.imported.side_effect
            issuer.imported.side_effect=lambda name: station if name==dep._NAME else lookup(name)
            plan=prepare(dict(serial='synthetic',package='com.pengyou.cloneapp',data_scope='read_only',
                              schema='android-ui-device/1',authorization_ref=issuer.station.grant,
                              _invocation={'command':'run'},_task_digest='b'*64)).station
            lease=stack.enter_context(DeviceLease('synthetic',issuer.account.return_value))
            limit=time.monotonic()+5
            entered,resume=threading.Event(),threading.Event()
            def pause():
                entered.set()
                if not resume.wait(3):raise AssertionError('unbounded wait')
            if case=='durable':
                claim=lease.verification_claim
                @contextmanager
                def gate(*args):
                    with claim(*args):yield
                    pause()
                lease.verification_claim=gate
            if case=='enrollment':
                read=issuer.enrollment
                def wait_read():
                    result=read()
                    if not entered.is_set():pause()
                    return result
                issuer.enrollment=wait_read
            if case in ('release','finish'):
                lock=station.lock
                class WaitBeforeCommit:
                    def __enter__(self):
                        if not entered.is_set() and issuer.image.call_count>2:pause()
                        lock.acquire()
                    def __exit__(self,*args):lock.release()
                station.lock=WaitBeforeCommit()
            if case in ('image','approval','grant'):
                sign=issuer.sign
                def change(data):
                    proof=sign(data)
                    if case=='image':issuer.image.return_value='c'*64
                    if case=='approval':issuer.proof=None
                    if case=='grant':issuer.station.grant='changed'
                    return proof
                issuer.sign=change
            with ThreadPoolExecutor(1) as pool:
                pending=pool.submit(plan.reserve,lease,limit)
                cancelled=None
                try:
                    if case in ('durable','enrollment','release','finish'):
                        self.assertTrue(entered.wait(2),case)
                        if case=='release':lease.release()
                        elif case=='finish':
                            lease.finish(cleanup_confirmed=True,transport_quarantined=False,server_stopped=True)
                        else:
                            try:cancelled=plan.revoke_reservation(lease.key,lease.verification_key,limit)
                            except ValueError:cancelled=False
                finally:resume.set()
                try:issued=pending.result() is not None
                except ValueError:issued=False
                self.assertEqual(plan.issued.locked(),issued)
                return (len(issuer.messages),len(issuer.activated),issued,cancelled)

    def test_issuer_commit(self):
        for case in ('durable','enrollment','release','finish','image','approval','grant','healthy'):
            with self.subTest(case=case):
                self.assertEqual(self.exercise(case),
                    (int(case in ('healthy','image','approval','grant')),int(case=='healthy'),
                     case=='healthy',True if case in ('durable','enrollment') else None))
