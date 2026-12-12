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
from workbench.local_run_provider import prepare, serve_run


@unittest.skipUnless(Path('/usr/bin/openssl').is_file(),'host verifier')
class CustodyCommitTests(unittest.TestCase):
    def during_conversion(self,command,phase,change):
        with ExitStack() as stack:
            root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
            issuer=enroll(stack,root,Station('healthy'))
            station=ManagedStation(issuer)
            lookup=issuer.imported.side_effect
            issuer.imported.side_effect=lambda name: station if name==dep._NAME else lookup(name)
            plan=prepare(dict(serial='synthetic',package='com.pengyou.cloneapp',data_scope='read_only',
                              schema='android-ui-device/1',authorization_ref=issuer.station.grant,
                              _invocation={'command':command},_task_digest='b'*64))
            lease=stack.enter_context(DeviceLease('synthetic',issuer.account.return_value))
            limit=time.monotonic()+5
            convert=dep._key_identity
            entered=threading.Event()
            def gate(public,end):
                result=convert(public,end)
                if public==issuer.public and dep._dispatch.current[0]==phase:
                    entered.set()
                    changed.result(timeout=2)
                return result
            def replace():
                if not entered.wait(2):raise AssertionError('missed conversion')
                if change=='image':issuer.image.return_value='c'*64
                if change=='approval':issuer.proof=None
                if change in ('replace-image','replace-approval'):
                    path=issuer.paths[int(change=='replace-approval')]
                    copy=root/'replacement'
                    copy.write_bytes(path.read_bytes())
                    copy.replace(path)
            if change=='in-flight':
                activate=issuer.activate
                def withdraw(*args):
                    raw=activate(*args)
                    issuer.proof=None
                    return raw
                issuer.activate=withdraw
            with ThreadPoolExecutor(1) as pool,patch.object(dep,'_key_identity',gate):
                changed=pool.submit(replace)
                with serve_run(plan,lease,limit) as client:
                    try:
                        got=client.exchange('reserve',dict(resource=lease.key,lease=lease.verification_key),limit)
                    except ValueError as exc:
                        self.assertEqual(str(exc),'driver_run_provider_closed')
                        got=False
                    if got:self.assertTrue(client.exchange('release',{},limit))
                changed.result()
            return len(issuer.messages),len(issuer.activated),plan.station.issued.locked(),got,len(issuer.revoked)

    def test_release_generation(self):
        for command in ('run','retest'):
            for phase in ('issue','redeem'):
                for change in ('image','approval','replace-image','replace-approval','healthy'):
                    with self.subTest(command=command,phase=phase,change=change):
                        healthy=change=='healthy'
                        self.assertEqual(self.during_conversion(command,phase,change),
                            (int(healthy or phase=='redeem'),int(healthy),healthy,healthy,
                             int(not healthy and phase=='redeem')))
            with self.subTest(command=command,phase='delivery'):
                self.assertEqual(self.during_conversion(command,'redeem','in-flight'),
                                 (1,1,False,False,1))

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
