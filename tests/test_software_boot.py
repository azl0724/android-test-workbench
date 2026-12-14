"""No signing, enrollment, listener, device, or credential lookup."""
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from workbench import software_boot as sw
from workbench.owner_activation import Boot
from workbench.deployment_identity import _stamp


class SoftwareTests(unittest.TestCase):
    def setUp(self):
        self.end=time.monotonic()+3
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.final=SimpleNamespace(digest='ab'*32,epoch=3,policy=('policy','scope'))
        self.boot=Boot(self.final,b'',self.end,software=True)

    def test_separate_mode_no_implicit_enrollment(self):
        self.assertIn(b'WBLA2',self.boot.body)
        self.assertIn(b'WBLA1',Boot(self.final,b'',self.end).body)
        self.assertIsNone(sw.enrolled(self.final.policy,'legacy',None,None,self.end))
        with self.assertRaises(ValueError):
            sw.enrolled(self.final.policy,sw.PREFIX+'scope',None,None,self.end)
        self.assertEqual(self.boot.state,'inactive')

    def test_local_receipt_ends_with_its_original_file(self):
        record=self.root/'response'
        record.write_bytes(b'opaque')
        obj=sw.Reservation.__new__(sw.Reservation)
        obj.response,obj.stamp,obj.start=record,_stamp(record),time.monotonic()
        obj.check(self.end)
        with self.assertRaises(ValueError):obj.check(time.monotonic()-1)
        other=self.root/'other'
        other.write_bytes(record.read_bytes())
        other.replace(record)
        with self.assertRaises(ValueError):obj.check(self.end)

    def test_no_response_or_stopped_never_consume(self):
        obj=sw.Reservation.__new__(sw.Reservation)
        obj.response=self.root/'absent'
        obj.start=time.monotonic()
        obj.consume=Mock(side_effect=AssertionError)
        issuer=SimpleNamespace(stage='redeem',activation=Mock(),lock=threading.Lock())
        with self.assertRaises(ValueError):obj.redeem(issuer,time.monotonic()+0.02)
        issuer.stage='cancel'
        with self.assertRaises(ValueError):obj.redeem(issuer,self.end)
        obj.consume.assert_not_called()

    def test_external_approval_must_survive_grant_preparation(self):
        self.final.current=Mock()
        for fault in ('withdraw','replace','close'):
            with self.subTest(fault=fault):
                boot=Boot(self.final,b'',self.end,software=True)
                boot.state='active'
                issuer=SimpleNamespace(activation=boot,stage='redeem',lock=threading.Lock(),
                                       body=b'fixture',_check=Mock(),roots=())
                r=sw.Reservation.__new__(sw.Reservation)
                r.start=time.monotonic()
                r.point=b'point'
                r.response=self.root/fault
                r.response.write_bytes(b'fixture')
                r.expected=r.commitments=b''
                r.consume=Mock(return_value=b'fixture-credential')
                callback=r.consume
                def prepare(cert):
                    if fault=='withdraw':r.response.unlink()
                    elif fault=='close':boot.close(self.end)
                    else:
                        tmp=self.root/'other'
                        tmp.write_bytes(r.response.read_bytes())
                        tmp.replace(r.response)
                    return b'prepared'
                with patch.object(sw,'check_pair',return_value=(bytes(209),b'')), \
                     patch.object(sw,'grant_body',prepare),self.assertRaises((ValueError,OSError)):
                    r.redeem(issuer,self.end)
                callback.assert_not_called()

    def test_binding_and_record_framing(self):
        for n in (0,7,73,255):
            with self.assertRaises(ValueError):sw.split(bytes(273)+bytes([n])+bytes(n),273)
        for n in (8,72):
            data=bytes(273)+bytes([n])+bytes(n)
            self.assertEqual(sw.split(data,273),(bytes(273),bytes(n),b''))
            with self.assertRaises(ValueError):sw.split(data[:-1],273)
        with self.assertRaises(ValueError):sw.prefix(self.final,bytes(32),bytes(64))

    def test_pending_revoke_without_grant(self):
        obj=sw.Reservation.__new__(sw.Reservation)
        obj.response=self.root/'absent'
        obj.start=time.monotonic()
        obj.consume=Mock(side_effect=AssertionError)
        issuer=SimpleNamespace(stage='redeem',activation=Mock(),lock=threading.Lock())
        def withdraw(_):
            with issuer.lock:
                issuer.stage='cancel'
        with patch.object(sw.time,'sleep',side_effect=withdraw):
            with self.assertRaises(ValueError):obj.redeem(issuer,self.end)
        obj.consume.assert_not_called()

    def test_structure_only_compact_carrier_and_original_binding(self):
        # Opaque lengths only. No signatures, production enrollment or I/O.
        owner=SimpleNamespace(boot=self.boot.id,body=b'claim',proof=b'reserve',
            plan=SimpleNamespace(final=self.final,policy=None,grant=None,public=None,
                                release=SimpleNamespace(proof=[None])))
        commitments=sw.digest(owner.body)+sw.digest(owner.proof)
        point=b'\x04'+b'x'*64
        cert=(sw.prefix(self.final,owner.boot,commitments)+bytes(range(32))+
              (60000).to_bytes(4,'big')+point+commitments)
        original=b'WBLA2'+bytes(32)+commitments+(1).to_bytes(8,'big')+cert
        for n in (8,72):
            placeholder=bytes([n])+bytes(n)
            wire=(original+placeholder+b'WBA2'+cert[4:]+placeholder+placeholder+
                  sw.grant_body(cert)+placeholder)
            self.assertLessEqual(len(wire),1133)
            with patch.object(sw,'enrolled',return_value=(point[:-1]+b'a',point[:-1]+b'b')), \
                 patch.object(sw.dep,'_verify') as boundary, \
                 patch.object(self.final,'current',create=True) as current:
                sw.verify_channel(owner,wire,self.end)
                self.assertEqual([a.args[1] for a in boundary.call_args_list],
                                 [original,b'WBA2'+cert[4:],cert,sw.grant_body(cert)])
                current.assert_called_once()
                for bad in (wire[:-1],wire+b'x',b'WBLA1'+wire[5:]):
                    with self.assertRaises(ValueError):sw.verify_channel(owner,bad,self.end)
                for field in ('boot','body','proof'):
                    with patch.object(owner,field,bytes(32)),self.assertRaises(ValueError):
                        sw.verify_channel(owner,wire,self.end)
                current.assert_called_once()

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'),'JDK')
    def test_mac_android_preimage_only(self):
        src=Path(__file__).resolve().parents[1]/'adapters/local_test'
        commitments=sw.digest(b'claim')+sw.digest(b'reservation')
        cert=(sw.prefix(self.final,self.boot.id,commitments)+bytes(range(32))+
              (60000).to_bytes(4,'big')+b'\x04'+b'x'*64+commitments)
        # Public structural bytes, deliberately not a key or a signed record.
        self.assertEqual(len(cert),273)
        self.assertEqual(len(sw.grant_body(cert)),100)
        hello=commitments[:32]+bytes.fromhex(self.final.digest)+(3).to_bytes(8,'big')+self.boot.id+bytes(97)
        header=b'WBLA2'+bytes(32)+commitments+bytes(8)+cert
        (self.root/'shape').write_bytes(hello+header)
        (self.root/'SystemClock.java').write_text(
            'package android.os; public class SystemClock { public static long elapsedRealtimeNanos(){return 1;} }')
        (self.root/'Pair.java').write_text("""
package workbench.runner;
import java.security.GeneralSecurityException;
import java.nio.file.*;
import java.util.Arrays;
public class Pair {
    public static void main(String[] args) throws Exception {
        byte[] raw=Files.readAllBytes(Paths.get("shape"));
        byte[] h=Arrays.copyOf(raw,201),g=Arrays.copyOfRange(raw,201,raw.length);
        byte[] cert=Arrays.copyOfRange(g,109,g.length);
        CarrierAdmission.checkBinding(cert,g,h);
        for (int i=32;i<104;i++) {
            h[i]^=1;
            try { CarrierAdmission.checkBinding(cert,g,h); throw new AssertionError(); }
            catch (GeneralSecurityException expected) {}
            h[i]^=1;
        }
        for (int i=37;i<101;i++) {
            g[i]^=1;
            try { CarrierAdmission.checkBinding(cert,g,h); throw new AssertionError(); }
            catch (GeneralSecurityException expected) {}
            g[i]^=1;
        }
    }
}
""")
        subprocess.run(['javac','--release','11','-d','.',src/'BootReviewV2.java',
                        src/'CarrierAdmission.java','SystemClock.java','Pair.java'],
                       cwd=self.root,timeout=30,check=True)
        subprocess.run(['java','-cp','.','workbench.runner.Pair'],cwd=self.root,timeout=15,check=True)
