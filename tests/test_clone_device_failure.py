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
            stage=stage, operation=operation, timeout_seconds=limit,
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
