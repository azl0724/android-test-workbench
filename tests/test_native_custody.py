"""Detached C slot accounting only. No host, actual grants, keys, signing or I/O."""
import ctypes
import json
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile
import time
import unittest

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
    def test_private_slot(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)
            src=out/'slot.c'
            src.write_text(SOURCE)
            library=out/'isolated.so'
            subprocess.run(['/usr/bin/xcrun','clang','-bundle','-undefined','dynamic_lookup',
                            '-DWB_MANAGED_CUSTODIAN','-I'+str(MAC),'-I'+sysconfig.get_path('include'),
                            str(MAC/'station_custody.c'),str(src),'-o',str(library)],check=True,timeout=30)
            mod=ctypes.PyDLL(str(library))
            port=mod.WBNewCustodyPort
            port.restype=ctypes.py_object
            port.argtypes=[]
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
