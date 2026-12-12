"""No phone: compile against Android 34 and compare static host artifacts only."""
import base64
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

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

    @unittest.skipUnless(os.getenv('WB_HOST_DRIVER_RUNTIME') and os.getenv('WB_INVENTORY_SDK'),
                         'pinned runtime and Android SDK 34')
    def test_android_compile_and_static_certificates(self):
        sdk = Path(os.environ['WB_INVENTORY_SDK'])
        tools = sdk/'build-tools/34.0.0'
        run('javac','--release','8','-cp',sdk/'platforms/android-34/android.jar',
            '-d',self.out,SRC/'FixedHelperInventory.java',SRC/'HelperSample.java',
            SRC/'OwnedPeerWatch.java')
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
