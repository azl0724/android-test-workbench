"""Local framing and ownership only. No signing, deployment or live issuer."""
import hashlib
from concurrent.futures import ThreadPoolExecutor
import subprocess
import threading
import time
import unittest

from workbench.station_runtime import _activation_frame
from workbench.helper_admission import PACKAGES
import test_station_selection as selection
import test_android_inventory as android
from local_station_fixture import Station


class TransferTests(unittest.TestCase):
    def bound(self):
        f = selection.SelectionTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        frame = _activation_frame(b'intent', b'reservation', b'opaque')
        prior = f.ticket
        f.ticket = t = type(prior)(f.raw, f.key, prior.resource, prior.run_ns, prior.identity,
                                  activation=frame, original=prior.generation)
        self.assertTrue(t.ready(f.end))
        self.enterContext(f.select())
        self.assertTrue(t.bind(f.ep, f.sock, 7, f.end))
        return f, frame

    def test_redeemed_observer_teardown_only_after_withdrawal(self):
        for changed in (False,True):
            f,_=self.bound()
            def receive(*args):
                args[-3]()
                return Station('healthy').measured_batch(*args[-2:])
            f.raw.installed_on.side_effect=receive
            f.ticket.installed(f.end)
            f.raw.close_observer.return_value=True
            f.raw.generation.revoke()
            if changed:f.sock.close()
            for _ in range(2):
                with self.assertRaises(ValueError):f.ticket.unbind(f.end)
            self.assertEqual(f.raw.close_observer.call_count,int(not changed))
            self.assertEqual(f.ticket.observer_pending,changed)
            f.raw.release.assert_not_called()
            f.raw.launch_peer.assert_not_called()

    def test_inventory_failure_drains_once(self):
        for second in (False,True):
            for confirmed in (False,True):
                f,_=self.bound()
                f.raw.close_observer.return_value=confirmed
                def receive(*args):
                    if len(args)==7:
                        args[-3]()
                        if second:return Station('healthy').measured_batch(*args[-2:])
                    raise ValueError('inventory_primary')
                f.raw.installed_on.side_effect=receive
                if second:f.ticket.installed(f.end)
                with self.assertRaisesRegex(ValueError,'inventory_primary'):
                    f.ticket.installed(f.end)
                f.raw.close_observer.assert_called_once()
                self.assertEqual(f.ticket.observer_pending,not confirmed)
                self.assertEqual(f.ticket.observer_receipt,'confirmed' if confirmed else 'unknown')
                if not confirmed:
                    self.assertEqual(f.ticket.cleanup_failure['phase'],'observer_close')
                    with self.assertRaises(ValueError):f.ticket.unbind(f.end)
                f.raw.close_observer.assert_called_once()

    def test_registered_owner_withdrawal_at_inventory(self):
        import socket
        from workbench.owner_activation import retain
        from test_boot_identity import BootTests
        for second in (False,True):
            f,_=self.bound()
            g=BootTests()
            self.addCleanup(g.doCleanups)
            g.setUp()
            g.activate()
            stop=threading.Event()
            a,b=socket.socketpair()
            with a,b:
                a.sendall(g.boot.register(a,b'intent',f.end))
                retain(b,b'intent',f.ticket.generation,g.final,f.end,withdraw=stop.set)
            def receive(*args):
                if len(args)==7:
                    args[-3]()
                    if second:return Station('healthy').measured_batch(*args[-2:])
                g.boot.close(f.end)
                self.assertTrue(g.boot.confirmed.is_set() and stop.is_set())
                raise ValueError('inventory_primary')
            f.raw.installed_on.side_effect=receive
            f.raw.close_observer.return_value=False
            if second:f.ticket.installed(f.end)
            with self.assertRaisesRegex(ValueError,'inventory_primary'):
                f.ticket.installed(f.end)
            with self.assertRaises(ValueError):f.ticket.unbind(f.end)
            f.raw.close_observer.assert_called_once()
            self.assertEqual(f.ticket.cleanup_failure['phase'],'observer_close')
            self.assertEqual(f.ticket.observer_receipt,'unknown')
            f.raw.release.assert_not_called()

    def test_withdraw_while_waiting_to_accept(self):
        self.race(False)

    def record(self, classes=None, fault=None):
        f, frame = self.bound()
        out = []
        replies = []
        def receive(*args):
            challenge, end = args[-2:]
            if not replies:
                take = args[-3]
                record = take(inventory_record=True)
                self.assertEqual(record, b'WBI1'+bytes.fromhex(challenge)
                                 +len(frame).to_bytes(2,'big')+frame)
                out.append((record.hex(),challenge))
                with self.assertRaises(ValueError):
                    take()
                with self.assertRaises(ValueError):
                    take(inventory_record=True)
            else:
                self.assertEqual(len(args),6)
                record = replies[0]
            batch, grants = Station('healthy').measured_batch(challenge,end)
            previous = hashlib.sha256(record).digest()
            ordinal = len(replies)+1
            wire = b'WBO1'+bytes([ordinal])+previous+bytes.fromhex(challenge)
            values = []
            for name in PACKAGES:
                row = batch['components'][name]
                values.extend([str(row['version_code']),row['signer_sha256'],row['installed_apk_sha256s'][0]])
                wire += row['version_code'].to_bytes(8,'big') + bytes.fromhex(''.join(values[-2:]))
            if classes:
                actual = subprocess.check_output(['java','-cp',classes,'workbench.runner.Ingress',
                    'project',str(ordinal),previous.hex(),challenge,*values],timeout=3)
                self.assertEqual(actual,wire)
                wire = actual
            replies.append(wire)
            if ordinal==2:
                if fault=='mapping': return batch,grants
                if fault=='short': return wire[:-1],grants
                if fault=='extra': return wire+b'x',grants
                if fault=='grant': return wire,{}
                if fault=='stop': f.raw.generation.revoke()
                if type(fault) is int:
                    wire = wire[:fault]+bytes([wire[fault]^1])+wire[fault+1:]
            return wire,grants
        f.raw.installed_on.side_effect = receive
        f.ticket.installed(f.end)
        self.assertEqual(f.ticket.reads,1)
        if fault is None:
            f.ticket.installed(f.end)
            self.assertEqual(f.ticket.reads,2)
            self.assertIsNone(f.ticket._inventory_link)
        else:
            for _ in range(2):
                with self.assertRaises(ValueError):
                    f.ticket.installed(f.end)
            self.assertEqual(f.ticket.reads,1)
            self.assertIsNone(f.ticket.watch)
        self.assertEqual(len(replies),2)
        self.assertEqual(len(out),1)
        return out[0]

    def test_inventory_record(self):
        self.record()

    def test_record_chain_and_no_downgrade(self):
        for bad in ('mapping','short','extra','grant','stop',0,4,5,37,69,77,109):
            with self.subTest(bad=bad):
                self.record(fault=bad)

    def test_inventory_record_after_stop(self):
        f, _ = self.bound()
        def receive(*args):
            f.raw.generation.revoke()
            args[-3](inventory_record=True)
            self.fail('unexpected record')
        f.raw.installed_on.side_effect = receive
        with self.assertRaises(ValueError):
            f.ticket.installed(f.end)
        self.assertIsNone(f.ticket._activation)
        self.assertEqual(f.ticket.reads,0)

    def test_withdraw_after_accept_before_reply(self):
        self.race(True)

    def race(self, accepted):
        f, frame = self.bound()
        waiting, resume = threading.Event(), threading.Event()
        received = []
        def receive(*args):
            take, challenge, end = args[-3:]
            if accepted:
                received.append(take())
            waiting.set()
            self.assertTrue(resume.wait(2))
            if not accepted:
                received.append(take())
            return Station('healthy').measured_batch(challenge,end)
        f.raw.installed_on.side_effect = receive
        with ThreadPoolExecutor(2) as pool:
            result = pool.submit(f.ticket.installed, f.end)
            try:
                self.assertTrue(waiting.wait(1))
                pool.submit(f.raw.generation.revoke).result(timeout=1)
            finally:
                resume.set()
            with self.assertRaises(ValueError):
                result.result(timeout=1)
        self.assertEqual(received, [frame] if accepted else [])
        self.assertEqual((f.ticket.reads, f.ticket.inventory), (0, None))
        self.assertIsNone(f.ticket._activation)
        with self.assertRaises(ValueError):
            f.ticket.installed(f.end)
        self.assertEqual(f.raw.installed_on.call_count, 1)

    def test_endpoint_stop_and_expiry_before_take(self):
        for stop in (True, False):
            with self.subTest(stop=stop):
                f, _ = self.bound()
                def receive(*args):
                    if stop:
                        f.ep.generation.revoke()
                    else:
                        from unittest.mock import patch
                        with patch.object(time, 'monotonic', return_value=f.end):
                            args[-3]()
                    args[-3]()
                    self.fail('unexpected delivery')
                f.raw.installed_on.side_effect = receive
                with self.assertRaises(ValueError):
                    f.ticket.installed(f.end)
                self.assertEqual(f.ticket.reads, 0)

    def test_missing_accept_and_retained_callback(self):
        f, _ = self.bound()
        f.raw.installed_on.side_effect = lambda *a: Station('healthy').measured_batch(*a[-2:])
        with self.assertRaises(ValueError):
            f.ticket.installed(f.end)
        with self.assertRaises(ValueError):
            f.raw.installed_on.call_args.args[-3]()
        self.assertIsNone(f.ticket.inventory)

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
                received = []
                def read(*args):
                    if len(args)==7:
                        take = args[-3]
                        received.append(take())
                        with self.assertRaises(ValueError):
                            take()
                    return station.measured_batch(*args[-2:])
                f.raw.installed_on.side_effect = read
                t.installed(f.end)
                t.installed(f.end)
                first, second = f.raw.installed_on.call_args_list
                self.assertEqual(first.args[:-3], (f.ep, f.sock, 7, f.key))
                self.assertEqual(received, [frame])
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
        api['os.CancellationSignal'] = '''public final class CancellationSignal {
            public interface OnCancelListener { void onCancel(); }
            private OnCancelListener listener;
            private boolean cancelled;
            public boolean isCanceled() { return cancelled; }
            public void setOnCancelListener(OnCancelListener value) {
                listener=value;
                if(cancelled) listener.onCancel();
            }
            public void cancel() {
                cancelled=true;
                if(listener!=null) listener.onCancel();
            }
        }'''
        api['app.Application'] = 'public class Application extends android.content.Context { public void onCreate() {} }'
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
import java.nio.ByteBuffer;
import android.os.SystemClock;
public class Ingress {
    static final String challenge = new String(new char[64]).replace((char)0,'a');
    interface Op { void run() throws Exception; }
    static void denied(Op op) throws Exception {
        try { op.run(); throw new AssertionError(); }
        catch (IllegalStateException | java.nio.channels.ClosedChannelException ok) {}
    }
    static byte[] decode(String data) {
        byte[] out = new byte[data.length()/2];
        for (int i=0; i<out.length; i++)
            out[i] = (byte)Integer.parseInt(data.substring(i*2,i*2+2),16);
        return out;
    }
    public static void main(String[] a) throws Exception {
        if (a[0].equals("deleted")) {
            System.out.write(ActivationDelivery.deletionFrame(challenge,"G","inner"));
            return;
        }
        if (a[0].equals("project")) {
            java.util.Map<String,Object> batch = new java.util.HashMap<>();
            java.util.Map<String,Object> rows = new java.util.HashMap<>();
            int index = 4;
            for (String name : new String[]{"io.appium.uiautomator2.server",
                    "io.appium.uiautomator2.server.test","io.appium.settings"}) {
                java.util.Map<String,Object> row = new java.util.HashMap<>();
                row.put("version_code", Long.valueOf(a[index++]));
                row.put("signer_sha256", a[index++]);
                row.put("installed_apk_sha256s",java.util.Collections.singletonList(a[index++]));
                rows.put(name,row);
            }
            batch.put("challenge",a[3]);
            batch.put("components",rows);
            ActivationDelivery.Observation obs =
                new ActivationDelivery.Observation(batch,a[1].equals("2"),decode(a[2]));
            ByteBuffer bytes = obs.record();
            if (obs.batch!=batch || !bytes.isReadOnly() || bytes.remaining()!=285)
                throw new AssertionError();
            byte[] wire = new byte[285];
            bytes.get(wire);
            System.out.write(wire);
            System.out.flush();
            return;
        }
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
        ObserverApplication process = new ObserverApplication();
        try { process.reserve(expected,10000000L); throw new AssertionError(); }
        catch (IllegalStateException ok) {}
        process.onCreate();
        ObserverApplication.Attempt reservation = process.reserve(expected,10000000L);
        try { process.reserve(expected,10000000L); throw new AssertionError(); }
        catch (IllegalStateException ok) {}
        denied(() -> reservation.secondInventory(challenge,1000000L));
        ObserverApplication.Attempt.Ingress sink = reservation.receive(challenge,1000000L);
        denied(() -> reservation.receive(challenge,1000000L));
        ByteBuffer prefix = ByteBuffer.allocateDirect(5);
        prefix.put(frame,0,5);
        prefix.flip();
        if (sink.write(prefix) != 5) throw new AssertionError();
        prefix.put(0,(byte)0);
        sink.write(ByteBuffer.wrap(frame,5,frame.length-5).asReadOnlyBuffer());
        try { sink.finish(); throw new AssertionError(); }
        catch (java.io.FileNotFoundException ok) {}
        try { reservation.observed(); throw new AssertionError(); }
        catch (IllegalStateException ok) {}
        denied(() -> sink.finish());
        denied(() -> sink.write(ByteBuffer.wrap(frame)));
        reservation.close();
        for (String mode : new String[]{"abort","withdraw","overflow","wrong","trailing",
                                       "short","lateWrite","lateFinish"}) {
            ObserverApplication app2 = new ObserverApplication();
            app2.onCreate();
            ObserverApplication.Attempt t = app2.reserve(expected,SystemClock.now+10000000L);
            long start = SystemClock.now;
            ObserverApplication.Attempt.Ingress channel = t.receive(challenge,10000L);
            byte[] message = frame.clone();
            if (mode.equals("wrong")) message[36] ^= 1;
            channel.write(ByteBuffer.wrap(message,0,message.length-(mode.equals("short")?1:0)));
            switch (mode) {
                case "abort": channel.close(); break;
                case "withdraw": t.close(); break;
                case "overflow": denied(() -> channel.write(ByteBuffer.allocate(1095))); break;
                case "lateWrite":
                    SystemClock.now = start+10001L;
                    denied(() -> channel.write(ByteBuffer.allocate(1))); break;
                case "lateFinish": SystemClock.now = start+10001L; break;
                case "trailing": channel.write(ByteBuffer.allocate(1)); break;
            }
            denied(() -> channel.finish());
            if (channel.isOpen()) throw new AssertionError();
            denied(() -> t.receive(challenge,10000L));
            denied(() -> t.secondInventory(challenge,10000L));
            denied(() -> t.observed());
            t.close();
        }
        if (AssetManager.opens != 2) throw new AssertionError();
        for (String mode : new String[]{"before","during","late","mismatch","size",
                                        "magic","short","closed","complete"}) {
            ObserverApplication worker = new ObserverApplication();
            worker.onCreate();
            byte[] record = decode(a[3]);
            byte[] independent = decode(a[5]);
            ObserverApplication.Attempt t = worker.reserve(independent,SystemClock.now+10000000L);
            android.os.CancellationSignal signal = new android.os.CancellationSignal();
            long cutoff = SystemClock.now+10000L;
            if (mode.equals("before")) {
                signal.cancel();
                denied(() -> new ActivationDelivery(t,a[4],cutoff,signal));
                denied(() -> t.receive(challenge,1000L));
                continue;
            }
            ActivationDelivery delivery = new ActivationDelivery(t,a[4],cutoff,signal);
            ByteBuffer msg = ByteBuffer.allocateDirect(record.length+1);
            msg.position(1);
            msg.put(record);
            msg.position(1);
            switch(mode) {
                case "during": signal.cancel(); break;
                case "late": SystemClock.now=cutoff; break;
                case "mismatch": msg.put(5,(byte)(msg.get(5)^1)); break;
                case "size": msg.put(38,(byte)(msg.get(38)^1)); break;
                case "magic": msg.put(1,(byte)0); break;
                case "short": msg.limit(msg.limit()-1); break;
                case "closed": delivery.close(); break;
            }
            if (mode.equals("complete")) {
                try { delivery.deliver(msg.asReadOnlyBuffer()); throw new AssertionError(); }
                catch (java.io.FileNotFoundException unenrolled) {}
            } else denied(() -> delivery.deliver(msg));
            denied(() -> delivery.deliver(msg));
            denied(() -> t.observed());
            signal.cancel();
            delivery.close();
        }
        if (AssetManager.opens != 3) throw new AssertionError();
        // Application admission precedes runner availability. No enrolled key
        // is installed here, so even a complete message must stop at the asset.
        for (String mode : new String[]{"closed","expired","lost","complete"}) {
            ObserverApplication app3 = new ObserverApplication();
            app3.onCreate();
            long until = SystemClock.now + 10000000L;
            long cutoff = SystemClock.now + 10000L;
            android.os.CancellationSignal signal = new android.os.CancellationSignal();
            ActivationDelivery delivery = app3.openInventory(decode(a[5]),until,a[4],cutoff,signal);
            denied(() -> app3.openInventory(decode(a[5]),until,a[4],cutoff,signal));
            denied(() -> delivery.takeObserved(null,null));
            denied(() -> delivery.second(challenge,cutoff));
            if (mode.equals("closed")) delivery.close();
            if (mode.equals("expired")) SystemClock.now=cutoff;
            if (mode.equals("lost")) signal.cancel();
            ByteBuffer record = ByteBuffer.wrap(decode(a[3]));
            if (mode.equals("complete")) {
                try { delivery.deliver(record); throw new AssertionError(); }
                catch (java.io.FileNotFoundException unenrolled) {}
            } else denied(() -> delivery.deliver(record));
            denied(() -> delivery.deliver(record));
            denied(() -> delivery.takeObserved(null,null));
            delivery.close();
        }
        if (AssetManager.opens != 4) throw new AssertionError();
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
                    src/'OwnedPeerWatch.java', *sorted(f for f in src.glob('*/*.java')
                        if f.name!='BootstrapInstrumentation.java'), case)
        data = b'body', b'proof', b'opaque'
        hashes = ''.join(hashlib.sha256(x).hexdigest() for x in data[:2])
        self.assertEqual(subprocess.check_output(['java','-cp',f.out,'workbench.runner.Ingress',
                                                'deleted'],timeout=5),
                         b'WBD1'+bytes.fromhex('a'*64)+hashlib.sha256(b'G').digest()+b'\x05inner')
        record, challenge = self.record(f.out)
        commitments = ''.join(hashlib.sha256(x).hexdigest() for x in (b'intent', b'reservation'))
        subprocess.run(['java','-cp',f.out,'workbench.runner.Ingress',
                        _activation_frame(*data).hex(), hashes, data[2].hex(),
                        record, challenge, commitments],check=True,timeout=15)
