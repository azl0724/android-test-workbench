"""Offline handoff validation. Never activate or execute a received image."""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest
import zipfile

from scripts import release_inputs as review


class ReviewInputsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_existing_destination_not_overwritten(self):
        with self.assertRaises(FileExistsError):
            review.prepare(self.root, self.root)

    def test_digest_and_member_set(self):
        path = self.root/'unexpected.zip'
        with zipfile.ZipFile(path, 'x') as z:
            z.writestr('extra', b'')
        with self.assertRaisesRegex(ValueError, 'review_archive_digest'):
            review.verify(path, '0'*64)
        with self.assertRaisesRegex(ValueError, 'review_archive_members'):
            review.verify(path, hashlib.sha256(path.read_bytes()).hexdigest())

    @unittest.skipUnless(sys.platform == 'darwin' and platform.machine() == 'arm64'
                         and sys.version_info[:2] == (3, 12) and os.getenv('WB_INVENTORY_SDK'),
                         'requires original host toolchain and SDK 34')
    def test_real_handoff(self):
        command = [sys.executable, '-m', 'scripts.release_inputs']
        dest = self.root/'review'
        output = subprocess.check_output(command + ['prepare', '--sdk',
            os.environ['WB_INVENTORY_SDK'], dest], cwd=review.ROOT, timeout=240)
        path = dest/'review-inputs.zip'
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertIn(digest.encode(), output)
        report = json.loads(subprocess.check_output(command + ['verify', path, '--sha256', digest],
                                                   cwd=review.ROOT, timeout=10))
        self.assertEqual(report['deployment']['status'], 'blocked')
        with zipfile.ZipFile(path) as z:
            self.assertEqual(sorted(z.namelist()), sorted([review.HOST, review.APK, review.INDEX]))
            for member in (review.HOST, review.APK):
                self.assertEqual(hashlib.sha256(z.read(member)).hexdigest(),
                                 report['files_sha256'][member])
            changed = dest/'changed.zip'
            with zipfile.ZipFile(changed, 'x') as copy:
                for name in z.namelist():
                    copy.writestr(name, z.read(name) + (b'!' if name == review.HOST else b''))
        with self.assertRaisesRegex(ValueError, 'review_measurement_mismatch'):
            review.verify(changed, hashlib.sha256(changed.read_bytes()).hexdigest())
