"""No paired-v1 session after the device services disappear or change."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from workbench.blind import device as d
from workbench.blind.screen import navigation_view
from workbench.blind.engine import Stopped


class AssistantGate(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, ATW_CAPTURE_MODE='paired-v1'))
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.phone = d.Phone(self.home, interpreter=navigation_view)
        self.target = dict(package='org.example.app', activity='org.example.app/.Main')
        self.enterContext(patch.object(d, 'identify', return_value=('fixture', self.target.copy())))
        self.rpc = self.enterContext(patch.object(d, 'rpc',
            side_effect=[{'ready': True}, {'sessionId': 'synthetic'}]))
        self.adb = self.enterContext(patch.object(d, 'adb'))
        self.ok = ['10']
        for i, checksum in enumerate(d.CAPTURE_APKS.values()):
            path = '/data/app/~~abc==/fixture-%d/base.apk' % i
            self.ok += ['package:'+path, checksum+'  '+path]
        self.ok += ['instrumentation:dev.workbench.uiautomator2.server.test/androidx.test.runner.AndroidJUnitRunner '
                    '(target=dev.workbench.uiautomator2.server)', '10']

    def test_identity_before_session_post(self):
        self.adb.side_effect = self.ok
        self.phone.connect(self.target)
        self.assertEqual(len(self.ok), 7)
        self.assertEqual([c.args[:2] for c in self.rpc.call_args_list], [('GET', '/status'), ('POST', '/session')])
        self.assertEqual([c.args for c in self.adb.call_args_list][1::2], [
            ('-s', 'fixture', 'shell', 'pm', 'path', '--user', '10', d.CAPTURE_HELPER),
            ('-s', 'fixture', 'shell', 'pm', 'path', '--user', '10', d.CAPTURE_HELPER+'.test'),
            ('-s', 'fixture', 'shell', 'pm', 'list', 'instrumentation', d.CAPTURE_HELPER)])

    def test_fail_closed_no_marker_or_session(self):
        for i, bad in [(0, '-1'), (1, ''), (1, 'package:/data/app/../base.apk'),
                       (2, '0'*64+'  '+self.ok[2].split()[-1]), (3, self.ok[3]+'\n'+self.ok[3]),
                       (4, self.ok[2]), (5, self.ok[5]+'\nother'), (6, '0'), (6, TimeoutError('private'))]:
            with self.subTest(i=i):
                self.adb.reset_mock()
                self.rpc.reset_mock()
                self.rpc.side_effect = [{'ready': True}]
                self.adb.side_effect = self.ok[:i]+[bad]
                with self.assertRaises(d.OutsideTarget) as exc:
                    self.phone.connect(self.target)
                self.assertEqual(exc.exception.code, 'assistants')
                self.assertNotIn('private', str(exc.exception))
                self.assertEqual(self.adb.call_count, i+1)
                self.assertEqual(self.rpc.call_count, 1)
                self.assertEqual(d.release(self.home), 'not_created')
                self.assertEqual(list(self.home.iterdir()), [])

    def test_stop_before_each_check(self):
        self.adb.side_effect = self.ok
        def stop():
            if self.adb.call_count == 3:
                raise Stopped()
        with self.assertRaises(Stopped):
            d.require_capture_assistants('fixture', stop)
        self.assertEqual(self.adb.call_count, 3)
