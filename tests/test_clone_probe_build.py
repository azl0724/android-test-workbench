"""Build only in a disposable directory when an Android toolchain is available."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile

SOURCE = Path(__file__).resolve().parents[1] / 'fixtures' / 'clone_probe'
SDK = os.getenv('ANDROID_SDK_ROOT') or os.getenv('ANDROID_HOME')
ANDROID = '{http://schemas.android.com/apk/res/android}'


class ProbeBuild(unittest.TestCase):
    def test_scope_and_fields(self):
        manifest = ET.parse(SOURCE/'AndroidManifest.xml').getroot()
        self.assertFalse(any('permission' in n.tag for n in manifest.iter()))
        self.assertEqual(manifest.get('package'),'dev.workbench.fixture.cloneprobe')
        self.assertEqual(manifest.find('application').get(ANDROID+'allowBackup'),'false')
        ids = {n.get('name') for n in ET.parse(SOURCE/'res/values/ids.xml').getroot()}
        self.assertEqual(ids,{'marker','process_id','input','save','status'})
        java = (SOURCE/'MainActivity.java').read_text()
        self.assertTrue(all('R.id.'+key in java for key in ids))

    @unittest.skipUnless(SDK and shutil.which('javac'), 'Requires Android SDK and local JDK')
    def test_build_and_verify_disposable_apk(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)/'probe'
            shutil.copytree(SOURCE,target,ignore=shutil.ignore_patterns('*.apk','*.idsig'))
            subprocess.run([sys.executable, str(target/'build.py')],check=True,timeout=120)
            with ZipFile(target/'clone-probe.apk') as apk:
                self.assertTrue({'classes.dex','AndroidManifest.xml','resources.arsc'} <= set(apk.namelist()))
                self.assertIsNone(apk.testzip())


    def test_existing_api_34_without_changing_manifest_target(self):
        import runpy
        toolchain = runpy.run_path(str(SOURCE / 'build.py'))['toolchain']
        with tempfile.TemporaryDirectory() as tmp:
            sdk = Path(tmp)
            for version in (33, 34):
                platform = sdk / 'platforms' / f'android-{version}' / 'android.jar'
                platform.parent.mkdir(parents=True)
                platform.touch()
                tools = sdk / 'build-tools' / f'{version}.0.0'
                tools.mkdir(parents=True)
                if version == 33:
                    with self.assertRaises(SystemExit):
                        toolchain(sdk)
            (sdk / 'build-tools' / '35.0.0-rc1').mkdir()
            self.assertEqual(toolchain(sdk), (platform, tools))
            higher = sdk / 'platforms' / 'android-35' / 'android.jar'
            higher.parent.mkdir()
            higher.touch()
            self.assertEqual(toolchain(sdk), (higher, tools))
        sdk_config = ET.parse(SOURCE / 'AndroidManifest.xml').find('uses-sdk')
        self.assertEqual(sdk_config.get(ANDROID + 'targetSdkVersion'), '35')
