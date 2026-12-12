"""Offline handoff validation. Never activate or execute a received image."""
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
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

    def test_sealed_inputs_and_schema(self):
        # Private synthetic files only; no executable or actual signing calls.
        worker = self.root/'python'
        worker.write_bytes(b'local-interpreter')
        marker = b'/private/example/local-python'
        apk = io.BytesIO()
        with zipfile.ZipFile(apk, 'w') as z:
            for name in ('classes.dex', 'AndroidManifest.xml', 'resources.arsc'):
                z.writestr(name, name.encode())
        data = apk.getvalue()
        dex = review.sha(b'classes.dex')
        target = {}
        flags = ('release_policy', 'custodian_linked', 'station_builtin')

        def host(command, **kwargs):
            dest = command[-1]
            target['host'] = dest/review.HOST
            target['payload'] = dest/'payload/workbench/one.py'
            target['payload'].parent.mkdir(parents=True)
            (dest/'payload/scripts').mkdir()
            target['host'].write_bytes(marker)
            target['payload'].write_bytes(b'one')
            seal = review.build_station_host.snapshot(target['host'])
            return b'station-build-seal ' + json.dumps(seal).encode()

        def equal_copy(name):
            original = target[name]
            other = original.with_name('copy')
            other.write_bytes(original.read_bytes())
            self.assertEqual(original.read_bytes(), other.read_bytes())
            self.assertFalse(original.samefile(other))
            return other

        def android(dest, sdk):
            (dest/'observed').mkdir(parents=True)
            target['apk'] = dest/review.APK
            target['dex'] = dest/'observed/classes.dex'
            target['apk'].write_bytes(data)
            target['dex'].write_bytes(b'classes.dex')
            identities = tuple(review.build_station_host._file(
                equal_copy(name) if case == 'receipt-'+name else target[name])[1]
                for name in ('apk', 'dex'))
            if case == 'receipt-missing':
                identities = None
            return target['apk'], data, dex, identities

        verify = review.verify

        def verify_staged(path, expected):
            verify(path, expected)
            if case in ('emit-apk', 'emit-dex'):
                name = case.split('-')[1]
                equal_copy(name).replace(target[name])

        def run(command, **kwargs):
            if command[1] == '--check-deployment':
                state = review.BLOCKED.copy()
                if case in flags:
                    state[case] = int(state[case])
                if case == 'missing':
                    target['payload'].unlink()
                return subprocess.CompletedProcess(command, 2, json.dumps(state).encode())
            if case.startswith('receipt-'):
                self.fail('identity mismatch must stop before signature check')
            if case in target:
                target[case].write_bytes(b'changed')
            if case == 'worker':
                worker.write_bytes(b'changed')
            if case == 'extra':
                target['payload'].with_name('unexpected').touch()
            if case == 'replaced':
                fresh = target['apk'].with_name('new')
                fresh.write_bytes(data)
                fresh.replace(target['apk'])
            return subprocess.CompletedProcess(command, 1, b'', b'Missing META-INF/MANIFEST.MF')

        with patch.object(sys, 'executable', str(worker)), patch.object(subprocess, 'check_output', host), \
                patch.object(subprocess, 'run', run), patch.object(review.build_observer_apk, 'checked_build', android), \
                patch.object(review, 'verify', verify_staged), patch('builtins.print'):
            for case in ('host','payload','missing','extra','apk','dex','worker','replaced',
                         'receipt-apk','receipt-dex','receipt-missing','emit-apk','emit-dex',*flags,'healthy'):
                with self.subTest(case=case):
                    worker.write_bytes(b'local-interpreter')
                    out = self.root/case
                    path = out/'review-inputs.zip'
                    if case != 'healthy':
                        reason = 'review_android_generation' if case.startswith(('receipt-', 'emit-')) else '.*'
                        with self.assertRaisesRegex(ValueError, reason):
                            review.prepare(out, self.root)
                        self.assertFalse(path.exists())
                        continue
                    review.prepare(out, self.root)
                    self.assertNotIn(marker, path.read_bytes())
                    with zipfile.ZipFile(path) as z:
                        report = json.loads(z.read(review.INDEX))
                    for flag in flags:
                        for value in (int(review.BLOCKED[flag]), 'false', None):
                            report['deployment'] = dict(review.BLOCKED, **{flag: value})
                            index = json.dumps(report, sort_keys=True, indent=2).encode()+b'\n'
                            raw = review._pack(data, index)
                            path.write_bytes(raw)
                            with self.assertRaisesRegex(ValueError, 'review_build_metadata'):
                                review.verify(path, review.sha(raw))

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
            self.assertEqual(sorted(z.namelist()), sorted([review.APK, review.INDEX]))
            self.assertNotIn(os.fsencode(sys.executable), path.read_bytes())
            self.assertEqual(hashlib.sha256(z.read(review.APK)).hexdigest(),
                             report['files_sha256'][review.APK])
            changed = dest/'changed.zip'
            with zipfile.ZipFile(changed, 'x') as copy:
                for name in z.namelist():
                    copy.writestr(name, z.read(name) + (b'!' if name == review.APK else b''))
        with self.assertRaisesRegex(ValueError, 'review_measurement_mismatch'):
            review.verify(changed, hashlib.sha256(changed.read_bytes()).hexdigest())
