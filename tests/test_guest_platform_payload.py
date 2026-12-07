import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch,Mock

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
