"""Local framing and ownership only. No signing, deployment or live issuer."""
import hashlib
import subprocess
import unittest

from workbench.station_runtime import _activation_frame
import test_station_selection as selection
import test_android_inventory as android
from local_station_fixture import Station


class TransferTests(unittest.TestCase):
    def test_two_bound_reads_spend_one_frame(self):
        self.transfer(False)

    def test_incompatible_read_never_retried(self):
        self.transfer(True)

    def test_no_frame_dispatch_after_revocation(self):
        f = selection.SelectionTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        frame = _activation_frame(b'intent', b'reservation', b'opaque')
        prior = f.ticket
        f.ticket = t = type(prior)(f.raw, f.key, prior.resource, prior.run_ns, prior.identity,
                                  activation=frame, original=prior.generation)
        self.assertTrue(t.ready(f.end))
        with f.select():
            self.assertTrue(t.bind(f.ep, f.sock, 7, f.end))
            f.raw.generation.revoke()
            with self.assertRaises(ValueError):
                t.installed(f.end)
            f.raw.installed_on.assert_not_called()

    def transfer(self, incompatible):
        f = selection.SelectionTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        station = Station('healthy')
        frame = _activation_frame(b'intent', b'reservation', b'opaque')
        t = f.ticket
        f.ticket = t = type(t)(f.raw, f.key, t.resource, t.run_ns, t.identity, activation=frame,
                               original=t.generation)
        self.assertTrue(t.ready(f.end))
        with f.select():
            self.assertTrue(t.bind(f.ep, f.sock, 7, f.end))
            if incompatible:
                f.raw.installed_on.side_effect = TypeError('old transport')
                with self.assertRaises(TypeError):
                    t.installed(f.end)
                with self.assertRaises(ValueError):
                    t.installed(f.end)
                self.assertEqual(f.raw.installed_on.call_count, 1)
                self.assertEqual(t.reads, 0)
            else:
                f.raw.installed_on.side_effect = lambda *a: station.measured_batch(*a[-2:])
                t.installed(f.end)
                t.installed(f.end)
                first, second = f.raw.installed_on.call_args_list
                self.assertEqual(first.args[:-2], (f.ep, f.sock, 7, f.key, frame))
                self.assertEqual(second.args[:-2], (f.ep, f.sock, 7, f.key))
                self.assertNotEqual(first.args[-2], second.args[-2])
            self.assertIsNone(t._activation)

    def test_ack_length(self):
        for bad in (None, b'', b'x'*1025, True, bytearray(b'x')):
            with self.assertRaises(ValueError):
                _activation_frame(b'a', b'b', bad)

    def test_android_worker_ingress(self):
        from observer_service_fixture import SERVICE_API
        f = android.InventoryTests()
        self.addCleanup(f.doCleanups)
        if getattr(type(f), '__unittest_skip__', False):
            self.skipTest('JDK needed')
        f.setUp()
        api = dict(SERVICE_API)
        api['content.Context'] = api['content.Context'].replace('public class Context {',
            '''public class Context {
               public android.content.res.AssetManager getAssets() {
                   return new android.content.res.AssetManager();
               }''')
        api['content.res.AssetManager'] = '''public class AssetManager {
            static public int opens;
            public java.io.InputStream open(String name) throws java.io.IOException {
                if (!"workbench/issuer.spki".equals(name)) throw new AssertionError();
                opens++;
                throw new java.io.FileNotFoundException();
            }
        }'''
        case = f.out/'Ingress.java'
        case.write_text('''package workbench.runner;
import android.content.Context;
import android.content.res.AssetManager;
public class Ingress {
    static byte[] decode(String data) {
        byte[] out = new byte[data.length()/2];
        for (int i=0; i<out.length; i++)
            out[i] = (byte)Integer.parseInt(data.substring(i*2,i*2+2),16);
        return out;
    }
    public static void main(String[] a) throws Exception {
        byte[] frame = decode(a[0]), expected = decode(a[1]);
        if (!java.util.Arrays.equals(ObserverActivation.extract(frame,expected),decode(a[2])))
            throw new AssertionError();
        for (int i : new int[]{0,4,36,69}) {
            byte[] other = frame.clone();
            other[i] ^= 1;
            try { ObserverActivation.extract(other,expected); throw new AssertionError(); }
            catch (IllegalStateException ok) {}
        }
        Context app = new Context();
        ObserverActivation owner = new ObserverActivation(app,expected,10000000L);
        try { owner.accept(frame); throw new AssertionError(); }
        catch (java.io.FileNotFoundException ok) {}
        try { owner.accept(frame); throw new AssertionError(); }
        catch (IllegalStateException ok) {}
        owner.close();
        ObserverActivation ended = new ObserverActivation(app,expected,10000000L);
        ended.close();
        try { ended.accept(frame); throw new AssertionError(); }
        catch (IllegalStateException ok) {}
        if (AssetManager.opens != 1) throw new AssertionError();
        // Owner withdrawal between registration and bind: no Context call.
        try {
            ObserverService.bindInventory(app,10000000L,binding -> binding.close());
            throw new AssertionError();
        } catch (IllegalStateException ok) {}
    }
}''')
        src = android.SRC
        android.run('javac','--release','8','-cp',f.out,'-d',f.out,
                    *f.watch_sources(ipc=True,extra=api),src/'FixedHelperInventory.java',
                    src/'OwnedPeerWatch.java', *sorted(src.glob('*/*.java')), case)
        data = b'body', b'proof', b'opaque'
        hashes = ''.join(hashlib.sha256(x).hexdigest() for x in data[:2])
        subprocess.run(['java','-cp',f.out,'workbench.runner.Ingress',
                        _activation_frame(*data).hex(), hashes, data[2].hex()],check=True,timeout=15)
