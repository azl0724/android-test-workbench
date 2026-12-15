"""Offline synthetic reports verify packaging, never device execution."""
import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile

from scripts.package_stage_report import FILES, ROOT, package_report, verify_package
from workbench.business_html import render
from workbench.observed_trace import FIRST_SCOPE, initial_result
from workbench.ui_elements import fingerprint


def synthetic_report():
    package = 'com.pengyou.cloneapp'
    xml = '<hierarchy source="scoped-structure/1"><node enabled="true" /></hierarchy>'
    event = dict(package=package, session='a' * 64, kind='snapshot', seq=1,
                 page='b' * 64, xml=xml, sha256=hashlib.sha256(xml.encode()).hexdigest(),
                 links=dict(before='http-4', inventory='http-5', after='http-6'))
    controls = [dict(index=1, item='c' * 64, selectors=[], enabled=True,
                     clickable=False, checkable=False, scrollable=False)]
    initial = dict(schema=FIRST_SCOPE, event=event, controls=controls,
                   digest=fingerprint([FIRST_SCOPE, event, controls]))
    return dict(schema=1, mode='run', package=package, evidence_kind='synthetic',
                initial_observation=initial,
                environment=dict(package=package, session=event['session'],
                                 operation_scope=FIRST_SCOPE, start_mode='initial_observation',
                                 source_kind='flat-package-element-projection'),
                exploration=dict(pages=[dict(id=event['page'], title='首次观察（非首页判定）', path=[])],
                                 coverage=[]), validation=dict(coverage=[]),
                cleanup_status=dict(session=event['session'], clean=True, quarantined=False,
                                    delete_confirmed=True, server_stopped=True,
                                    helper_terminal_verified=True, watchdog_expired=False))


class StageReportPackageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.run = self.root / 'run'
        self.run.mkdir()
        self.output = self.root / 'first-observation.zip'
        self.source = 'd' * 40
        self.data = synthetic_report()
        self.write_report()

    def write_report(self):
        (self.run / 'report.json').write_bytes(json.dumps(self.data, ensure_ascii=False).encode())
        (self.run / 'report.html').write_bytes(render(self.data).encode())

    def package(self):
        return package_report(self.run, self.output, source_sha=self.source)

    def test_complete_fixture_stays_unverified_and_exact_bytes_are_preserved(self):
        self.assertEqual(initial_result(self.data), 'complete')
        before = {p.name: p.read_bytes() for p in self.run.iterdir()}
        # Unrelated/private files are never recursively collected.
        (self.run / 'private-config.json').write_text('not a report')
        manifest = self.package()
        self.assertEqual(manifest['evidence_origin'], 'not_verified_by_packager')
        self.assertEqual(manifest['source_reference']['verification'], 'operator_supplied')
        self.assertEqual(verify_package(self.output), manifest)
        with zipfile.ZipFile(self.output) as archive:
            self.assertEqual(set(archive.namelist()), set(FILES))
            for name, content in before.items():
                self.assertEqual(archive.read(name), content)
                self.assertEqual((self.run / name).read_bytes(), content)
                self.assertEqual(manifest['files'][name]['sha256'], hashlib.sha256(content).hexdigest())
            self.assertEqual(json.loads(archive.read('report.json'))['evidence_kind'], 'synthetic')
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)

    def test_stale_html_is_rejected(self):
        old = dict(self.data, title='another run')
        (self.run / 'report.html').write_bytes(render(old).encode())
        with self.assertRaisesRegex(ValueError, 'does not match'):
            self.package()
        self.assertFalse(self.output.exists())

    def test_missing_html_or_derived_error_is_rejected(self):
        (self.run / 'report.html').unlink()
        with self.assertRaises(FileNotFoundError):
            self.package()
        self.write_report()
        (self.run / 'report-errors.json').write_text('[]')
        with self.assertRaisesRegex(ValueError, 'derived report errors'):
            self.package()
        self.assertFalse(self.output.exists())

    def test_incomplete_and_unverified_reports_cannot_be_promoted(self):
        for mutate in ('cleanup', 'digest'):
            with self.subTest(mutate=mutate):
                self.data = synthetic_report()
                if mutate == 'cleanup':
                    self.data['cleanup_status']['clean'] = False
                else:
                    self.data['initial_observation']['digest'] = 'e' * 64
                self.write_report()
                with self.assertRaisesRegex(ValueError, 'not a complete first observation'):
                    self.package()
                self.assertFalse(self.output.exists())

    def test_existing_output_is_preserved(self):
        self.output.write_bytes(b'existing delivery')
        with self.assertRaises(FileExistsError):
            self.package()
        self.assertEqual(self.output.read_bytes(), b'existing delivery')

    def test_non_report_inputs_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'full lowercase commit'):
            package_report(self.run, self.output, source_sha='short')
        report = self.run / 'report.json'
        report.rename(self.root / 'original.json')
        report.symlink_to(self.root / 'original.json')
        with self.assertRaisesRegex(ValueError, 'regular file'):
            self.package()

    def test_archive_tampering_is_detected_even_after_updating_hashes(self):
        self.package()
        with zipfile.ZipFile(self.output) as archive:
            members = {name: archive.read(name) for name in FILES}
        members['report.html'] += b'old or modified content'
        manifest = json.loads(members['manifest.json'])
        manifest['files']['report.html'] = dict(size=len(members['report.html']),
            sha256=hashlib.sha256(members['report.html']).hexdigest())
        members['manifest.json'] = json.dumps(manifest).encode()
        altered = self.root / 'altered.zip'
        with zipfile.ZipFile(altered, 'w') as archive:
            for name, content in members.items():
                archive.writestr(name, content)
        with self.assertRaisesRegex(ValueError, 'does not match'):
            verify_package(altered)

    def test_cli_create_and_verify_from_outside_checkout(self):
        command = [sys.executable, str(ROOT / 'scripts/package_stage_report.py')]
        created = subprocess.run(command + ['create', str(self.run), '--source-sha', self.source,
                                  '--output', str(self.output)], cwd=self.root,
                                 capture_output=True, text=True)
        self.assertEqual(created.returncode, 0, created.stderr)
        verified = subprocess.run(command + ['verify', str(self.output)], cwd=self.root,
                                  capture_output=True, text=True)
        self.assertEqual(verified.returncode, 0, verified.stderr)
        self.assertIn('independently unverified', verified.stdout)


if __name__ == '__main__':
    unittest.main()
