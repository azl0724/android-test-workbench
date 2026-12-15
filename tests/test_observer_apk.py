"""Static packaging checks only; no Android runtime or signing."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

from scripts.build_observer_apk import SOURCE, build

NS = '{http://schemas.android.com/apk/res/android}'


class ObserverApkTests(unittest.TestCase):
    def check_manifest(self, root, level='signature'):
        self.assertEqual(root.get('package'),'workbench.diagnostics.observer')
        self.assertNotIn(NS+'sharedUserId',root.attrib)
        self.assertEqual([node.tag for node in root],['uses-sdk','queries','permission','application','instrumentation'])
        self.assertEqual(root[4].attrib,{NS+'name':'workbench.runner.BootstrapInstrumentation',
                                         NS+'targetPackage':'workbench.diagnostics.observer'})
        self.assertEqual(root[2].attrib,{NS+'name':'workbench.diagnostics.observer.permission.DISCOVER',
                                        NS+'protectionLevel':level})
        self.assertEqual(root[0].attrib,{NS+'minSdkVersion':'29',NS+'targetSdkVersion':'34'})
        self.assertEqual([(item.tag,item.attrib) for item in root[1]],
                         [('package',{NS+'name':name}) for name in (
                             'io.appium.uiautomator2.server','io.appium.uiautomator2.server.test',
                             'io.appium.settings')])
        self.assertEqual([(child.tag,child.attrib,list(child)) for child in root[3]],
                         [('service',{NS+'name':'workbench.runner.ObserverService',
                                      NS+'exported':'false',NS+'stopWithTask':'true'},[])])
        self.assertEqual(root[3].attrib,{NS+'name':'workbench.runner.ObserverApplication',
                                        NS+'testOnly':'true',NS+'debuggable':'false',
                                        NS+'allowBackup':'false',NS+'usesCleartextTraffic':'false'})

    def test_source(self):
        self.check_manifest(ET.parse(SOURCE.parent/'observer/AndroidManifest.xml').getroot())

    @unittest.skipUnless(os.getenv('WB_INVENTORY_SDK'),'SDK 34 and Android command line tools')
    def test_unsigned_observer(self):
        sdk = Path(os.environ['WB_INVENTORY_SDK'])
        analyzer = sdk/'cmdline-tools/latest/bin/apkanalyzer'
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        apk = build(root/'one',sdk)
        with self.assertRaises(FileExistsError):
            build(root/'one',sdk)
        self.assertEqual(apk.read_bytes(),build(root/'two',sdk).read_bytes())
        self.check_manifest(ET.fromstring(subprocess.check_output(
            [analyzer,'manifest','print',apk],timeout=30)), '0x2')
        with zipfile.ZipFile(apk) as archive:
            self.assertEqual(sorted(archive.namelist()),
                             ['AndroidManifest.xml','classes.dex','resources.arsc'])
            self.assertEqual(archive.read('classes.dex'),(root/'one/observed/classes.dex').read_bytes())
        self.assertNotIn(b'APK Sig Block 42',apk.read_bytes())
        result = subprocess.run([sdk/'build-tools/34.0.0/apksigner','verify',apk],
                                capture_output=True,timeout=30)
        self.assertEqual(result.returncode,1)
        self.assertIn(b'Missing META-INF/MANIFEST.MF',result.stdout+result.stderr)
        lines = subprocess.check_output([analyzer,'dex','packages','--defined-only',apk],
                                        timeout=30,text=True).splitlines()
        classes = {line.split()[-1] for line in lines if line.startswith('C ')}
        self.assertTrue({'workbench.runner.Carrier','workbench.runner.BootstrapInstrumentation',
                         'workbench.runner.ObserverApplication','workbench.runner.ObserverApplication$Attempt',
                         'workbench.runner.ObserverApplication$Attempt$Ingress',
                         'workbench.runner.ActivationDelivery',
                         'workbench.runner.ObserverDiscovery','workbench.runner.Discovery',
                         'workbench.runner.ActivationDelivery$Observation',
                         'workbench.runner.ObserverService','workbench.runner.ObserverService$Binding',
                         'workbench.runner.ObserverInbox','workbench.runner.ObserverCorrelation',
                         'workbench.diagnostics.RunnerRecipient',
                         'workbench.diagnostics.ObservationAttempt','workbench.diagnostics.OwnedPeerWatch'}
                        <= classes)
        self.assertFalse(classes & {'workbench.runner.RunnerSource','workbench.runner.RunnerLink'})
