"""Locate a rejected first observation without an additional device read."""
import unittest
from unittest.mock import patch

import test_ondevice as paired
from test_capture_drift import BARRIER, FRONT, page
from workbench.blind.common import read
from workbench.blind.device import OutsideTarget, SETTINGS, valid_foreground_check


LAUNCH = '/execute/sync'
PROBE = [FRONT, '/source', FRONT]


class ForegroundPhase(unittest.TestCase):
    def setUp(self):
        paired.OnDevice.setUp(self)
        self.idle = 150
        self.reject_at = 1

    def reply(self, method, path, body, timeout):
        if path.endswith(FRONT) and self.calls.count(FRONT) + 1 == self.reject_at:
            self.calls.append(FRONT)
            return 'org.private.foreground'
        return paired.OnDevice.reply(self, method, path, body, timeout)

    def check_rejection(self, stage, index):
        with self.assertRaises(OutsideTarget) as exc:
            self.engine.discover()
        self.assertEqual(exc.exception.code, 'foreground')
        run = read(self.root/'run.json')
        self.assertEqual(run['foreground_check'], dict(stage=stage, index=index))
        self.assertEqual(run['frames'], [])
        self.assertEqual(run['actions'], 1)
        self.assertEqual(self.calls.count(LAUNCH), 1)
        self.assertNotIn('/screenshot', self.calls)
        for p in self.root.iterdir():
            self.assertNotIn(b'org.private.foreground', p.read_bytes())
            self.assertNotIn(p.suffix, ('.xml', '.png'))

    def test_before_first_source(self):
        self.check_rejection('before_source', 1)
        self.assertEqual(self.calls, [LAUNCH, SETTINGS, FRONT])

    def test_after_sixth_source(self):
        self.sources = iter([page('支付')] * 6)
        self.reject_at = 12
        self.check_rejection('after_source', 6)
        self.assertEqual(self.calls, [LAUNCH, SETTINGS] + PROBE * 6)

    def test_after_pair_uses_last_source_index(self):
        self.reject_at = 5
        self.check_rejection('after_pair', 2)
        self.assertEqual(self.calls, [LAUNCH, SETTINGS] + PROBE * 2 + ['pair', FRONT])

    def test_existing_spare_has_its_own_probe_index(self):
        self.responses = [paired.pair(page('discard-0'), page('discard-1'))]
        self.reject_at = 6
        self.check_rejection('before_source', 1)
        self.assertEqual(self.calls, [LAUNCH, SETTINGS] + PROBE * 2 + ['pair', FRONT, SETTINGS, FRONT])

    def test_rolled_window_foreground_is_after_the_same_pair(self):
        self.responses = [paired.pair(page('discard-0'), page('discard-1'))] * 2
        self.reject_at = 11
        self.check_rejection('after_pair', 2)
        self.assertEqual(self.calls, [LAUNCH] + ([SETTINGS] + PROBE * 2 + ['pair', FRONT]) * 2 + [FRONT])

    def test_failed_settings_restore_preserves_original_rejection(self):
        self.idle = 10000
        self.reject_at = 5
        self.fail_restore = True
        self.check_rejection('after_pair', 2)
        self.assertEqual(len(self.requests), 1)

    def test_barrier_is_not_a_foreground_rejection(self):
        self.reject_at = 2
        self.sources = iter([BARRIER])
        with self.assertRaises(OutsideTarget) as exc:
            self.engine.discover()
        self.assertEqual(exc.exception.code, 'barrier')
        self.assertNotIn('foreground_check', self.run_data)
        self.assertEqual(self.calls, [LAUNCH, SETTINGS, FRONT, '/source'])

    def test_replay_does_not_get_discovery_diagnostics(self):
        with self.assertRaises(OutsideTarget):
            self.engine.move('launch', 'C0001')
        self.assertNotIn('foreground_check', self.run_data)

    def test_no_diagnostic_after_an_earlier_event(self):
        self.run_data['events'].append(dict(kind='launch'))
        with self.assertRaises(OutsideTarget):
            self.engine.discover()
        self.assertNotIn('foreground_check', self.run_data)

    def test_ordinary_capture_unchanged(self):
        with patch.dict('os.environ', ATW_CAPTURE_MODE=''), patch.object(self.phone, 'paired', False):
            with self.assertRaises(OutsideTarget):
                self.engine.discover()
        self.assertNotIn('foreground_check', self.run_data)
        self.assertEqual(self.calls, [LAUNCH, FRONT])

    def test_closed_schema_rejects_private_or_invalid_values(self):
        for check in (None, {}, dict(stage='private', index=1), dict(stage='before_source', index=True),
                      dict(stage='after_source', index=7), dict(stage='after_pair', index=0),
                      dict(stage='before_source', index=1, package='private')):
            self.assertFalse(valid_foreground_check(check))
