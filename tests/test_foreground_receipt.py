"""Capture the exact foreground guard without retaining the other package."""
import base64
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import test_blocked_launch as blocked
from test_capture_drift import PNG
from workbench.blind.common import put, read, sha
from workbench.blind.device import CAPTURE_REASONS
from workbench.blind.report import foreground_diagnostic
from workbench.clone import exploration, queue


DRIVER = blocked.FAKE.split('device.rpc =')[0] + """
device.require_capture_assistants = lambda serial, guard: None
device.focus_snapshot = lambda serial, package, user, timeout: 'ready'
guard = int(next(codes))
counter = iter(range(1, 14))
if guard == -1:
    device.focus_snapshot = lambda *args: 'outside'
elif guard == -2:
    windows = iter(['ready', 'window'])
    device.focus_snapshot = lambda *args: next(windows)
def page(label):
    return (f'<hierarchy><node package="{target["package"]}" text="{label}" '
            'class="Button" enabled="true" clickable="true"/></hierarchy>')
def reply(method, path, body=None, timeout=None):
    if guard in (-3, -4) and path.endswith('/execute/sync') and body['script'] == 'mobile: startActivity':
        return {'status':'error'} if guard == -3 else 'Status: timeout\\nPrivate: privatevalue'
    if path.endswith('/appium/settings'):
        return dict(waitForIdleTimeout=100)
    if path.endswith('/current_package'):
        return 'other.private.example' if next(counter) == guard else target['package']
    if path.endswith('/source'):
        return page('支付' if guard == 12 else 'Done')
    if path.endswith('/execute/sync') and body['script'] == device.PAIR_SCRIPT:
        return dict(schema=1, request_id=body['args'][0]['request_id'], before=page('Done'),
                    after=page('Discard'), image=%r, interval_ms=0, bitmap_ms=0, encode_ms=0)
    if path in ('/status', '/session', '/session/fake', '/session/fake/execute/sync'):
        return dict(sessionId='fake', ready=True)
    raise AssertionError('unexpected RPC')
device.rpc = reply
runpy.run_module('workbench.blind.worker', run_name='__main__')
""" % base64.b64encode(PNG).decode()


