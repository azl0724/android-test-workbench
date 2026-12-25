"""Exercise the private launcher and real console route without any phone or UI."""
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from scripts import mac_start as m
from workbench import console
from workbench.clone import queue


class Background(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (self.root/'device.lock').touch()
        m.atomic(self.root/'paths.json', b'{}')
        contract = self.root/'workbench/clone/contract.json'
        contract.parent.mkdir(parents=True)
        m.atomic(contract, m.canonical(dict(operator=dict(version=m.EXPLORER_VERSION))))
        self.env = dict(ATW_EXPLORE_PACKAGE='org.fixture.safe',
                        ATW_EXPLORE_INTENT='synthetic-single-operation',
                        ATW_CAPTURE_MODE='paired-v1')
        self.enterContext(patch.dict(os.environ, self.env))
        self.enterContext(patch.object(m, 'STORE', self.root))
        self.enterContext(patch.object(m.os, 'umask'))
        self.enterContext(patch.object(m, 'capture_option', return_value='paired-v1'))
        self.flow = SimpleNamespace(s=dict(explore_only=True, capture_mode='paired-v1'),
            host=SimpleNamespace(p=dict(bundle=self.root), guard=Mock()),
            start=Mock(side_effect=lambda f, explore_only: f()))
        self.enterContext(patch.object(m, 'Handoff', return_value=self.flow))
        self.enterContext(patch.object(m, 'Mac'))
        self.enterContext(patch('builtins.input', side_effect=AssertionError('prompt')))
        self.enterContext(patch.object(m, 'interact', side_effect=AssertionError('browser')))
        self.enterContext(patch.object(console.webbrowser, 'open', side_effect=AssertionError('browser')))
        for name in ('paired.execute_pair', 'exploration.identify', 'deepseek.call', 'deputy.dispatch'):
            stub = self.enterContext(patch('workbench.clone.' + name))
            self.addCleanup(stub.assert_not_called)
        self.server = self.enterContext(console.Console(self.root, explore_only=True))
        self.enterContext(patch.dict(m.PORT, console=self.server.server_port))
        thread = threading.Thread(target=self.server.serve_forever, args=(.01,))
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(self.server.shutdown)

    def repeated(self):
        os.environ.update(self.env)
        with self.assertRaises(m.Hold):
            m.main(['--explore-once'])
        self.assertEqual(self.flow.start.call_count, 1)

    def test_real_post_without_ui_replay_stays_single(self):
        with patch.object(queue, 'enqueue', wraps=queue.enqueue) as enqueue, \
                patch.object(queue, 'work', wraps=queue.work) as work:
            m.main(['--explore-once'])
            self.repeated()
            enqueue.assert_called_once()
            work.assert_called_once()
        row, = self.server.tasks()['tasks']
        self.assertEqual(row['package'], 'org.fixture.safe')
        marker, = self.root.glob('once-*.json')
        self.assertEqual(m.read(marker, True), dict(key=row['key'], phase='finished', status='blocked'))
        self.assertNotIn(b'org.fixture', marker.read_bytes())

    def test_lost_reply_retains_claim(self):
        with patch.object(m, 'request_once', side_effect=TimeoutError) as request:
            with self.assertRaises(TimeoutError):
                m.main(['--explore-once'])
            self.repeated()
            request.assert_called_once()
        marker, = self.root.glob('once-*.json')
        self.assertEqual(m.read(marker, True), dict(phase='reserved'))

    def test_no_target_inference_or_reuse_for_different_package(self):
        for key, bad in [('ATW_EXPLORE_PACKAGE',''), ('ATW_EXPLORE_PACKAGE','invalid'),
                         ('ATW_EXPLORE_INTENT','../invalid'), ('ATW_EXPLORE_INTENT','')]:
            with patch.dict(os.environ, self.env | {key: bad}), self.assertRaises(m.Hold):
                m.main(['--explore-once'])
        self.flow.start.assert_not_called()
        self.assertFalse(list(self.root.glob('once-*')))
        self.assertEqual(self.server.tasks()['tasks'], [])

    def test_already_busy_or_preclaimed_no_request(self):
        with patch.object(m, 'request_once') as send:
            with patch.object(m, 'get', return_value=dict(active='other')), self.assertRaises(m.Hold):
                m.main(['--explore-once'])
            os.environ.update(self.env)
            _, marker = m.once_args()
            marker.touch()
            with self.assertRaises(FileExistsError):
                m.submit_once(self.flow, 'org.fixture.safe', marker)
            send.assert_not_called()
