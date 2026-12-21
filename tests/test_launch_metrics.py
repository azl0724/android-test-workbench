"""T025. Use the actual scoped session, capture, report and offline verifier."""
import base64
import json
import unittest
from unittest.mock import patch

import test_blocked_launch as blocked
from test_capture_drift import PNG
from workbench import console
from workbench.blind.common import read
from workbench.blind.report import launch_metrics


DRIVER = blocked.FAKE.split('device.rpc =')[0] + """
values = iter(range(14))
def reply(method, path, *args, **kwargs):
    if path.endswith('/appium/settings'):
        return dict(waitForIdleTimeout=100)
    if path.endswith('/current_package'):
        return target['package']
    if path.endswith('/source'):
        n = next(values)
        nodes = ''.join(
            f'<node package="{target["package"]}" text="{text}" class="android.widget.Button" '
            f'bounds="[0,{i*110}][200,{i*110+98}]" enabled="true" displayed="true" clickable="true"/>'
            for i, text in enumerate(['帮助', '购买', f'privatevalue{chr(97+n)}']))
        return '<hierarchy>' + nodes + '</hierarchy>'
    if path.endswith('/screenshot'):
        return %r
    return dict(sessionId='session', ready=True)
device.rpc = reply
runpy.run_module('workbench.blind.worker', run_name='__main__')
""" % base64.b64encode(PNG).decode()


class LaunchDiagnostics(unittest.TestCase):
    build = blocked.BlockedLaunch.build
    cli = blocked.BlockedLaunch.cli
    reject = blocked.BlockedLaunch.reject
    reexport = blocked.BlockedLaunch.reexport

    def test_anonymous_launch_counts_and_strict_report(self):
        with patch.object(blocked, 'FAKE', DRIVER):
            self.build()
        run = read(self.folder / 'run.json')
        event, = run['events']
        result = self.cli()
        self.assertEqual((result.returncode, result.stderr), (2, ''))
        self.assertFalse(json.loads(result.stdout)['minimum_met'])
        self.assertEqual((run['frames'], run['entries'], run['actions']), ([], [], 1))
        self.assertFalse(read(self.folder / 'cases.json')['cases'])
        data = event['launch_diagnostic']
        self.assertEqual(data['inventory'], dict(reads=5, controls=3, repeated=2, navigable=1))
        self.assertEqual(len(data['windows_ms']), 2)
        self.assertIn('不计入入口或覆盖', self.original['report.html'].decode())
        self.assertNotIn(b'privatevalue', b''.join(self.original.values()))
        summary = console.snapshot(self.folder)['run_summary']
        self.assertEqual(summary['导航覆盖']['发现入口'], 0)
        self.assertIsNone(summary['导航覆盖']['入口覆盖率'])
        self.assertEqual(summary['首屏采样诊断（未点击，不计覆盖）']['其中符合导航规则'], 1)
        bad = [dict(data, inventory=dict(data['inventory'], **changes))
               for changes in (dict(navigable=True), dict(reads=6), dict(reads=1), dict(repeated=4),
                               dict(navigable=3), dict(label='private'), dict(controls=10001))]
        bad.extend(dict(data, windows_ms=v) for v in ([0], [True, 2], [-1, 0], ['123', 0]))
        for forged in bad:
            with self.subTest(forged=forged):
                event['launch_diagnostic'] = forged
                self.assertEqual(launch_metrics(run), {})
                self.reexport(run)
                self.reject()
        event['launch_diagnostic'] = dict(data, windows_ms=[30000, 60000])
        self.reexport(run)
        self.reject()
        event['launch_diagnostic'] = data
        event['drift_checks'][1] = ['shape']
        self.reexport(run)
        self.reject()
