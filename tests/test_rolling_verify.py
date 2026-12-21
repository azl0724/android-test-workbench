"""T029. Verify a real worker's accepted rolling frame and re-exported timing conflicts."""
import base64
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

import test_blocked_launch as blocked
from test_capture_drift import DISCARDED_PNG, PNG
from workbench.blind.common import read


# Lose the initial pair and the first spare pair. Only the third image is
# enclosed by matching reads, and its unknown button must never be tapped.
DRIVER = blocked.FAKE.split('device.rpc =')[0] + """
labels = iter(['discard-A', 'discard-A', 'discard-B', 'discard-B', 'discard-B', 'Done', 'Done'])
images = iter([%r, %r, %r])
def reply(method, path, *args, **kwargs):
    if path.endswith('/appium/settings'):
        return dict(waitForIdleTimeout=100)
    if path.endswith('/current_package'):
        return target['package']
    if path.endswith('/source'):
        return (f'<hierarchy><node package="{target["package"]}" text="{next(labels)}" '
                'class="Button" enabled="true" clickable="true"/></hierarchy>')
    if path.endswith('/screenshot'):
        device.time.sleep(.72)
        return next(images)
    if path in ('/status', '/session', '/session/fake', '/session/fake/execute/sync'):
        return dict(sessionId='fake', ready=True)
    raise AssertionError('unexpected RPC')
device.rpc = reply
runpy.run_module('workbench.blind.worker', run_name='__main__')
""" % tuple(base64.b64encode(image).decode() for image in (DISCARDED_PNG, DISCARDED_PNG, PNG))


class RollingVerification(unittest.TestCase):
    build = blocked.BlockedLaunch.build
    cli = blocked.BlockedLaunch.cli
    reject = blocked.BlockedLaunch.reject
    reexport = blocked.BlockedLaunch.reexport

    def test_accepted_pair_is_bound_to_its_launch_and_session(self):
        with patch.object(blocked, 'FAKE', DRIVER):
            self.build(expected_exit=0)
        run = read(self.folder/'run.json')
        event, = run['events']
        frame, = run['frames']
        self.assertEqual((run['actions'], event['kind'], event['after']), (1, 'launch', frame['name']))
        self.assertEqual(len(event['rolling_pairs']), 1)
        self.assertEqual(self.original[frame['name']+'.png'], PNG)
        self.assertIn(b'text="Done"', self.original[frame['name']+'.xml'])
        self.assertNotIn(b'discard-', b''.join(self.original.values()))
        result = self.cli()
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        summary = json.loads(result.stdout)
        self.assertEqual(summary['frames'], 1)
        self.assertFalse(summary['minimum_met'])

        # Rebuild the task hashes and report each time. A rejection must be
        # caused by the impossible timing, not a stale export.
        for zero, late, inflated in ((True, False, False), (False, True, False),
                                     (False, False, True), (False, True, True)):
            with self.subTest(zero_elapsed=zero, after_cleanup=late, inflated_window=inflated):
                forged = deepcopy(run)
                if zero:
                    forged['elapsed'] = 0.0
                if late:
                    forged['frames'][0]['at'] = '2099-01-01T00:00:00.000+00:00'
                if inflated:
                    forged['events'][0]['rolling_pairs'][0]['ms'] = 29999
                self.reexport(forged)
                self.reject()
        self.reexport(run)
        self.assertEqual(self.cli().returncode, 0)
