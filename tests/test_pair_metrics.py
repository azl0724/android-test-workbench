"""T032. Real FIFO, isolated worker and offline cross-check over synthetic paired RPCs."""
import base64
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import test_blocked_launch as blocked
from test_capture_drift import DISCARDED_PNG, PNG
from workbench.blind.common import put, read, sha
from workbench.clone import exploration, queue


# Keep the original worker invocation, lease and environment. Only the device
# boundary is synthetic. One launch discards two images, then matches or drifts.
DRIVER = blocked.FAKE.split('device.rpc =')[0] + """
device.require_capture_assistants = lambda serial, guard: None
device.focus_snapshot = lambda serial, package, user, timeout: "ready"
def page(text):
    return (f'<hierarchy><node package="{target["package"]}" text="{text}" '
            'class="Button" enabled="true" clickable="true"/></hierarchy>')
last = next(codes)
pairs = iter([('discard-A', 'discard-B'), ('discard-B', 'Done'), ('Done', last)])
ids = set()
def reply(method, path, body=None, timeout=None):
    if path.endswith('/appium/settings'):
        return dict(waitForIdleTimeout=100)
    if path.endswith('/current_package'):
        return target['package']
    if path.endswith('/source'):
        return page('discard-B')
    if path.endswith('/execute/sync') and body['script'] == device.PAIR_SCRIPT:
        request = body['args'][0]['request_id']
        assert request not in ids
        ids.add(request)
        before, after = next(pairs)
        device.time.sleep(.72 if len(ids) == 2 else .03)
        # A structural mismatch terminates the last pair even on a slow CI host.
        fresh = page(after)
        if after == 'discard-C':
            fresh = fresh.replace('class="Button"', 'class="Label"')
        return dict(schema=1, request_id=request, before=page(before), after=fresh,
                    image=%r if before == after else %r,
                    interval_ms=12, bitmap_ms=4, encode_ms=5)
    if path in ('/status', '/session', '/session/fake', '/session/fake/execute/sync'):
        return dict(sessionId='fake', ready=True)
    raise AssertionError('unexpected RPC')
device.rpc = reply
runpy.run_module('workbench.blind.worker', run_name='__main__')
""" % tuple(base64.b64encode(image).decode() for image in (PNG, DISCARDED_PNG))


class PairMetrics(unittest.TestCase):
    cli = blocked.BlockedLaunch.cli
    reject = blocked.BlockedLaunch.reject
    reexport = blocked.BlockedLaunch.reexport

    def build(self, matched):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root/'device.lock').touch()
        pkg, key = 'org.example.private', 'ex-'+'f'*16
        device = dict(model='fixture', sdk='34')
        target = dict(**device, package=pkg, activity=pkg+'/.Start', app_version='1', version_code='2')
        mode = dict(explore_only=True, capture_mode='paired-v1')
        queue.enqueue(root, key, 'explore', origin='console', package=pkg, **mode)
        self.folder = root/'clone-v1'/key
        queued = read(self.folder/'task.json')
        self.assertEqual(queued['capture_mode'], 'paired-v1')
        with self.assertRaises(RuntimeError):
            queue.work(root, only=key, explore_only=True)
        self.assertEqual(read(self.folder/'task.json'), queued)
        launch = subprocess.run

        def simulate(command, **options):
            self.assertEqual(options['env']['ATW_CAPTURE_MODE'], 'paired-v1')
            self.assertEqual(options['env']['AT01_APPIUM_PORT'], '14723')
            pos = command.index('-m')
            self.assertEqual(command[pos + 1], 'workbench.blind.worker')
            script = command[:pos] + ['-c', DRIVER] + command[pos + 2:]
            return launch(script + ['Done' if matched else 'discard-C', json.dumps(target)],
                          timeout=20, **options)

        with patch.object(exploration, 'enrollment', return_value=(sha(b'fixture'), device)), \
             patch.object(exploration, 'identify', return_value=('fixture', target)), \
             patch.object(exploration.subprocess, 'run', side_effect=simulate):
            result = queue.work(root, only=key, **mode)
        self.assertEqual(result['worker_exit'], 0 if matched else 2)
        self.assertEqual(result['cleanup'], 'confirmed')
        run = read(self.folder/'run.json')
        event, = run['events']
        self.assertEqual((run['actions'], event['kind'], len(run['sessions'])), (1, 'launch', 1))
        rows = event['device_pairs']
        self.assertEqual([r['matched'] for r in rows], [False, False, matched])
        self.assertEqual(rows[1]['host_ms'], event['rolling_pairs'][0]['ms'])
        self.assertEqual(len(run['frames']), int(matched))
        for path in self.folder.iterdir():
            self.assertNotIn(b'discard-', path.read_bytes())
        html = (self.folder/'report.html').read_text(encoding='utf-8')
        self.assertEqual(html.count('两次读树间隔 12 毫秒'), 3)
        self.assertIn('设备端配对 3 · ' + ('匹配' if matched else '丢弃'), html)
        self.assertIn(f"主机调用共 {rows[1]['host_ms']} 毫秒", html)
        check = self.cli()
        self.assertEqual((check.returncode, check.stderr), (0 if matched else 2, ''))
        return run

    def test_accepted_window_bound_to_its_session(self):
        run = self.build(True)
        self.assertEqual((self.folder/'frame-0001.png').read_bytes(), PNG)
        self.assertIn(b'text="Done"', (self.folder/'frame-0001.xml').read_bytes())
        for mutation in ('missing', 'late', 'lost', 'wrong', 'extra', 'roll'):
            with self.subTest(mutation=mutation):
                forged = deepcopy(run)
                event = forged['events'][0]
                rows = event['device_pairs']
                if mutation == 'missing':
                    del event['device_pairs']
                elif mutation == 'late':
                    rows[-1]['host_ms'] = 30_000
                elif mutation == 'lost':
                    del rows[0]
                elif mutation == 'wrong':
                    rows[-1]['matched'] = False
                elif mutation == 'extra':
                    rows[0]['private'] = 'forged'
                elif mutation == 'roll':
                    rows[1]['host_ms'] += 1
                self.reexport(forged)
                self.reject()
        self.reexport(run)
        task = read(self.folder/'task.json')
        del task['capture_mode']
        put(self.folder/'task.json', task)
        self.reject()

    def test_drift_has_no_frame_and_exact_diagnostic(self):
        run = self.build(False)
        self.assertEqual(run['capture_code'], 'drift')
        self.assertFalse(list(self.folder.glob('*.png')) + list(self.folder.glob('*.xml')))
        for mutation in ('first', 'last', 'matched', 'missing'):
            with self.subTest(mutation=mutation):
                forged = deepcopy(run)
                event = forged['events'][0]
                rows = event['device_pairs']
                if mutation in ('first', 'last'):
                    rows[0 if mutation == 'first' else -1]['host_ms'] += 1
                elif mutation == 'matched':
                    rows[-1]['matched'] = True
                else:
                    del event['device_pairs']
                self.reexport(forged)
                self.reject()
        self.reexport(run)
        self.assertEqual(self.cli().returncode, 2)
