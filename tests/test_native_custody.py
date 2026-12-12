"""Detached C slot accounting, synthetic enrollment only. No device or real grants."""
import ctypes
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile
import time
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
MAC = ROOT/'adapters/macos'

# Link into a temporary test library only. Neither object can satisfy the
# launcher's public-key verification or provide the Android ticket methods.
SOURCE = r'''
#include "station_custody.h"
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
        port=ctypes.PyDLL(str(library)).WBNewCustodyPort
        port.restype=ctypes.py_object
        port.argtypes=[]
        return port

    def reservation(self,port,command,withdraw):
        from test_station_deployment import Station, enroll
        from workbench import station_deployment as dep
        from workbench.device_lease import DeviceLease
        from workbench.local_run_provider import prepare, serve_run
        from workbench.station_runtime import ManagedStation
        with ExitStack() as stack:
            root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
            host=enroll(stack,root,Station('healthy'))
            native=port()
            def lose_reply(body,end):
                native.authorize(body,end)
                raise TimeoutError('lost issue reply')
            host.authorize=Mock(side_effect=lose_reply)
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
                return identity
            lease.bind_station=Mock(side_effect=check)
            end=time.monotonic()+5
            with self.assertRaisesRegex(ValueError,'driver_run_provider_closed') as caught:
                with serve_run(plan,lease,end) as client:
                    with client.phase('reserve',dict(resource=lease.key,lease=lease.verification_key),
                                      'release',end):
                        self.fail('unexpected ticket')
            self.assertEqual(lease.bind_station.call_count,3)
            self.assertFalse(plan.station.issued.locked() or host.activated)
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
