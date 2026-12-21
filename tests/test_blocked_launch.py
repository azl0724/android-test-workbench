"""T005. Exercise the FIFO, isolated worker and read-only CLI with an in-memory phone."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

if os.name == 'nt':
    raise unittest.SkipTest('Requires the workbench POSIX lease')

from workbench.blind.common import put, read, sha
from workbench.blind.report import report, xlsx
from workbench.blind.verify import main, verify
from workbench.clone import exploration, queue


# Install doubles before executing the actual worker so the audit hook, receipts,
# cleanup and export run normally, without exposing any live device or network.
FAKE = """
import json, runpy, sys
from workbench.blind import device
target = json.loads(sys.argv.pop())
codes = iter(sys.argv.pop().split(','))
device.adb = None
device.identify = lambda package: ('fixture', target.copy())
device.rpc = lambda *a, **k: dict(sessionId='session', ready=True)
def observe(self, launching, pending):
    code = next(codes)
    device.time.sleep(1.35 if launching else .24)
    if code in ('drift', 'post_barrier'):
        device.time.sleep(.34)
    if code == 'remote':
        raise device.RemoteError('500 Appium error: SYNTHETIC_DO_NOT_RETAIN')
    if code == 'timeout':
        raise TimeoutError('private')
    raise device.OutsideTarget(code)
