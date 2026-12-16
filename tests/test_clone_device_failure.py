"""Exercise real identification parsing with a fully simulated subprocess."""
import json
import os
import subprocess
import unittest
from unittest.mock import patch

import test_clone_queue
from workbench.blind import device
from workbench.blind.common import read
from workbench.clone import queue


class TestDeviceFailure(unittest.TestCase):
    setUp = test_clone_queue.TestQueue.setUp

    def check_failure(self, stage, operation, limit):
        task = queue.work(self.root)
        self.assertEqual(read(self.q / 'task.json'), task)
        self.assertEqual((task['status'], task['exit_code'], task['error']),
                         ('blocked', 2, 'TimeoutExpired'))
        diagnostic = task['identify_timeout']
        self.assertGreaterEqual(diagnostic['elapsed_seconds'], 0)
        self.assertEqual(diagnostic, dict(
            stage=stage, preflight='queue', operation=operation, timeout_seconds=limit,
            elapsed_seconds=diagnostic['elapsed_seconds'], session_created=False))
        self.assertNotIn('private-', json.dumps(task))
        self.assertNotIn(task['key'], diagnostic.values())
        self.assertFalse((self.q / stage).exists())
        self.assertEqual(len(self.phones), int(stage == 'replay'))
        self.assertEqual(self.live, [])

    def simulate_timeout(self, index, operation):
        replies = ['private-serial device', 'private-model', '35',
                   'versionName=4.1.0 versionCode=763']
        calls = []

        def simulate(cmd, **kwargs):
            calls.append(cmd)
            if len(calls) == index + 1:
                raise subprocess.TimeoutExpired(cmd, kwargs['timeout'],
                                                output='private-output', stderr='private-error')
            return subprocess.CompletedProcess(cmd, 0, replies[len(calls)-1])

        with patch.dict(os.environ, AT01_ADB='private-path', ANDROID_SERIAL='private-serial',
                        AT01_MODEL='private-model'), patch.object(queue, 'identify', device.identify), \
                patch.object(subprocess, 'run', side_effect=simulate):
            self.check_failure('first', operation, 45)
        self.assertEqual(len(calls), index + 1)

    def test_select_device(self):
        self.simulate_timeout(0, 'select_device')

    def test_read_model(self):
        self.simulate_timeout(1, 'read_model')

    def test_read_sdk(self):
        self.simulate_timeout(2, 'read_sdk')

    def test_read_package(self):
        self.simulate_timeout(3, 'read_package')

    def test_resolve_activity(self):
        self.simulate_timeout(4, 'resolve_activity')

    def test_replay_timeout_preserves_first_cleanup(self):
        error = subprocess.TimeoutExpired(['private-path', 'devices', '-l'], 45)
        queue.identify.side_effect = [('synthetic', self.target), error]
        self.check_failure('replay', 'select_device', 45)
        self.assertEqual(queue.identify.call_count, 2)
        self.assertEqual(read(self.q / 'task.json')['cleanup'], 'confirmed')

    def test_unknown_command_nonfinite_timeout(self):
        queue.identify.side_effect = subprocess.TimeoutExpired('private-command', float('inf'))
        self.check_failure('first', 'unknown', None)
        queue.identify.assert_called_once_with(queue.HOST)

    def test_unrelated_timeout_has_no_identification_diagnostic(self):
        with patch.object(queue, 'Phone', side_effect=subprocess.TimeoutExpired('private-call', 5)):
            task = queue.work(self.root)
        self.assertEqual(task['error'], 'TimeoutExpired')
        self.assertNotIn('identify_timeout', task)

    def connect_failure(self, args, marker=None, cleanup=None):
        def fail(*unused, **kwargs):
            if marker:
                (self.q / 'first' / marker).write_text('{}')
            raise subprocess.TimeoutExpired(['private-adb', *args], 45, stderr='private-error')

        with (patch.object(queue, 'Phone', device.Phone),
              patch.object(queue, 'release', device.release if cleanup is None else lambda _: cleanup),
              patch.object(device.subprocess, 'run', side_effect=fail) as adb,
              patch.object(device, 'rpc', side_effect=AssertionError('unexpected RPC')) as rpc):
            task = queue.work(self.root)
            adb.assert_called_once()
            rpc.assert_not_called()
        self.assertEqual(task, read(self.q / 'task.json'))
        self.assertEqual((task['error'], task['exit_code']), ('TimeoutExpired', 2))
        self.assertNotIn('private-', json.dumps(task))
        return task

    def test_connect_preflight_preserves_restoration_and_next_task_can_start(self):
        task = self.connect_failure(['devices', '-l'])
        self.assertTrue(task['restored'])
        self.assertEqual(task['cleanup'], 'not_created')
        diagnostic = task['identify_timeout']
        self.assertEqual(diagnostic, dict(stage='first', preflight='connect', operation='select_device',
                                         timeout_seconds=45, elapsed_seconds=diagnostic['elapsed_seconds'],
                                         session_created=False))
        queue.enqueue(self.root, 'two')
        queue.identify.side_effect = RuntimeError('stop before connecting')
        self.assertEqual(queue.work(self.root)['key'], 'two')

    def assert_still_blocked(self, task):
        self.assertFalse(task['restored'])
        self.assertNotIn('identify_timeout', task)
        queue.enqueue(self.root, 'two')
        with self.assertRaisesRegex(RuntimeError, '清理未确认'):
            queue.work(self.root)

    def test_unknown_connect_timeout_stays_blocked(self):
        self.assert_still_blocked(self.connect_failure(['private-command']))

    def test_creation_marker_stays_blocked(self):
        self.assert_still_blocked(self.connect_failure(['devices', '-l'], 'session.private.json'))

    def test_action_marker_stays_blocked(self):
        self.assert_still_blocked(self.connect_failure(['devices', '-l'], 'actions.json'))

    def test_unconfirmed_cleanup_stays_blocked(self):
        self.assert_still_blocked(self.connect_failure(['devices', '-l'], cleanup='unknown'))

    def test_timeout_outside_identify_with_matching_command_stays_blocked(self):
        error = subprocess.TimeoutExpired(['private-adb', 'devices', '-l'], 45)
        with (patch.object(queue, 'Phone', device.Phone), patch.object(queue, 'release', device.release),
              patch.object(device.Phone, 'connect', side_effect=error)):
            self.assert_still_blocked(queue.work(self.root))
