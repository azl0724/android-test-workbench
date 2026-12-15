"""Detached C slot accounting, synthetic enrollment only. No device or real grants."""
import ctypes
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
MAC = ROOT/'adapters/macos'

# Link into a temporary test library only. Neither object can satisfy the
# launcher's public-key verification or provide the Android ticket methods.
SOURCE = r'''
#include "station_custody.h"
#include <string.h>
#include <unistd.h>
static PyObject *requests;
static PyObject *reserve(PyObject *body, double deadline) {
    if (requests) { PyErr_SetString(PyExc_RuntimeError, "duplicate"); return NULL; }
    requests=Py_NewRef(body);
    return Py_BuildValue("(yO)", "not-a-proof", Py_Ellipsis);
}
static PyObject *cancel(PyObject *body, double deadline) {
    if (body!=requests) Py_RETURN_FALSE;
    Py_CLEAR(requests);
    Py_RETURN_TRUE;
}
const WBResourceAuthority WBEnrolledAuthority = {
    "0000000000000000000000000000000000000000000000000000000000000000",
    "test-slot", "no-key", reserve, cancel
};
static int redemptions;
int count_redemptions(void) { return redemptions; }
PyObject *WBConfirmRedemption(PyObject *body, PyObject *proof, PyObject *ticket, double end) {
    redemptions++;
    if (body!=requests || ticket!=Py_Ellipsis || !PyBytes_CheckExact(proof)) Py_RETURN_NONE;
    if (strstr(PyBytes_AS_STRING(body),"wrong-object")) return PyDict_New();
    if (strstr(PyBytes_AS_STRING(body),"deny")) Py_RETURN_FALSE;
    if (strstr(PyBytes_AS_STRING(body),"lost")) {
        PyErr_SetString(PyExc_TimeoutError,"missing reply");
        return NULL;
    }
    if (strstr(PyBytes_AS_STRING(body),"wait")) {
        Py_BEGIN_ALLOW_THREADS
        usleep(100000);
        Py_END_ALLOW_THREADS
    }
    return Py_NewRef(ticket);
}
'''