class ForegroundReceipt(unittest.TestCase):
    cli = blocked.BlockedLaunch.cli
    reject = blocked.BlockedLaunch.reject
    reexport = blocked.BlockedLaunch.reexport

    def capture(self, guard):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root/'device.lock').touch()
        pkg, key = 'org.example.demo', 'ex-'+'a'*16
        device = dict(model='fixture', sdk='34')
        target = dict(**device, package=pkg, activity=pkg+'/.Start', app_version='1', version_code='2')
        mode = dict(explore_only=True, capture_mode='paired-v1')
        queue.enqueue(root, key, 'explore', origin='console', package=pkg, **mode)
        self.folder = root/'clone-v1'/key

        def simulate(folder, serial, lease, *, capture_mode):
            with (folder/'worker.log').open('xb') as log:
                return subprocess.run([sys.executable, '-BES', '-c', DRIVER, str(folder),
                    str(os.getpid()), str(guard), json.dumps(target)], stdout=log, stderr=log,
                    env=dict(os.environ, ATW_CAPTURE_MODE=capture_mode, AT01_APPIUM_PORT='14723'),
                    timeout=25).returncode

        with patch.object(exploration, 'enrollment', return_value=(sha(b'fixture'), device)), \
             patch.object(exploration, 'identify', return_value=('fixture', target)), \
             patch.object(exploration, '_run', simulate):
            task = queue.work(root, only=key, **mode)
        self.assertEqual((task['worker_exit'], task['cleanup']), (2, 'confirmed'))
        run = read(self.folder/'run.json')
        expected = 'launch_status' if guard in (-3, -4) else 'foreground'
        self.assertEqual((run['frames'], run['actions'], run['capture_code']), ([], 1, expected))
        for path in self.folder.iterdir():
            self.assertNotIn(b'other.private.example', path.read_bytes())
        result = self.cli()
        self.assertEqual((result.returncode, result.stderr), (2, ''))
        self.assertEqual(json.loads(result.stdout), dict(status='blocked', frames=0,
                         minimum_met=False, reason_code=expected, business='unverified'))
        return run

    def test_explicit_native_failure_stops_before_focus_and_keeps_one_receipt(self):
        for guard in (-3, -4):
            run = self.capture(guard)
            self.assertNotIn('foreground_check', run)
            self.assertNotIn('handoff_trace', run)
            self.assertEqual(len(read(self.folder/'actions.json')), 1)
            for path in self.folder.iterdir():
                self.assertNotIn(b'privatevalue', path.read_bytes())

    def test_window_projection_and_timing_survive_independent_verification(self):
        for count, stage, index, focus in [(-1, 'handoff', 6, 'outside'), (-2, 'paired_return', 2, 'window')]:
            run = self.capture(count)
            self.assertEqual(run['foreground_check'], dict(stage=stage, index=index, focus=focus))
            if stage == 'handoff':
                samples = run['handoff_trace']['samples']
                self.assertEqual([r['focus'] for r in samples], ['outside'] * 6)
                self.assertGreaterEqual(samples[-1]['ms'], 6750)
                self.assertIn('交接开始后依次', (self.folder/'report.html').read_text())
                for bad in [None, dict(reply='private', samples=samples),
                            dict(reply='ok', samples=samples[:-1]),
                            dict(reply='ok', samples=samples[:-1]+[dict(ms=10, focus='outside')])]:
                    self.reexport(dict(run, handoff_trace=bad))
                    self.reject()
            self.reexport(dict(run, elapsed=1.36))
            self.reject()

    def test_first_and_last_probe_pair_and_spare_are_distinguished(self):
        for guard, stage, index, label in ((1, 'before_source', 1, '读取界面树前'),
                                           (12, 'after_source', 6, '读取界面树后'),
                                           (5, 'after_pair', 2, '设备端配对返回后'),
                                           (6, 'before_source', 1, '读取界面树前')):
            with self.subTest(guard=guard):
                run = self.capture(guard)
                self.assertEqual(run['foreground_check'], dict(stage=stage, index=index))
                html = (self.folder/'report.html').read_text(encoding='utf-8')
                attempt = '补采' if guard == 6 else '首采'
                self.assertIn(f'{attempt}第 {index} 次预读，{label}', html)
                self.assertNotIn(stage, html)

    def test_reexport_cannot_hide_invalid_or_misplaced_diagnostics(self):
        run = self.capture(1)
        task = read(self.folder/'task.json')
        valid = run['foreground_check']
        bad = [None, [], {}, dict(valid, package='private.invalid'), dict(index=1), dict(stage='after_pair')]
        bad.extend(dict(valid, index=v) for v in (True, 0, 7, 1.0, '1', None))
        bad.extend(dict(valid, stage=v) for v in (True, 'private.invalid', ['before_source'], None))
        for check in bad:
            with self.subTest(check=check):
                forged = dict(run, foreground_check=check)
                self.assertEqual(foreground_diagnostic(task, forged), '')
                self.reexport(forged)
                self.assertNotIn(b'private.invalid', (self.folder/'report.html').read_bytes())
                self.reject()
        # A sixth probe cannot fit in a record ending at the launch wait.
        self.reexport(dict(run, elapsed=1.35, foreground_check=dict(valid, index=6)))
        self.reject()
        moved = deepcopy(run)
        moved['events'][0]['foreground_check'] = moved.pop('foreground_check')
        self.reexport(moved)
        self.reject()
        self.reexport(dict(run, actions=2))
        self.reject()
        reason = CAPTURE_REASONS['tree']
        put(self.folder/'task.json', dict(task, error=reason))
        self.reexport(dict(run, capture_code='tree', error=reason, end=reason))
        self.reject()
        # Older blocked launches do not have a diagnostic. Do not infer one.
        del run['foreground_check']
        put(self.folder/'task.json', task)
        self.reexport(run)
        self.assertEqual(self.cli().returncode, 2)
        self.assertNotIn('首屏前台检查', (self.folder/'report.html').read_text(encoding='utf-8'))

    def test_legacy_capture_cannot_claim_a_device_stage(self):
        blocked.BlockedLaunch.build(self, 'foreground')
        self.assertEqual(self.cli().returncode, 2)
        run = read(self.folder/'run.json')
        run['foreground_check'] = dict(stage='before_source', index=1)
        self.reexport(run)
        self.reject()