device.Phone._observe = observe
runpy.run_module('workbench.blind.worker', run_name='__main__')
"""


class BlockedLaunch(unittest.TestCase):
    def build(self, codes='drift,post_barrier', expected_exit=2):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root/'device.lock').touch()
        pkg, key = 'org.example.private', 'ex-'+'a'*16
        device = dict(model='fixture', sdk='34')
        target = dict(**device, package=pkg, activity=pkg+'/.Start', app_version='1', version_code='2')
        def run(folder, serial, lease):
            with (folder/'worker.log').open('xb') as log:
                return subprocess.run([sys.executable, '-BES', '-c', FAKE, str(folder),
                    str(os.getpid()), codes, json.dumps(target)], stdout=log, stderr=log, timeout=10).returncode
        queue.enqueue(root, key, 'explore', origin='console', package=pkg)
        with patch.object(exploration, 'enrollment', return_value=(sha(b'fixture'), device)), \
             patch.object(exploration, 'identify', return_value=('fixture', target)), \
             patch.object(exploration, '_run', run):
            result = queue.work(root, only=key)
        self.folder = root/'clone-v1'/key
        self.assertEqual(result['worker_exit'], expected_exit, (self.folder/'worker.log').read_bytes())
        self.original = {p.name:p.read_bytes() for p in self.folder.iterdir()}

    def cli(self):
        return subprocess.run([sys.executable, '-B', '-m', 'workbench.blind.verify', str(self.folder)],
                              capture_output=True, text=True, timeout=10)

    def test_verified_blockage_is_never_success(self):
        for codes in ('foreground', 'tree', 'barrier', 'post_barrier', 'drift,drift', 'drift,invalid'):
            with self.subTest(codes=codes):
                self.build(codes)
                with self.assertRaises(RuntimeError):
                    verify(self.folder)
                result = self.cli()
                self.assertEqual((result.returncode, result.stderr), (2, ''))
                self.assertEqual(json.loads(result.stdout), dict(status='blocked', frames=0,
                    reason_code=codes.split(',')[-1], minimum_met=False, business='unverified'))
                self.assertEqual({p.name:p.read_bytes() for p in self.folder.iterdir()}, self.original)

    def test_first_launch_cannot_claim_stale_selector(self):
        self.build('pre_action')
        self.reject()

    def reject(self):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = main([self.folder])
        self.assertEqual((code, out.getvalue(), err.getvalue()), (1, '', '证据不完整或不一致\n'))

    def reexport(self, run):
        task = read(self.folder/'task.json')
        put(self.folder/'run.json', run)
        report(self.folder, task, run)
        put(self.folder/'task.json', task)

    def test_transport_retry_must_be_single_redacted_bound_and_exclusive(self):
        self.build('timeout,drift')
        path = self.folder/'observation-retries.json'
        retry, = read(path)
        run = read(self.folder/'run.json')
        self.assertEqual(run['observation_retries_sha256'], sha(path.read_bytes()))
        self.assertNotIn('resampled', run['events'][0])
        self.assertEqual(self.cli().returncode, 2)
        for seconds in (0.01, 0.9, 1.001, 1.101, 2.69, 3.02):
            with self.subTest(too_short=seconds):
                self.reexport(dict(run, elapsed=seconds))
                self.reject()
        self.reexport(run)
        self.assertEqual(self.cli().returncode, 2)
        path.unlink()
        self.reject()
        put(path, [dict(retry, error='RemoteError')])
        self.reject()
        for rows in ([retry, retry], [dict(retry, message='private')], [dict(retry, error='other')],
                     [dict(retry, at='2000-01-01T00:00:00.000+00:00')],
                     [dict(retry, at='2099-01-01T00:00:00.000+00:00')]):
            with self.subTest(rows=rows):
                put(path, rows)
                self.reexport(dict(run, observation_retries_sha256=sha(path.read_bytes())))
                self.reject()
        put(path, [retry])
        run['events'][0]['resampled'] = True
        self.reexport(run)
        self.reject()

    def test_drift_has_only_ordered_anonymous_categories_once_per_rejection(self):
        self.build('drift,drift')
        run = read(self.folder/'run.json')
        event, = run['events']
        self.assertEqual(event['drift_checks'], [['unknown'], ['unknown']])
        event['drift_checks'] = [['shape'], ['control', 'text', 'policy']]
        self.reexport(run)
        self.assertIn('界面结构 / 控件状态、文字、动作、定位或限制', (self.folder/'report.html').read_text())
        self.assertEqual(self.cli().returncode, 2)
        for value in (None, [], [['unknown']], [['text'], ['text'], ['text']],
                      [[], ['text']], [['shape', 'unknown'], ['policy']],
                      [['title-private-secret'], ['text']], [['policy', 'shape'], ['text']],
                      [['text', 'text'], ['control']], [['control'], [False]]):
            with self.subTest(value=value):
                event['drift_checks'] = value
                self.reexport(run)
                self.assertNotIn(b'title-private-secret', (self.folder/'report.html').read_bytes())
                self.reject()

    def test_drift_requires_resample_and_both_stability_waits(self):
        self.build('drift,drift')
        run = read(self.folder/'run.json')
        for seconds in (0.0, 1.69, 2.26):
            self.reexport(dict(run, elapsed=seconds))
            self.reject()
        del run['events'][0]['resampled']
        self.reexport(run)
        self.reject()
        self.reexport(dict(run, elapsed=0.0))
        self.reject()

    def test_remote_error_detail_is_never_persisted(self):
        self.build('drift,remote', expected_exit=1)
        self.assertEqual(read(self.folder/'run.json')['error'], 'RemoteError')
        for data in self.original.values():
            self.assertNotIn(b'SYNTHETIC_DO_NOT_RETAIN', data)

    def test_post_barrier_needs_time_after_launch_acknowledgement(self):
        self.build('post_barrier')
        action, = read(self.folder/'actions.json')
        put(self.folder/'actions.json', [dict(action, ended_at=read(self.folder/'session.private.json')['at'])])
        self.reject()

    def test_elapsed_is_bounded_by_session_even_when_report_regenerated(self):
        self.build()
        self.reexport(dict(read(self.folder/'run.json'), elapsed=1e20))
        self.reject()

    def test_resigned_inconsistent_evidence(self):
        self.build()
        for name, key, value in (
            ('task.json', 'summary.minimum_met', True), ('task.json', 'summary.passed', 1),
            ('task.json', 'target.package', 'org.other'), ('task.json', 'worker_exit', 0),
            ('task.json', 'cleanup', 'unknown'), ('task.json', 'device_key', 'invalid'),
            ('task.json', 'error', 'private'), ('task.json', 'status', 'completed'),
            ('submission.json', 'commit', 'changed'), ('submission.json', 'origin', 'cli'),
            ('submission.json', 'manifest.config', {}), ('submission.json', 'operator_sha256', 'f'*64),
            ('actions.json', '0.acknowledged', 1), ('actions.json', '0.action', 'tap'),
            ('actions.json', '0.ended_at', ''), ('session.private.json', 'closed', 1),
            ('run.json', 'events.0.resampled', 1), ('run.json', 'events.0.after', None),
            ('run.json', 'plan_sha256', None), ('run.json', 'frames', [{}]),
            ('run.json', 'sessions.0.cleanup', 'unknown'), ('run.json', 'capture_code', 'private'),
            ('run.json', 'events.0.session_start', 1), ('run.json', 'actions', True),
            ('inputs.json', 'opened', ['flow.json']), ('inputs.json', 'denied', ['x']),
            ('inputs.json', 'modules', ['workbench.blind.engine', 'workbench.clone']),
            ('cases.json', 'cases', [{}]), ('cases.json', 'business', 'passed'),
            ('report.html', '', b'private'), ('features.xlsx', '', xlsx([['extra']])),
        ):
            with self.subTest(file=name, field=key):
                data = read(self.folder/name)
                if key:
                    obj = data
                    *parts, field = key.split('.')
                    for k in parts:
                        obj = obj[int(k) if k.isdigit() else k]
                    obj[field] = value
                put(self.folder/name, data if key else value)
                task = read(self.folder/'task.json')
                if name in task['artifacts']:
                    task['artifacts'][name] = sha((self.folder/name).read_bytes())
                if name == 'submission.json':
                    task['submission_sha256'] = sha((self.folder/name).read_bytes())
                    task.update({k:data[k] for k in ('commit','origin','manifest','operator_sha256')})
                put(self.folder/'task.json', task)
                self.reject()
                for file in (name, 'task.json'):
                    put(self.folder/file, self.original[file])

    def test_extra_missing_or_linked_files_and_redaction(self):
        self.build()
        for file in ('stop', 'frozen.json', 'pending.xml', 'frame-0001.png', 'other'):
            p = self.folder/file
            p.touch()
            self.reject()
            p.unlink()
        path = self.folder/'actions.json'
        put(path, read(path)*2)
        self.reject()
        put(path, self.original[path.name])
        outside = self.folder.parent/'private'
        path.rename(outside)
        self.reject()
        path.symlink_to(outside)
        self.reject()
        path.unlink()
        os.link(outside, path)
        self.reject()
        put(path, b'private')
        result = self.cli()
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (1, '', '证据不完整或不一致\n'))

    def test_only_initial_session_launch_can_have_a_resample_flag(self):
        if __package__:
            from .test_explore_evidence import Evidence
        else:
            from test_explore_evidence import Evidence
        trace = Evidence()
        self.addCleanup(trace.doCleanups)
        trace.setUp()
        trace.build()
        run = trace.run_data
        events = run['events']
        for i in (0, run['actions']):
            events[i]['resampled'] = True
            events[i]['drift_checks'] = [['text']]
        trace.export(run)
        self.assertTrue(verify(trace.folder)['minimum_met'])
        for index, key, value in ((0, 'resampled', 1), (0, 'stage', '重访'),
                                  (1, 'resampled', True), (-1, 'resampled', True)):
            with self.subTest(index=index, field=key):
                original = events[index]
                events[index] = {**original, key:value}
                trace.export(run)
                with self.assertRaisesRegex(RuntimeError, '补采'):
                    verify(trace.folder)
                events[index] = original