@unittest.skipUnless(sys.platform=='darwin' and sys.version_info[:2]==(3,12),'Mac CPython host')
class NativeSlotTests(unittest.TestCase):
    @staticmethod
    def port_factory(out):
        src=out/'slot.c'
        src.write_text(SOURCE)
        library=out/'isolated.so'
        subprocess.run(['/usr/bin/xcrun','clang','-bundle','-undefined','dynamic_lookup',
                        '-DWB_MANAGED_CUSTODIAN','-I'+str(MAC),'-I'+sysconfig.get_path('include'),
                        str(MAC/'station_custody.c'),str(src),'-o',str(library)],check=True,timeout=30)
        lib=ctypes.PyDLL(str(library))
        port=lib.WBNewCustodyPort
        port.redemptions=lib.count_redemptions
        port.restype=ctypes.py_object
        port.argtypes=[]
        return port

    def reservation(self,port,command,withdraw,window=None):
        from test_station_deployment import Station, enroll
        from workbench import station_deployment as dep
        from workbench.device_lease import DeviceLease
        from workbench.local_run_provider import prepare, serve_run
        from workbench.station_runtime import ManagedStation
        with ExitStack() as stack:
            root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
            host=enroll(stack,root,Station('healthy'))
            native=port()
            pool=stack.enter_context(ThreadPoolExecutor(1))
            cancellations=[]
            def cancel():
                result=pool.submit(plan.station.revoke_reservation,lease.key,lease.verification_key,end)
                cancellations.append(result)
                # The lease check and issuer still hold their respective locks.
                # Let them return as soon as cancellation is latched locally.
                while not plan.station.reservation.cancelled and time.monotonic()<end:
                    time.sleep(.001)
                self.assertTrue(plan.station.reservation.cancelled)
            sign,activate=host.authorize,host.activate
            def issue(body,end):
                host.token=native.authorize(body,end)
                if window=='redeem':return sign(body,end)
                if window=='issue':cancel()
                raise TimeoutError('lost issue reply')
            def redeem(body,signature,end):
                self.assertIs(native.activate(body,host.token,end),Ellipsis)
                ticket=activate(body,signature,end)
                cancel()
                self.assertTrue(cancellations[0].result(timeout=2))
                return ticket
            host.authorize=Mock(side_effect=issue)
            host.activate=redeem
            host.revoke_reservation=Mock(wraps=native.revoke_reservation)
            station=ManagedStation(host)
            lookup=host.imported.side_effect
            host.imported.side_effect=lambda name: station if name==dep._NAME else lookup(name)
            plan=prepare(dict(serial='synthetic',package='com.pengyou.cloneapp',data_scope='read_only',
                              schema='android-ui-device/1',authorization_ref=host.station.grant,
                              _invocation={'command':command},_task_digest='b'*64))
            lease=stack.enter_context(DeviceLease('synthetic',host.account.return_value))
            bind=lease.bind_station
            def check():
                identity=bind()
                # Initial binding, dispatch preparation, then final live check.
                if withdraw and lease.bind_station.call_count==3:host.proof=None
                if window=='check' and lease.bind_station.call_count==3:cancel()
                return identity
            lease.bind_station=Mock(side_effect=check)
            end=time.monotonic()+5
            with self.assertRaisesRegex(ValueError,'driver_run_provider_closed') as caught:
                with serve_run(plan,lease,end) as client:
                    with client.phase('reserve',dict(resource=lease.key,lease=lease.verification_key),
                                      'release',end):
                        self.fail('unexpected ticket')
            if window:
                self.assertEqual([f.result(timeout=2) for f in cancellations],[True])
            self.assertEqual(lease.bind_station.call_count,4 if window=='redeem' else 3)
            self.assertFalse(plan.station.issued.locked())
            self.assertEqual(host.activated,[command] if window=='redeem' else [])
            self.assertTrue(plan.station.reservation.cancelled)
            self.assertEqual(caught.exception.driver_provider_release['status'],'unconfirmed')
            return (host.authorize.call_count,host.revoke_reservation.call_count,station.phase,
                    [e['reason'] for e in getattr(caught.exception,'driver_cleanup_errors',[])])

    def test_reservation_cleanup(self):
        port=self.port_factory(Path(self.enterContext(tempfile.TemporaryDirectory())))
        for command in ('run','retest'):
            for withdraw in (True,False):
                with self.subTest(command=command,withdraw=withdraw):
                    count=int(not withdraw)
                    self.assertEqual(self.reservation(port,command,withdraw),(count,count,'revoked',[]))

    def test_coordinator_joins_same_cancellation(self):
        port=self.port_factory(Path(self.enterContext(tempfile.TemporaryDirectory())))
        for command in ('run','retest'):
            for window in ('check','issue','redeem'):
                with self.subTest(command=command,window=window):
                    count=int(window!='check')
                    self.assertEqual(self.reservation(port,command,False,window),(count,count,'revoked',[]))

    def stop_window(self,command,window,*,generation_ms=None,lost=False):
        from test_station_deployment import Station, enroll
        from workbench import station_deployment as dep
        from workbench.device_lease import DeviceLease
        from workbench.local_run_provider import prepare, serve_run
        from workbench.station_runtime import ManagedStation
        with ExitStack() as stack:
            root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
            native=self.port_factory(root)()
            host=enroll(stack,root,Station('healthy'))
            station=ManagedStation(host)
            lookup=host.imported.side_effect
            host.imported.side_effect=lambda name: station if name==dep._NAME else lookup(name)
            plan=prepare(dict(serial='synthetic',package='com.pengyou.cloneapp',data_scope='read_only',
                              schema='android-ui-device/1',authorization_ref=host.station.grant,
                              _invocation={'command':command},_task_digest='b'*64))
            lease=stack.enter_context(DeviceLease('synthetic',host.account.return_value))
            pool=stack.enter_context(ThreadPoolExecutor(2))
            stops=[]
            snapshots=[]
            stopping=threading.Event()
            joined=threading.Event()
            holders=[]
            def stop(budget):
                start=time.monotonic()
                stopping.set()
                try:
                    ok=plan.station.revoke_reservation(lease.key,lease.verification_key,start+budget)
                except TimeoutError:
                    if not lost:raise
                    ok=False
                except ValueError as exc:
                    if generation_ms is None:raise
                    ok=str(exc)
                return ok,round(1000*(time.monotonic()-start),1)
            def contend():
                f=pool.submit(stop,.030)
                time.sleep(.14)
                stops.append(f)
            commit=dep._ReleaseGeneration.commit
            def fence(release,end):
                commit(release,end)
                phase=getattr(dep._dispatch,'current',('delivery',))[0]
                if generation_ms is not None and release is plan.station.release and phase=='delivery':
                    generation=station.ticket.generation
                    if window in ('join','expire'):
                        held=threading.Event()
                        def hold():
                            with generation.sending(end):
                                held.set()
                                self.assertTrue(joined.wait(1))
                                time.sleep(generation_ms/1000)
                        holders.append(pool.submit(hold))
                        self.assertTrue(held.wait(1))
                        drain=generation.revoke_until
                        def observe(limit):
                            if not joined.is_set():
                                receipt=plan.station.reservation.cancellation
                                wait=receipt.done.wait
                                def waiting(timeout):
                                    joined.set()
                                    return wait(timeout)
                                receipt.done.wait=waiting
                                ready.set()
                            result=drain(limit)
                            if not result:time.sleep(.005)  # scheduling gap before deferred publication
                            return result
                        ready=threading.Event()
                        generation.revoke_until=observe
                        stops.append(pool.submit(stop,.030))
                        self.assertTrue(ready.wait(1))
                        with self.assertRaises(ValueError):
                            plan.station.revoke_reservation(lease.key,'other',end)
                        return  # coordinator joins while the first drain is still pending
                    with generation.sending(end):
                        f=pool.submit(stop,.030)
                        self.assertTrue(stopping.wait(1))
                        time.sleep(generation_ms/1000)
                    stops.append(f)
                    result=f.result(timeout=1)
                    receipt=plan.station.reservation.cancellation
                    snapshots.append((result,station.phase,receipt.confirmed,receipt.deferred,
                                      host.revoke_reservation.call_count))
                    with self.assertRaisesRegex(ValueError,'guest_service_changed'):
                        with generation.sending(end):self.fail('reopened generation')
                    with self.assertRaises(ValueError):
                        plan.station.revoke_reservation(lease.key,'other',end)
                    return
                if release is plan.station.release and phase==window:contend()
            stack.enter_context(patch.object(dep._ReleaseGeneration,'commit',fence))
            bind=lease.bind_station
            def check():
                identity=bind()
                if window=='lease' and lease.bind_station.call_count==3:contend()
                return identity
            lease.bind_station=Mock(side_effect=check)
            sign,activate=host.authorize,host.activate
            def issue(body,end):
                host.token=native.authorize(body,end)
                return sign(body,end)
            def redeem(body,signature,end):
                self.assertIs(native.activate(body,host.token,end),Ellipsis)
                ticket=activate(body,signature,end)
                if window in ('early','late'):
                    f=pool.submit(stop,.040)
                    stops.append(f)
                    f.result(timeout=1)
                    time.sleep(.070 if window=='late' else .005)
                return ticket
            host.authorize=issue
            host.activate=redeem
            def revoke(*args):
                ok=native.revoke_reservation(*args)
                if lost:raise TimeoutError('lost cancellation reply')
                return ok
            host.revoke_reservation=Mock(side_effect=revoke)
            end=time.monotonic()+(.65 if window=='expire' else 3)
            errors=[]
            delivered=False
            try:
                with serve_run(plan,lease,end) as client:
                    with client.phase('reserve',dict(resource=lease.key,lease=lease.verification_key),
                                      'release',end):
                        delivered=True
            except ValueError as exc:
                if window!='expire':self.assertEqual(str(exc),'driver_run_provider_closed')
                self.assertEqual(exc.driver_provider_release['status'],'unconfirmed')
                errors=[item['reason'] for item in getattr(exc,'driver_cleanup_errors',[])]
            self.assertEqual(delivered,plan.station.issued.locked())
            if window in ('join','expire'):
                self.assertTrue(joined.is_set())
                for holder in holders:holder.result(timeout=2)
                snapshots=[f.result(timeout=1) for f in stops]
            if generation_ms is not None:
                return (len(host.messages),len(host.activated),delivered,host.revoke_reservation.call_count,
                        station.phase,errors,snapshots)
            return (len(host.messages),len(host.activated),delivered,host.revoke_reservation.call_count,
                    errors,[f.result(timeout=1) for f in stops])

    def test_stop_intent_and_confirmation_deadlines(self):
        for command in ('run','retest'):
            for window in ('issue','redeem','delivery','lease','early','late','healthy'):
                with self.subTest(command=command,window=window):
                    *facts,stops=self.stop_window(command,window)
                    issued=int(window not in ('issue','lease'))
                    self.assertEqual(facts,[issued,int(issued and window!='redeem'),window=='healthy',
                                            int(issued and window!='healthy'),[]])
                    if window!='healthy':
                        (ok,elapsed),=stops
                        self.assertLess(elapsed,110)
                        if window in ('early','late'):self.assertTrue(ok)

    def test_generation_drain_budget(self):
        for command in ('run','retest'):
            for ms,lost in ((5,False),(140,False),(230,False),(5,True),(140,True)):
                with self.subTest(command=command,ms=ms,lost=lost):
                    *facts,snapshots=self.stop_window(command,'generation',generation_ms=ms,lost=lost)
                    self.assertEqual(facts,[1,1,False,1,'unconfirmed' if lost else 'revoked',
                                            ['driver_provider_revoke_unconfirmed'] if lost else []])
                    ((ok,elapsed),phase,confirmed,deferred,calls),=snapshots
                    self.assertLess(elapsed,110)
                    self.assertEqual((ok,confirmed,deferred,calls),
                                     (ms==5 and not lost,ms==5 and not lost,ms>30,int(ms==5)))
                    if deferred:self.assertEqual(phase,'draining')

    def test_concurrent_drain_handoff(self):
        for command in ('run','retest'):
            for ms,lost in ((5,False),(140,False),(230,False),(140,True),(750,False)):
                with self.subTest(command=command,ms=ms,lost=lost):
                    expired=ms==750
                    result=self.stop_window(command,'expire' if expired else 'join',
                                            generation_ms=ms,lost=lost)
                    issued,redeemed,delivered,calls,phase,errors,stops=result
                    self.assertEqual((issued,redeemed,delivered,calls),(1,1,False,int(not expired)))
                    self.assertEqual(phase,'draining' if expired else 'unconfirmed' if lost else 'revoked')
                    self.assertEqual(bool(errors),lost or expired)
                    self.assertEqual(stops[0][0],ms==5)

    def test_issuer_redemption_fence(self):
        with tempfile.TemporaryDirectory() as d, ThreadPoolExecutor(1) as pool:
            port=self.port_factory(Path(d))
            for mode in ('wrong-object','deny','lost','wait-expire','wait-cancel','healthy'):
                with self.subTest(mode=mode):
                    p=port()
                    claim=[0]*18
                    claim[8],claim[13],claim[14]='0'*64,'lease',mode
                    body=json.dumps(claim).encode()
                    end=time.monotonic()+2
                    proof=p.authorize(body,end)
                    before=port.redemptions()
                    limit=time.monotonic()+.04 if mode=='wait-expire' else end
                    result=pool.submit(p.activate,body,proof,limit)
                    def cancel():
                        return p.revoke_reservation(claim[8],claim[13],mode,end)
                    if mode=='wait-cancel':
                        while port.redemptions()==before and time.monotonic()<end:
                            time.sleep(.001)
                        self.assertFalse(result.done())
                        self.assertIs(cancel(),True)
                    if mode=='healthy':
                        self.assertIs(result.result(timeout=2),Ellipsis)
                    else:
                        with self.assertRaises(TimeoutError if mode=='lost' else ValueError):
                            result.result(timeout=2)
                    with self.assertRaises(ValueError):p.activate(body,proof,end)
                    self.assertEqual(port.redemptions(),before+1)
                    if mode!='wait-cancel':self.assertIs(cancel(),True)
                    with self.assertRaises(ValueError):cancel()

    def test_private_slot(self):
        with tempfile.TemporaryDirectory() as d:
            port=self.port_factory(Path(d))
            claim=[0]*18
            claim[8],claim[13],claim[14]='0'*64,'lease','nonce'
            body=json.dumps(claim).encode()
            for cancel_first in (True,False):
                p=port()
                self.assertEqual(p.enrollment(),(claim[8],'test-slot',b'no-key'))
                end=time.monotonic()+2
                with self.assertRaises(ValueError):p.authorize(body,end-3)
                token=p.authorize(body,end)
                with self.assertRaises(ValueError):p.authorize(body,end)
                with self.assertRaises(ValueError):p.activate(memoryview(body).tobytes(),token,end)
                with self.assertRaises(ValueError):p.activate(body,memoryview(token).tobytes(),end)
                with self.assertRaises(ValueError):p.activate(body,token,end+1)
                with self.assertRaises(ValueError):p.revoke_reservation(claim[8],'other','nonce',end)
                if not cancel_first:
                    self.assertIs(p.activate(body,token,end),Ellipsis)
                    with self.assertRaises(ValueError):p.activate(body,token,end)
                self.assertIs(p.revoke_reservation(claim[8],'lease','nonce',end),True)
                with self.assertRaises(ValueError):p.activate(body,token,end)
                with self.assertRaises(ValueError):p.revoke_reservation(claim[8],'lease','nonce',end)
