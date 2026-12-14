"""No phone: compile against Android 34 and compare static host artifacts only."""
import base64
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

from workbench.run_helper_builds import _BUILDS

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT/'adapters/android'


def run(*args):
    return subprocess.run(args, check=True, capture_output=True, timeout=30).stdout


@unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK needed')
class InventoryTests(unittest.TestCase):
    def setUp(self):
        # Darwin command-line stubs can exist without a JDK.
        if subprocess.run(['javac','-version'],capture_output=True,timeout=10).returncode:
            self.skipTest('no usable JDK')
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        run('javac','-d',self.out,SRC/'HelperSample.java',ROOT/'tests/HelperSampleCase.java')

    def watch_sources(self, ipc=False, extra=None):
        # Deterministic JVM boundaries only; no Binder or device claims.
        stubs = {
            'content.Context': '''public class Context {
                public Context getApplicationContext(){return this;}
                public android.content.pm.PackageManager getPackageManager(){
                    return new android.content.pm.PackageManager();
                }}''',
            'content.pm.PackageManager': '''public class PackageManager {
                public int getPackageUid(String name,int flags){return 42;}
            }''',
            'os.Build': 'public class Build {public static class VERSION {public static int SDK_INT;}}',
            'os.SystemClock': '''public class SystemClock {
                public static long now;
                public static boolean realtime;
                public static long elapsedRealtimeNanos(){return realtime ? System.nanoTime() : now++;}
            }''',
            'os.IBinder': '''public interface IBinder {
                interface DeathRecipient {void binderDied();}
                boolean isBinderAlive();
                void linkToDeath(DeathRecipient r,int flags);
                boolean unlinkToDeath(DeathRecipient r,int flags);
            }''',
            'os.Binder': '''public abstract class Binder implements IBinder {
                public static int uid=42;
                public static int getCallingPid(){return 2;}
                public static int getCallingUidOrThrow(){
                    if(Build.VERSION.SDK_INT<29)throw new NoSuchMethodError();
                    return uid;
                }
            }''',
            'os.UserHandle': '''public class UserHandle {
                private static final UserHandle owner=new UserHandle();
                public static UserHandle getUserHandleForUid(int uid){return owner;}
            }''',
            'os.Process': '''public class Process {
                public static int myPid(){return 1;}
                public static UserHandle myUserHandle(){return UserHandle.getUserHandleForUid(0);}
            }''',
        }
        if ipc:
            from detached_ipc_fixture import API
            stubs.update(API)
        if extra:
            stubs.update(extra)
        sources = []
        for name, body in stubs.items():
            package, cls = name.rsplit('.',1)
            path = self.out/(cls+'.java')
            path.write_text(f'package android.{package}; {body}',encoding='utf-8')
            sources.append(path)
        return sources

    def test_watch_admission(self):
        run('javac','--release','8','-cp',self.out,'-d',self.out,*self.watch_sources(),
            SRC/'OwnedPeerWatch.java',ROOT/'tests/PeerWatchCase.java')
        for case in ('api28','expired','manager','lookup','subscribe','wrong','api29','api34'):
            with self.subTest(case=case):
                run('java','-cp',self.out,'workbench.diagnostics.PeerWatchCase',case)

    def reader_source(self):
        reader = self.out/'FixedHelperInventory.java'
        reader.write_text('''package workbench.diagnostics;
            class FixedHelperInventory {
                static java.util.Map<String,Object> readUntil(
                        android.content.Context context, String challenge, long cutoff,
                        java.util.function.BooleanSupplier live) {
                    return InventoryPairCase.sample(challenge,3);
                }
            }''',encoding='utf-8')
        return reader

    def test_armed_token_at_consumption(self):
        run('javac','--release','8','-cp',self.out,'-d',self.out,*self.watch_sources(),
            self.reader_source(),ROOT/'tests/InventoryPairCase.java',SRC/'companion/InventoryPair.java',
            SRC/'OwnedPeerWatch.java',SRC/'companion/ObservationAttempt.java',
            SRC/'runner/ObserverCorrelation.java',ROOT/'tests/ArmedTokenCase.java')
        for case in ('healthy','one-changed','alive','challenge','foreign-live','foreign-dead'):
            with self.subTest(case=case):
                run('java','-cp',self.out,'workbench.runner.ArmedTokenCase',case)

    def test_observer_binding(self):
        from observer_service_fixture import SERVICE_API
        run('javac','--release','8','-cp',self.out,'-d',self.out,
            *self.watch_sources(ipc=True,extra=SERVICE_API),
            SRC/'FixedHelperInventory.java',SRC/'OwnedPeerWatch.java',
            *sorted((SRC/'companion').glob('*.java')),*sorted((SRC/'runner').glob('*.java')),
            SRC/'observer/ObserverService.java',SRC/'observer/RunnerRecipient.java',
            ROOT/'tests/ObserverBindingCase.java')
        for case in ('healthy','expired','main','package','foreign','denied','no-callback',
                     'destroy','withdraw','duplicate','timeout','late','busy','extras','null',
                     'pm-close','pm-disconnect','pm-death','pm-destroy','open-close',
                     'batch-limit','early-batch','run-limit','security','security-callback','security-null',
                     'fail-bind','fail-read','fail-timer','fail-security',
                     'intent-expiry','intent-late','fail-bound-expiry',
                     'bootstrap','bootstrap-copy','bootstrap-stale','bootstrap-revoke','bootstrap-repeat',
                     'recipient-missing','recipient-target','recipient-class','recipient-uid',
                     'recipient-collision-server-test','recipient-collision-observer-server',
                     'recipient-collision-observer-test',
                     'recipient-signer','recipient-mismatch','recipient-drift','recipient-expired','recipient-retired',
                     'owned-cycle','owned-other','owned-session','owned-revoke','owned-no-death','owned-no-reply',
                     'finish-before','finish-at','finish-after','finish-slow','finish-error',
                     'pending-null','pending-death','pending-disconnect',
                     'pending-null-fail','pending-death-fail','pending-disconnect-fail'):
            with self.subTest(case=case):
                run('java','-cp',self.out,'workbench.runner.ObserverBindingCase',case)

    def test_detached_protocol(self):
        from scripts import build_runner_source as build
        # Exercise the actual pinned handler statements against counting collaborators.
        java = build.prepare(self.out/'overlay').parents[1]
        src = (java/'io/appium/uiautomator2/handler/NewSession.java').read_text()
        start = src.index('ServerInstrumentation server = ServerInstrumentation.getInstance();')
        statements = src[start:src.index('} catch (Exception e)', start)]
        delete = (java/'io/appium/uiautomator2/handler/DeleteSession.java').read_text()
        start = delete.index('RunnerSource scope = RunnerSource.deleting')
        cleanup = delete[start:delete.index('return response;', start)]
        def methods(path, start, end):
            text = (java/'io/appium/uiautomator2'/path).read_text()
            return text[text.index(start):text.index(end,text.index(start))]
        orientation = methods('utils/ActivityOrientationListener.java','public void start()', '@Override')
        notification = methods('model/NotificationListener.java','public void start()', '@Override')
        shutdown = methods('server/ServerInstrumentation.java','public void stop()', 'public void start()')
        reset = methods('model/settings/Settings.java','public static void resetForNewSession()', '@Override')
        manager = 'utils/actions_scheduler/ScheduledActionsManager.java'
        getter = methods(manager,'public static synchronized ScheduledActionsManager getInstance()', 'private final Map')
        clear = methods(manager,'public ScheduledActionsManager clear()', 'private ScheduledActionStepResultModel')
        boundary = self.out/'CreateBoundary.java'
        boundary.write_text((ROOT/'tests/CreateBoundary.java.in').read_text().replace(
            '/* HANDLER */', statements).replace('/* DELETE */', cleanup)
            .replace('/* ORIENTATION */',orientation).replace('/* NOTIFICATION */',notification)
            .replace('/* SHUTDOWN */',shutdown).replace('/* RESET */',reset)
            .replace('/* MANAGER */',getter+clear))
        run('javac','--release','8','-cp',self.out,'-d',self.out,*self.watch_sources(ipc=True),
            self.reader_source(),ROOT/'tests/InventoryPairCase.java',SRC/'OwnedPeerWatch.java',
            *sorted((SRC/'companion').glob('*.java')),*sorted((SRC/'runner').glob('*.java')),
            boundary, ROOT/'tests/DetachedProtocolCase.java')
        flags = [kind+'-'+phase for kind in ('flags','direction','fd','extra')
                 for phase in ('hello','prove','event','admit')]
        for case in ('disabled','last-denied','late-denied','late-disabled','no-bind','bind-lost','no-receipt','receipt-token','receipt-id','receipt-late',
                     'healthy','certificate','uid','invitation','instance','revoked','expired',
                     'duplicate-before','duplicate-after','closed-before','closed-after',
                     'expire-single','expire-before','expire-after','expire-changed',
                     'expire-post','expire-stale','expire-replaced','expire-clear','expire-delayed',
                     'expire-lock','expire-lock-before','expire-lock-after','expire-lock-close',
                     'expire-handler','expire-listener','expire-server','partial-o','partial-n',
                     'partial-o-post','partial-n-post','existing-o','existing-n',
                     'session','no-death','reissue','missing','expired-entered','wrong-token',
                     'wrong-proof','trailing','lost','late','reply-fd','wrong-ack','flags-all',*flags):
            with self.subTest(case=case):
                run('java','-cp',self.out,'workbench.runner.DetachedProtocolCase',case)

    def sample(self, name, version, cert, apk):
        path = self.out/'certificate.der'
        path.write_bytes(cert)
        result = run('java','-cp',self.out,'workbench.diagnostics.HelperSampleCase',
                     name,str(version),path,apk)
        return result.decode('ascii').strip().split()

    def test_projection_and_batch_drift(self):
        apk = self.out/'artifact'
        apk.write_bytes(b'synthetic')
        for version in (0, 285, 2**32+1):
            self.assertEqual(self.sample('synthetic.test',version,b'cert',apk),
                             [str(version), hashlib.sha256(b'cert').hexdigest(),
                              hashlib.sha256(b'synthetic').hexdigest()])

    def test_companion_attempt_sequence(self):
        run('javac','--release','8','-cp',self.out,'-d',self.out,
            SRC/'companion/InventoryPair.java',ROOT/'tests/InventoryPairCase.java')
        run('java','-cp',self.out,'workbench.diagnostics.InventoryPairCase')

    @unittest.skipUnless(os.getenv('WB_INVENTORY_SDK'), 'Android SDK 34')
    def test_offline_observer_library(self):
        sdk = Path(os.environ['WB_INVENTORY_SDK'])
        cmd = (sys.executable,'-I','-S',ROOT/'scripts/build_observer_aar.py','--sdk',sdk)
        first, second = self.out/'one.aar', self.out/'two.aar'
        run(*cmd,first)
        run(*cmd,second)
        with self.assertRaises(subprocess.CalledProcessError):
            run(*cmd,first)
        self.assertEqual(first.read_bytes(),second.read_bytes())
        ns = '{http://schemas.android.com/apk/res/android}'
        with zipfile.ZipFile(first) as aar:
            self.assertEqual(aar.namelist(),['AndroidManifest.xml','R.txt','classes.jar'])
            manifest = ET.fromstring(aar.read('AndroidManifest.xml'))
            self.assertEqual([e.tag for e in manifest],['uses-sdk','application'])
            self.assertEqual(manifest[0].attrib,{ns+'minSdkVersion':'29'})
            self.assertEqual(manifest[1].attrib,{ns+'testOnly':'true'})
            self.assertEqual(list(manifest[1]),[])
            classes = aar.read('classes.jar')
        with zipfile.ZipFile(io.BytesIO(classes)) as jar:
            self.assertEqual(jar.namelist(),['workbench/diagnostics/'+name+'.class'
                for name in ('FixedHelperInventory','HelperSample','InventoryPair',
                             'ObservationAttempt','OwnedPeerWatch')])
        # Compile against only the packed public API and official SDK.
        path = self.out/'observer.jar'
        path.write_bytes(classes)
        consumer = self.out/'Consumer.java'
        consumer.write_text('''
            import workbench.diagnostics.ObservationAttempt;
            interface Consumer {
                static void arm(ObservationAttempt attempt, android.os.IBinder instance) {
                    attempt.arm(instance);
                }
            }''',encoding='utf-8')
        run('javac','--release','8','-cp',os.pathsep.join(
            map(str,(path,sdk/'platforms/android-34/android.jar'))),'-d',self.out,consumer)

    @unittest.skipUnless(os.getenv('WB_HOST_DRIVER_RUNTIME') and os.getenv('WB_INVENTORY_SDK'),
                         'pinned artifacts and Android command-line tools')
    def test_stock_runner_has_no_bundled_companion(self):
        # Scoped artifact facts, not proof about dynamic registrations or
        # permission to start the runner. No inspection of instruction bodies.
        analyzer=Path(os.environ['WB_INVENTORY_SDK'])/'cmdline-tools/latest/bin/apkanalyzer'
        if not analyzer.is_file():
            self.skipTest('SDK apkanalyzer absent')
        server=Path(os.environ['WB_HOST_DRIVER_RUNTIME'])/'node_modules/appium-uiautomator2-driver/node_modules/appium-uiautomator2-server/apks'
        ns='{http://schemas.android.com/apk/res/android}'
        for build,name in zip(_BUILDS[:2],('appium-uiautomator2-server-v10.7.6.apk',
                'appium-uiautomator2-server-debug-androidTest.apk'),strict=True):
            apk=server/name
            self.assertEqual(hashlib.sha256(apk.read_bytes()).hexdigest(),build.sha256)
            manifest=ET.fromstring(run(analyzer,'manifest','print',apk))
            self.assertEqual(manifest.get('package'),build.package)
            for component in ('service','provider'):
                self.assertEqual(manifest.findall('application/'+component),[])
            symbols=run(analyzer,'dex','packages','--defined-only',apk).decode().splitlines()
            classes={line.split()[5] for line in symbols if line.startswith('C ')}
            self.assertFalse(any(c.startswith('workbench.diagnostics.') for c in classes))
            if build==_BUILDS[1]:
                runner,=manifest.findall('instrumentation')
                self.assertEqual(runner.get(ns+'name'),'androidx.test.runner.AndroidJUnitRunner')
                self.assertEqual(runner.get(ns+'targetPackage'),_BUILDS[0].package)
                self.assertIn('io.appium.uiautomator2.server.test.AppiumUiAutomator2Server',classes)
            else:
                self.assertIn('io.appium.uiautomator2.server.ServerInstrumentation',classes)

    @unittest.skipUnless(os.getenv('WB_HOST_DRIVER_RUNTIME') and os.getenv('WB_INVENTORY_SDK'),
                         'pinned runtime and Android SDK 34')
    def test_android_compile_and_static_certificates(self):
        sdk = Path(os.environ['WB_INVENTORY_SDK'])
        tools = sdk/'build-tools/34.0.0'
        run('javac','--release','8','-cp',sdk/'platforms/android-34/android.jar',
            '-d',self.out,SRC/'FixedHelperInventory.java',SRC/'HelperSample.java',
            SRC/'OwnedPeerWatch.java',SRC/'companion/InventoryPair.java',
            SRC/'companion/ObservationAttempt.java')
        base = Path(os.environ['WB_HOST_DRIVER_RUNTIME'])/'node_modules/appium-uiautomator2-driver/node_modules'
        for pin, rel in zip(_BUILDS, (
                'appium-uiautomator2-server/apks/appium-uiautomator2-server-v10.7.6.apk',
                'appium-uiautomator2-server/apks/appium-uiautomator2-server-debug-androidTest.apk',
                'io.appium.settings/apks/settings_apk-debug.apk'), strict=True):
            with self.subTest(package=pin.package):
                apk = base/rel
                self.assertEqual(hashlib.sha256(apk.read_bytes()).hexdigest(),pin.sha256)
                info = run(tools/'aapt','dump','badging',apk).splitlines()[0].decode()
                # An absent androidTest manifest code is not a device observation.
                code = '' if pin.version == 0 else str(pin.version)
                self.assertTrue(info.startswith(f"package: name='{pin.package}' versionCode='{code}' "))
                pem = run(tools/'apksigner','verify','--print-certs-pem',apk)
                cert, = re.findall(rb'-----BEGIN CERTIFICATE-----(.*?)-----END CERTIFICATE-----',pem,re.S)
                self.assertEqual(self.sample(pin.package,pin.version,base64.b64decode(cert),apk),
                                 [str(pin.version),pin.artifact_signer,pin.sha256])
