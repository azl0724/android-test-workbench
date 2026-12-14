import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,Mock

from workbench import driver_runtime as runtime
from workbench.driver_runtime import tree_digest
from workbench.mac_guest_preflight import _verify_platform


class PayloadTests(unittest.TestCase):
    def test_only_inventory_may_differ_and_every_release_byte_remains_pinned(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        adb=root/'adb';adb.write_bytes(b'fixture-release');adb.chmod(0o755)
        (root/'source.properties').write_text('Pkg.Revision=37.0.1\n')
        pin=tree_digest(root);_verify_platform(root,pin)
        meta=root/'package.xml';good=b'<r><localPackage path="platform-tools" obsolete="false"><revision><major>37</major><minor>0</minor><micro>1</micro></revision></localPackage></r>'
        meta.write_bytes(good)
        with patch('workbench.mac_guest_preflight.subprocess.run',return_value=Mock(returncode=0)) as signature:
            _verify_platform(root,pin);signature.assert_called_once()
            for ambiguous in (good.replace(b'</revision>',b'<preview>1</preview></revision>'),
                              good.replace(b'<minor>',b'<major>99</major><minor>'),
                              good.replace(b'</localPackage>',b'<revision/></localPackage>'),
                              good.replace(b'</r>',b'<other><localPackage/></other></r>')):
                with self.subTest(xml=ambiguous):
                    meta.write_bytes(ambiguous)
                    with self.assertRaisesRegex(ValueError,'guest_toolchain_metadata'):
                        _verify_platform(root,pin)
            signature.assert_called_once()
            meta.write_bytes(good)
            adb.write_bytes(b'other')
            with self.assertRaisesRegex(ValueError,'guest_toolchain_pin'):_verify_platform(root,pin)
            adb.write_bytes(b'fixture-release');extra=root/'extra';extra.write_bytes(b'x')
            with self.assertRaisesRegex(ValueError,'guest_toolchain_pin'):_verify_platform(root,pin)
            extra.unlink();meta.chmod(0o755)
            with self.assertRaisesRegex(ValueError,'guest_toolchain_metadata'):_verify_platform(root,pin)
            meta.chmod(0o600);meta.write_bytes(good.replace(b'37',b'99'))
            with self.assertRaisesRegex(ValueError,'guest_toolchain_metadata'):_verify_platform(root,pin)
            meta.write_bytes(good);signature.return_value.returncode=1
            with self.assertRaisesRegex(ValueError,'guest_toolchain_signature'):_verify_platform(root,pin)


class SharedPlatformTests(unittest.TestCase):
    xml = (b'<r><localPackage path="platform-tools" obsolete="false"><revision>'
           b'<major>37</major><minor>0</minor><micro>1</micro></revision></localPackage></r>')

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.sdk, self.java = root/'sdk', root/'java'
        for name in ('platform-tools', 'cmdline-tools', 'build-tools', 'platforms'):
            (self.sdk/name).mkdir(parents=True)
        (self.java/'bin').mkdir(parents=True)
        (self.java/'bin/java').write_bytes(b'fixture')
        self.pt = self.sdk/'platform-tools'
        self.adb = self.pt/'adb'
        self.adb.write_bytes(b'fixture')
        self.adb.chmod(0o755)
        (self.pt/'source.properties').write_bytes(b'Pkg.Revision=37.0.1\n')
        self.meta = self.pt/'package.xml'
        self.expected = runtime.toolchain_identity(self.sdk, self.java)
        self.pin = self.expected['sdk']['platform-tools']
        (root/'driver_toolchain_pin.json').write_text(json.dumps(self.expected))
        self.enterContext(patch.object(runtime, '__file__', str(root/'driver_runtime.py')))
        self.signature = self.enterContext(patch.object(runtime.subprocess, 'run',
                                                         return_value=Mock(returncode=0)))

    def both(self):
        return [lambda: runtime.verify_toolchain(self.sdk, self.java),
                lambda: _verify_platform(self.pt, self.pin)]

    def deny(self, reason='guest_toolchain'):
        for verify in self.both():
            with self.assertRaisesRegex(ValueError, reason):
                verify()

    def test_exact_and_inventory_preserve_measured_digests(self):
        formal, guest = self.both()
        self.assertEqual(formal(), self.expected)
        guest()
        self.signature.assert_not_called()
        self.meta.write_bytes(self.xml.ljust(65536))
        measured = formal()
        guest()
        self.assertEqual(measured, runtime.toolchain_identity(self.sdk, self.java))
        self.assertNotEqual(measured['sdk']['platform-tools'], self.pin)
        self.assertEqual(self.signature.call_count, 2)
        for call in self.signature.call_args_list:
            self.assertEqual(call.args[0][:4],
                             ['/usr/bin/codesign', '--verify', '--strict', '--all-architectures'])
            self.assertIn('EQHXZ8M8AV', call.args[0][4])
            self.assertIn('identifier "adb"', call.args[0][4])
            self.assertEqual(call.args[0][-1], str(self.adb.resolve()))
        (self.sdk/'build-tools/extra').write_bytes(b'extra')
        with self.assertRaisesRegex(runtime.RuntimeMismatch, 'toolchain_code_drift'):
            formal()

    def test_only_regular_bounded_non_executable_matching_inventory(self):
        for content in (b'', self.xml.ljust(65537), self.xml.replace(b'37', b'38'),
                        self.xml.replace(b'platform-tools', b'other'), b'<!DOCTYPE r>'+self.xml):
            self.meta.write_bytes(content)
            self.deny('guest_toolchain_metadata')
        self.meta.write_bytes(self.xml)
        self.meta.chmod(0o755)
        self.deny('guest_toolchain_metadata')
        self.meta.unlink()
        self.meta.symlink_to('source.properties')
        self.deny('guest_toolchain_metadata')
        self.signature.assert_not_called()

    def test_payload_modes_bytes_nested_paths_and_signature(self):
        self.meta.write_bytes(self.xml)
        self.adb.chmod(0o644)
        self.deny('guest_toolchain_pin')
        self.adb.chmod(0o755)
        self.adb.write_bytes(b'changed')
        self.deny('guest_toolchain_pin')
        self.adb.write_bytes(b'fixture')
        nested = self.pt/'lib'
        nested.mkdir()
        (nested/'package.xml').write_bytes(self.xml)
        self.deny('guest_toolchain_pin')
        (nested/'package.xml').unlink()
        nested.rmdir()
        self.signature.assert_not_called()
        self.signature.return_value.returncode = 1
        self.deny('guest_toolchain_signature')
        self.signature.side_effect = FileNotFoundError()
        self.deny('guest_toolchain_signature')

    def test_other_toolchain_changes_during_signature(self):
        self.meta.write_bytes(self.xml)
        for paths in ((self.java,), (self.sdk/'platforms',), (self.sdk/'build-tools',),
                      (self.sdk/'cmdline-tools',), (self.sdk/'platforms',self.java),
                      (self.sdk,)):
            def changed(*args, **kwargs):
                for path in paths:(path/'drift').write_bytes(b'x')
                return Mock(returncode=0)
            self.signature.side_effect=changed
            with self.subTest(paths=paths),self.assertRaises(runtime.RuntimeMismatch):
                self.both()[0]()
            for path in paths:(path/'drift').unlink()

    def test_change_during_signature_wait_is_not_admitted(self):
        self.meta.write_bytes(self.xml)
        def changed(*args, **kwargs):
            self.adb.write_bytes(b'changed')
            return Mock(returncode=0)
        self.signature.side_effect = changed
        for verify in self.both():
            self.adb.write_bytes(b'fixture')
            with self.assertRaisesRegex(ValueError, 'guest_toolchain_pin'):
                verify()
