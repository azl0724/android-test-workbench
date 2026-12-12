"""Static, non-authorizing ABI checks. No signer, device or issuer."""
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile
import unittest

from scripts.build_station_host import MAC, ROOT, _compile, _file
from scripts.station_exchange import _Link, _literal, _object, prepare


class ExchangeBuildTests(unittest.TestCase):
    def test_public_checkout_reads_no_private_inputs(self):
        with self.assertRaisesRegex(ValueError,'station_exchange_release_policy_missing'):
            prepare(None)

    def test_header_is_data_only(self):
        data = b'line\n"\\#'
        encoded = _literal(data)
        self.assertEqual(encoded, '"' + ''.join(chr(92)+format(n,'03o') for n in data)+'"')
        for invalid in (b'', b'one\0two'):
            with self.assertRaises(ValueError):
                _literal(invalid)

    def test_non_object_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            obj = Path(tmp)/'exchange.o'
            obj.write_bytes(bytes(64))
            with self.assertRaises(ValueError):
                _object(obj)

    @unittest.skipUnless(sys.platform=='darwin' and sys.version_info[:2]==(3,12),'Mac host')
    def test_offline_link_with_inert_endpoint(self):
        # An error-only endpoint: no enrollment, key, authorization or ticket.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root/'host'
            r = subprocess.run([sys.executable,'-I','-S',ROOT/'scripts/build_station_host.py',
                                '--link-exchange',root/'absent',dest],capture_output=True,timeout=20)
            self.assertEqual((r.returncode,r.stderr.strip(),dest.exists()),
                             (2,b'station_exchange_release_policy_missing',False))
            source = root/'endpoint.c'
            source.write_text('''#include "station_exchange.h"
PyObject *WB_AUTHENTICATED_EXCHANGE(WBOperation op, PyObject *intent,
        PyObject *proof, PyObject *ticket, double end) {
    PyErr_SetString(PyExc_ValueError,"unavailable");
    return NULL;
}''')
            obj = root/'input.o'
            cc = ['/usr/bin/xcrun','clang','-arch','arm64','-I'+str(MAC),
                  '-I'+sysconfig.get_path('include'),'-I'+tmp]
            subprocess.run([*cc,'-c',source,'-o',obj],check=True,timeout=30)
            header = (b'#define WB_RESOURCE_DIGEST ((char[65]){0})\n'
                      b'#define WB_GRANT NULL\n#define WB_ISSUER_PEM NULL\n')
            policy = ROOT/'workbench/station_deployment.py'
            link = _Link({},header,obj.read_bytes(),_file(policy)[0])
            # Link the real embedded host but never run this ineligible image.
            worker = Path(sys.executable).resolve(strict=True)
            _compile(dest,ROOT,{},worker,_file(worker,worker=True)[0],link)
            print('unsigned non-enrolling ABI test only, sha256:',_file(dest)[0])
            self.assertEqual(dest.stat().st_mode & 0o777,0o600)
            self.assertNotIn(b'LC_CODE_SIGNATURE',subprocess.check_output(
                ['/usr/bin/otool','-l',dest],timeout=10))
            link.stage(root)
            link.check(root,dest,ROOT)
            (root/'exchange.o').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                link.check(root,dest,ROOT)
