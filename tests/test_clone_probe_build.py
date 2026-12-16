"""Build only in a disposable directory when an Android toolchain is available."""
import os
from pathlib import Path
import runpy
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
        self.assertEqual(manifest.get('package'),'dev.workbench.fixture.probev03')
        self.assertEqual(manifest.find('application').get(ANDROID+'label'),'ATW V03 Probe')
        self.assertEqual(manifest.find('application').get(ANDROID+'allowBackup'),'false')
        ids = {n.get('name') for n in ET.parse(SOURCE/'res/values/ids.xml').getroot()}
        self.assertEqual(ids,{'marker','process_id','input','save','status','clear_marker'})
        java = (SOURCE/'MainActivity.java').read_text()
        self.assertTrue(all('R.id.'+key in java for key in ids))

    def test_approved_package_and_ui_match_built_probe(self):
        from workbench.clone import controls, port, report
        manifest = ET.parse(SOURCE/'AndroidManifest.xml').getroot()
        package, label = manifest.get('package'), manifest.find('application').get(ANDROID+'label')
        self.assertEqual(report.CONTRACT['operator']['probe'],
                         {'package': package, 'label': label, 'permissions': []})
        self.assertEqual((controls.PROBE, controls.FIXTURE), (package, label))
        self.assertEqual((port.PROBE, port.LABEL), (package, label))

    def test_manifest_changes_only_label(self):
        render = runpy.run_path(str(SOURCE / 'build.py'))['manifest_bytes']
        source = SOURCE / 'AndroidManifest.xml'
        original = source.read_bytes()
        self.assertEqual(render(source), original)
        for suffix in ('0123ABCD', 'FFFFFFFF', '00000000'):
            expected = original.replace(b'ATW V03 Probe', b'ATW V03 Probe ' + suffix.encode('ascii'))
            self.assertEqual(render(source, suffix), expected)
        self.assertEqual(source.read_bytes(), original)

    def test_invalid_suffix_or_ambiguous_label(self):
        render = runpy.run_path(str(SOURCE / 'build.py'))['manifest_bytes']
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'AndroidManifest.xml'
            label = b'android:label="ATW V03 Probe"'
            source.write_bytes(label)
            for suffix in ('', '1234567', '123456789', 'abcdef12', 'ABCDEFGH',
                           '12345678\n', '１２３４５６７８', 'A BCD123', 'ABCD"/><'):
                with self.subTest(suffix=suffix), self.assertRaises(SystemExit):
                    render(source, suffix)
            for raw in (b'', label * 2, label + b' android:label="Other"'):
                source.write_bytes(raw)
                with self.assertRaises(SystemExit):
                    render(source, 'ABCDEF12')
                self.assertEqual(source.read_bytes(), raw)

    def test_output_cannot_be_replaced_for_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            shutil.copyfile(SOURCE/'build.py', target/'build.py')
            output = target/'clone-probe.apk'
            output.write_bytes(b'first')
            with self.assertRaisesRegex(SystemExit, 'Reuse the same APK'):
                runpy.run_path(str(target/'build.py'))['build']('DEADBEEF')
            self.assertEqual(output.read_bytes(), b'first')

    @unittest.skipUnless(SDK and shutil.which('javac'), 'Requires Android SDK and local JDK')
    def test_build_and_verify_disposable_apk(self):
        _, tools = runpy.run_path(str(SOURCE/'build.py'))['toolchain'](Path(SDK).resolve())
        for suffix in (None, '0123ABCD'):
            with self.subTest(suffix=suffix), tempfile.TemporaryDirectory() as tmp:
                target = Path(tmp)/'probe'
                shutil.copytree(SOURCE,target,ignore=shutil.ignore_patterns('*.apk','*.idsig'))
                original = (target/'AndroidManifest.xml').read_bytes()
                args = ['--label-suffix', suffix] if suffix else []
                subprocess.run([sys.executable, str(target/'build.py'), *args],check=True,timeout=120)
                self.assertEqual((target/'AndroidManifest.xml').read_bytes(), original)
                output = target/'clone-probe.apk'
                with ZipFile(output) as apk:
                    self.assertTrue({'classes.dex','AndroidManifest.xml','resources.arsc'} <= set(apk.namelist()))
                    self.assertIsNone(apk.testzip())
                badging = subprocess.check_output([tools/'aapt2', 'dump', 'badging', output],
                                                  text=True, timeout=30)
                label = 'ATW V03 Probe' + (' ' + suffix if suffix else '')
                self.assertIn(f"application-label:'{label}'", badging.splitlines())
                self.assertIn("package: name='dev.workbench.fixture.probev03'", badging)
                self.assertIn("launchable-activity: name='dev.workbench.fixture.probev03.MainActivity'", badging)
                self.assertNotIn('uses-permission', badging)

    def test_existing_api_34_without_changing_manifest_target(self):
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

    @unittest.skipUnless(shutil.which("javac") and shutil.which("java"), "Requires local JDK")
    def test_marker_clear_guard(self):
        source = """
package dev.workbench.fixture.probev03;
public class Check {
    public static void main(String[] args) {
        String a = "ATW1234567890abcdef", b = "ATWabcdef1234567890";
        if (!MarkerGuard.matches("READY", a, a, a)) throw new AssertionError();
        for (String value : new String[]{null, "", "EMPTY", "ERROR", "ATW*", "ATW0123456789ABCDEF",
                                         "ATW1234567890abcde", "ATW1234567890abcdef1"}) {
            if (MarkerGuard.matches("READY", value, value, value)) throw new AssertionError();
        }
        if (MarkerGuard.matches("READY", a, b, a) || MarkerGuard.matches("READY", a, a, b)
                || MarkerGuard.matches("READY", b, a, a) || MarkerGuard.matches("SAVED", a, a, a)
                || MarkerGuard.matches("CLEARED", a, a, a)) throw new AssertionError();
    }
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            check = Path(tmp) / "Check.java"
            check.write_text(source)
            subprocess.run(["javac", "-d", tmp, SOURCE / "MarkerGuard.java", check],
                           check=True, timeout=30)
            subprocess.run(["java", "-cp", tmp, "dev.workbench.fixture.probev03.Check"],
                           check=True, timeout=30)
