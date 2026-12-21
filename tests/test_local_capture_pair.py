"""T030. Offline receiver, fixed synthetic images, no driver or live app."""
import base64
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from experiments.paired_capture import receive, timing
from test_capture_drift import PNG, PKG, BARRIER, page
from workbench.blind.device import OutsideTarget, Phone
from workbench.blind.screen import navigation_view


class LocalPair(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.phone = Phone(self.folder, interpreter=navigation_view)
        self.phone.route = '/session/fixture'
        self.phone.package = PKG
        self.front = self.enterContext(patch.object(self.phone, 'front', return_value=PKG))
        self.calls = []
        self.data = dict(before=page('帮助'), after=page('帮助'), interval_ms=0, bitmap_ms=0, encode_ms=0,
                         image=base64.b64encode(PNG).decode(), schema=1)

    def rpc(self, tag):
        self.calls.append(tag)
        return json.dumps({'request_id': tag, **self.data}, ensure_ascii=False).encode()

    def tearDown(self):
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_one_call_round_trip_and_no_unchecked_action(self):
        timing.self_check()
        (view, xml, png, package), times = receive.capture_once(self.phone, self.rpc)
        self.assertEqual((xml, png, package, times['interval_ms']), (page('帮助').encode(), PNG, PKG, 0))
        self.assertEqual(view.state, navigation_view(xml.decode(), PKG, PKG).state)
        self.assertEqual((len(self.calls), self.front.call_count), (1, 2))
        stale = self.calls[0]
        self.data['request_id'] = stale
        with self.assertRaises(OutsideTarget):
            receive.capture_once(self.phone, self.rpc)
        self.assertNotEqual(stale, self.calls[-1])

    def test_encode_time_is_outside_observation_and_inside_call(self):
        self.data.update(interval_ms=145, bitmap_ms=23, encode_ms=1300)
        with patch.object(receive, 'monotonic_ns', side_effect=(0, 3_000_000_000)):
            _, metrics = receive.capture_once(self.phone, self.rpc)
        self.assertEqual(metrics, dict(interval_ms=145, bitmap_ms=23, encode_ms=1300, host_ms=3000))
        with patch.object(receive, 'monotonic_ns', side_effect=(0, 1_000_000_000)):
            with self.assertRaises(OutsideTarget):
                receive.capture_once(self.phone, self.rpc)

    def test_full_guards_and_valid_image_still_mandatory(self):
        original = self.data
        for override, code in ((dict(before=BARRIER), 'barrier'), (dict(after=BARRIER), 'post_barrier'),
                               (dict(after=page('支付')), 'drift'), (dict(after=page('关于')), 'drift'),
                               (dict(after=page('帮助', 'org.other')), 'tree'),
                               (dict(before=page('帮助').replace('package=', 'absent=')), 'tree'),
                               (dict(before='<hierarchy/>'), 'tree'),
                               (dict(image='YWJj'), 'invalid'), (dict(schema=True), 'invalid'),
                               (dict(external='private'), 'invalid'), (dict(interval_ms=True), 'invalid'),
                               (dict(bitmap_ms=1), 'invalid'), (dict(encode_ms=90001), 'invalid'),
                               (dict(bitmap_ms=False), 'invalid'), (dict(encode_ms=True), 'invalid'),
                               (dict(interval_ms=20000), 'invalid'), (dict(interval_ms=-1), 'invalid')):
            with self.subTest(code=code):
                self.data = dict(original, **override)
                with self.assertRaises(OutsideTarget) as error:
                    receive.capture_once(self.phone, self.rpc)
                self.assertEqual(error.exception.code, code)

    def test_stale_session_foreground_and_lost_response(self):
        def changed(t):
            self.phone.route = '/session/other'
            return self.rpc(t)
        def lost(t):
            self.calls.append(t)
            raise TimeoutError('private')
        for rpc in (changed, lost, lambda t: self.rpc(t)[:-1] + b',"schema":1}'):
            with self.assertRaises(OutsideTarget) as error:
                receive.capture_once(self.phone, rpc)
            self.assertNotIn('private', str(error.exception))
        self.assertEqual(len(self.calls), 3)
        self.front.side_effect = [PKG, 'org.other', 'org.other']
        for _ in range(2):
            with self.assertRaises(OutsideTarget) as error:
                receive.capture_once(self.phone, self.rpc)
            self.assertEqual(error.exception.code, 'foreground')
        self.assertEqual(len(self.calls), 4)
