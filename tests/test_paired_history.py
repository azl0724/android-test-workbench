"""Two independent synthetic console tasks for the isolated history reader."""
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
import zlib
from unittest.mock import patch

import test_operator_flow as flow
import test_paired_review as pair
from workbench.blind import device
from workbench.blind.common import put, read, sha
from workbench.clone import deepseek, paired
from workbench.clone.port import HOST
from workbench.console import Console


HISTORY = pair.REVIEW.with_name('review_history.py')
RECEIPTS = ('deputy.json', 'deputy/receipt.json', 'deputy/response.json')


class SpacedConsole(Console):
    def run_task(self, key):
        # Keep the nanosecond submission strictly before the millisecond start.
        time.sleep(.01)
        super().run_task(key)


@contextmanager
def replace_receipts(folder, replacements):
    originals = {folder/name: (folder/name).read_bytes() for name in replacements}
    try:
        for name, data in replacements.items():
            put(folder/name, data)
        yield
    finally:
        for path, data in originals.items():
            put(path, data)


class HistoryTest(unittest.TestCase):
    def make_history(self, root, duplicate=None):
        (root/'device.lock').touch()
        apk = root/'clone-probe.apk'
        apk.write_bytes(b'synthetic')
        apk.with_suffix('.apk.sha256').write_text(sha(apk.read_bytes()), encoding='ascii')
        (root/'SOURCE_COMMIT').write_text(pair.VERSION, encoding='ascii')
        (root/'workbench').mkdir()
        for name in ('console.py', 'console.html', '__main__.py'):
            (root/'workbench'/name).write_bytes((paired.ROOT/'workbench'/name).read_bytes())
        target = dict(package=HOST, app_version='4.1.0', version_code='763',
                      activity=HOST+'/.MainActivity', model='offline', sdk='33')
        folders = []

        class Phone(flow.SyntheticPhone):
            def connect(self, target):
                details = super().connect(target)
                # SyntheticPhone derives process IDs and PNG pixels from stage.
                self.stage += 2 * len(folders)
                slot = self.stage - 2 if duplicate == 'session' and folders else self.stage
                details['session_alias'] = f'{slot:018x}'
                return details

            def source(self):
                value = super().source()
                if duplicate == 'clone_process' and folders and self.screen == 'clone':
                    pid = self.stage * 10 + self.opens
                    return value.replace(f'{pid:032x}', f'{pid-20:032x}')
                if duplicate in ('original_process', 'original_to_clone') and folders and self.screen == 'original':
                    pid = self.stage * 10
                    reused = pid - 20 + int(duplicate == 'original_to_clone')
                    return value.replace(f'{pid:032x}', f'{reused:032x}')
                return value

            def observe(self, launching=False):
                view, xml, image, front = super().observe(launching)
                if duplicate in ('cleared', 'recompressed') and folders and self.screen == 'clone' and self.status == 'CLEARED':
                    if duplicate == 'recompressed':
                        compress = zlib.compress
                        with patch.object(zlib, 'compress', lambda data: compress(data, 1)):
                            image = pair.screenshot(self.stage-2, self.frames)
                    else:
                        image = pair.screenshot(self.stage-2, self.frames)
                return view, xml, image, front

        def screenshot(stage, frame):
            return pair.screenshot(stage-2 if duplicate == 'image' and folders else stage, frame)

        def release(phase):
            put(phase/'session.private.json', dict(closed=True, at=device.now()))
            return 'confirmed'

        opinion = dict(focus='L10', diagnosis='需要复查重开前后的进程差异',
                       counterexample='如果进程没有变化，可能读到旧界面',
                       check='对照停止前、重开后的进程记录')
        response = dict(model=deepseek.MODEL, route=deepseek.CLIENT, http_status=None,
                        model_source='client_config', tool_calls=0, client_exit=0,
                        usage=dict(prompt_tokens=10, completion_tokens=5, total_tokens=15),
                        content=json.dumps(opinion, ensure_ascii=False))
        replies = [dict(response, response_sha256=sha(event)) for event in (b'event A', b'event B')]
        with (pair.historical_operator(),
              patch.multiple(paired, ROOT=root, APK=apk, Phone=Phone, Fixture=flow.SyntheticFixture,
                             release=release, identify=lambda p: ('synthetic', target),
                             enrollment=lambda r: (sha(b'synthetic'), target)),
              patch.object(flow, 'screenshot', screenshot),
              patch.object(deepseek, 'call', side_effect=replies) as model,
              SpacedConsole(root, deepseek=True) as console):
            for _ in replies:
                time.sleep(.01)
                with patch.object(paired, 'secrets') as rng:
                    base = 0 if duplicate == 'marker' else 2 * len(folders)
                    rng.token_hex.side_effect = [f'{base+1:016x}', f'{base+2:016x}']
                    key = console.submit(None, consent=True)
                    self.assertIsNotNone(key)
                    console.worker.join(timeout=30)
                self.assertFalse(console.worker.is_alive())
                folder = root/'clone-v1'/key
                self.assertEqual(read(folder/'task.json')['status'], 'verified')
                self.assertEqual(read(folder/'deputy.json')['status'], 'completed')
                folders.append(folder)
            self.assertEqual(model.call_count, 2)
        return folders

    def audit(self, *folders, ok, script=HISTORY):
        result = subprocess.run([sys.executable, '-I', '-B', '-S', str(script), *map(str, folders)],
                                capture_output=True, timeout=30)
        self.assertEqual(result.stderr, b'')
        self.assertEqual(result.returncode, 0 if ok else 2, result.stdout)
        summary = json.loads(result.stdout)
        self.assertEqual(summary['gate'] == 'ok', ok, summary)
        public = json.dumps(summary, ensure_ascii=False)
        for folder in folders:
            self.assertNotIn(folder.name, public)
            self.assertNotIn(str(folder.parent), public)
        for value in self.private:
            self.assertNotIn(value, public)

        return summary

    def test_cross_task_device_evidence_reuse(self):
        self.private = set()
        cases = {name: name for name in ('session', 'clone_process', 'marker', 'image', 'original_process')}
        cases.update(original_to_clone='original_process', cleared='image', recompressed='image')
        for duplicate, gate in cases.items():
            with self.subTest(duplicate=duplicate), tempfile.TemporaryDirectory() as tmp:
                a, b = self.make_history(Path(tmp), duplicate)
                self.audit(b, ok=True, script=pair.REVIEW)
                self.assertEqual(self.audit(a, b, ok=False)['gate'], gate)

    def test_independence_and_reused_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = self.make_history(Path(tmp))
            first, second = (read(p/'deputy.json') for p in (a, b))
            self.assertEqual(first['input_sha256'], second['input_sha256'])
            self.assertEqual(first['output_sha256'], second['output_sha256'])
            self.assertNotEqual(first['response_sha256'], second['response_sha256'])
            sessions = read(a/'sessions.json') + read(b/'sessions.json')
            self.private = set(first['result'][k] for k in ('diagnosis', 'counterexample', 'check'))
            for key in ('alias', 'token'):
                values = {s[key] for s in sessions}
                self.assertEqual(len(values), 4)
                self.private.update(values)
            summary = self.audit(a, b, ok=True)
            self.assertEqual((summary['tasks'], summary['client_responses']), (2, 2))
            self.assertEqual((summary['sessions'], summary['markers']), (4, 4))
            self.assertEqual((summary['key_images'], summary['clone_processes'], summary['original_processes']),
                             (32, 8, 4))
            self.assertEqual(summary['frames'], sum(row['frames'] for row in summary['records']))
            result = subprocess.run([sys.executable, '-I', '-B', '-S', str(HISTORY),
                                     '--html', str(a), str(b)], capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            html = result.stdout.decode()
            self.assertEqual(html.count('<article>'), 2)
            self.assertIn(first['result']['counterexample'], html)
            self.assertNotIn('<script', html)
            for value in (a.name, b.name, str(a.parent), sessions[-1]['token'], sessions[0]['alias']):
                self.assertNotIn(value, html)
            self.audit(a, ok=False)
            self.audit(a, a, ok=False)
            self.audit(b, a, ok=False)
            self.audit(a, b.parent/'ui-deadbeefdeadbeef', ok=False)

            # Even distinct receipts cannot overlap the next task's submission.
            overlap = {name: dict(read(a/name), ended=second['ended']) for name in RECEIPTS[:2]}
            with replace_receipts(a, overlap):
                self.audit(a, b, ok=False)

            consent = 'deputy-consent.json'
            with replace_receipts(b, {consent: dict(read(b/consent), explicit=1)}):
                self.assertEqual(self.audit(a, b, ok=False)['gate'], 'consent')

            # Both copies of the old receipt agree with each other, but bind A.
            with replace_receipts(b, {name: read(a/name) for name in RECEIPTS}):
                self.audit(a, b, ok=False)

            # B still passes its own standalone audit after *all three* digests
            # change together. Only cross-task comparison can reject the reuse.
            reused = {name: dict(read(b/name), response_sha256=first['response_sha256'])
                      for name in RECEIPTS}
            with replace_receipts(b, reused):
                self.audit(b, ok=True, script=pair.REVIEW)
                self.assertEqual(self.audit(a, b, ok=False)['gate'], 'client_response')
            self.audit(a, b, ok=True)
