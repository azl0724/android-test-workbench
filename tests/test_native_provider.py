"""Non-authorizing custody controls. No keys, signatures or usable ticket."""
import ctypes
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile
import time
import unittest

from workbench import station_receipt

MAC = Path(__file__).resolve().parents[1]/'adapters/macos'


class ReceiptTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform=='darwin' and sys.version_info[:2]==(3,12),'Mac host')
    def test_product_link_without_enrollment(self):
        from test_observed_home import setup_case
        from workbench.cli import fingerprint
        with ExitStack() as stack:
            f=setup_case(stack)
            host=f.root/'host'
            subprocess.run([sys.executable,'-I','-S',MAC.parents[1]/'scripts/build_station_host.py',host],
                           capture_output=True,check=True,timeout=120)
            image=host/'workbench-host'
            symbols=subprocess.check_output(['/usr/bin/nm',image],text=True)
            self.assertIn(' T _WBConfirmRedemption\n',symbols)
            self.assertIn(' S _WBEnrolledAuthority\n',symbols)
            rule=dict(id='home',name='Home',steps=[{'expect':{'desc':'home'}}])
            rules=f.root/'review-rules'
            rules.write_text(json.dumps(dict(rules=[rule])))
            old=f.root/'review-old'
            old.write_text(json.dumps(dict(schema=1,package=f.package,issues=[
                dict(id='one',kind='business_assertion',rule_id='home')],
                rule_hashes={'home':fingerprint(rule)})))
            for command in ('run','retest'):
                out=f.root/command
                extra=(['--package',f.package,'--max-actions','0'] if command=='run'
                       else ['--issue','one','--report',old])
                result=subprocess.run([image,command,'--device-profile',f.p,'--task-config',f.t,
                                       '--output',out,'--rules',rules,*extra],cwd='/',
                                      env={'HOME':str(f.root)},capture_output=True,timeout=10)
                self.assertEqual(result.returncode,2)
                report,=out.glob('*/report.json')
                self.assertEqual(json.loads(report.read_bytes())['errors'],['station_custodian_not_linked'])
                self.assertFalse(any(out.glob('*-driver-private')))

    def test_exact_intent_and_operation(self):
        intent, proof = b'synthetic', b'not-a-signature'
        digest = hashlib.sha256(intent).hexdigest()
        cancel = station_receipt._message('cancel', intent, None)
        redeem = station_receipt._message('redeem', intent, proof)
        self.assertEqual(json.loads(cancel), ['workbench.custody-ack/1','cancel',digest,None])
        self.assertEqual(json.loads(redeem), ['workbench.custody-ack/1','redeem',digest,
                                              hashlib.sha256(proof).hexdigest()])
        self.assertNotEqual(redeem, station_receipt._message('redeem', intent+b' ', proof))
        for args in [('cancel',intent,proof), ('redeem',intent,None), ('other',intent,None)]:
            with self.assertRaises(ValueError):
                station_receipt._message(*args)

    @unittest.skipUnless(sys.platform=='darwin' and sys.version_info[:2]==(3,12),'Mac host')
    def test_missing_and_invalid_issuer(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            def build(name, options):
                path = root/(name+'.so')
                subprocess.run(['/usr/bin/xcrun','clang','-bundle','-undefined','dynamic_lookup',
                                '-DWB_MANAGED_CUSTODIAN','-I'+sysconfig.get_path('include'),
                                *options,MAC/'station_custody.c',MAC/'station_provider.c','-o',path],
                               check=True,timeout=30)
                lib = ctypes.PyDLL(str(path))
                lib.WBNewCustodyPort.restype = ctypes.py_object
                return lib
            empty = build('empty',[])
            self.assertEqual(empty.WBHasCustody(),0)
            with self.assertRaisesRegex(ValueError,'station_custody_unconfirmed'):
                empty.WBNewCustodyPort().enrollment()
            # Standalone failing exchange, never an input to build_station_host.
            (root/'station_enrollment_private.h').write_text(r'''
#define WB_RESOURCE_DIGEST "0000000000000000000000000000000000000000000000000000000000000000"
#define WB_GRANT "unusable"
#define WB_ISSUER_PEM "no-verifier"
#define WB_AUTHENTICATED_EXCHANGE unavailable
static int calls[3];
int count_op(int op) {return calls[op];}
static PyObject *unavailable(WBOperation op,PyObject *intent,PyObject *sig,PyObject *obj,double end) {
    calls[op]++;
    if (op==WB_RESERVE) return Py_BuildValue("(yO)","invalid",Py_Ellipsis);
    if (op==WB_CANCEL) Py_RETURN_TRUE;
    return PyBytes_FromString("invalid");
}
''')
            lib = build('invalid',['-DWB_PRIVATE_ENROLLMENT','-I'+folder])
            port = lib.WBNewCustodyPort()
            claim = [0]*18
            claim[8],claim[13],claim[14] = '0'*64,'lease','nonce'
            body = json.dumps(claim).encode()
            end = time.monotonic()+4
            proof = port.authorize(body,end)
            # Exercise native receipt checks in isolation. A real launcher
            # would already have rejected the invalid reservation signature.
            for _ in range(2):
                with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                    port.activate(body,proof,end)
                with self.assertRaises(ValueError):
                    port.revoke_reservation(claim[8],claim[13],claim[14],end)
            self.assertEqual([lib.count_op(i) for i in range(3)], [1,1,1])
