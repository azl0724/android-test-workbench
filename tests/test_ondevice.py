"""Paired capture on a scoped Phone, with local, synthetic W3C responses only."""
import base64
import json
import os
import unittest
from unittest.mock import patch

import test_capture_drift as fixtures
from test_capture_drift import BARRIER, DISCARDED_PNG, FRONT, PKG, PNG, STABLE, page
from workbench.blind import worker
from workbench.blind.common import put, read
from workbench.blind.device import (MAX_PAIR_REPLY, PAIR_SCRIPT, OutsideTarget, Phone, RemoteError,
                                    SETTINGS, rpc as send, valid_device_pairs)
from workbench.blind.engine import Limit, Stopped, UnknownAction
from workbench.blind.screen import navigation_view


def pair(before=STABLE, after=STABLE, image=PNG, **extra):
    return dict(schema=1, before=before, after=after, image=base64.b64encode(image).decode(),
                interval_ms=230, bitmap_ms=58, encode_ms=97) | extra


def row(matched=True, **extra):
    return dict(host_ms=1500, interval_ms=230, bitmap_ms=58, encode_ms=97, matched=matched) | extra


def dynamic(label):
    return page('帮助').replace('</hierarchy>', page(label).split('<hierarchy>')[1])


class OnDevice(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, ATW_CAPTURE_MODE='paired-v1'))
        fixtures.CaptureDrift.setUp(self)
        self.focus = self.enterContext(patch('workbench.blind.device.focus_snapshot', return_value='ready'))
        self.sources = iter([STABLE] * 50)
        self.responses = [pair()]
        self.requests = []
        self.duration = 1500
        self.fail_restore = False
        self.enterContext(patch('workbench.blind.device.time.monotonic_ns',
                                side_effect=lambda: len(self.requests) * self.duration * 1_000_000))

    def reply(self, method, path, body, timeout):
        if path.endswith(FRONT) and self.foreign_after_shot and self.requests:
            return 'org.other'
        if path.endswith(SETTINGS) and method == 'POST' and self.fail_restore and self.requests:
            raise TimeoutError('discard')
        if (body or {}).get('script') != PAIR_SCRIPT:
            return fixtures.CaptureDrift.reply(self, method, path, body, timeout)
        self.assertEqual((method, path), ('POST', '/session/fake/execute/sync'))
        request = body['args'][0]['request_id']
        self.assertRegex(request, '^[a-f0-9]{32}$')
        self.assertEqual(body, {'script': PAIR_SCRIPT, 'args': [{'request_id': request}]})
        self.assertNotIn(request, self.requests)
        self.requests.append(request)
        self.assertEqual(self.calls[-1], FRONT)
        self.calls.append('pair')
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        if callable(response):
            return response(method, path, body, timeout)
        return {'request_id': request} | response

    def test_scoped_caps_and_legacy_isolation(self):
        target = dict(package=PKG, activity=PKG + '/.Main')
        for phone in (self.phone, Phone(self.root)):
            with patch('workbench.blind.device.require_capture_assistants') as preflight, \
                    patch('workbench.blind.device.identify', return_value=('fake', target.copy())), \
                    patch('workbench.blind.device.rpc',
                          side_effect=[{'ready': True}, {'sessionId': 'fake'}]) as transport:
                phone.connect(target)
            self.assertEqual(preflight.call_count, int(phone.scoped))
            caps = transport.call_args.args[2]['capabilities']['alwaysMatch']
            self.assertIs(caps.get('appium:skipServerInstallation'), True if phone.scoped else None)
            self.assertIs(caps['appium:skipDeviceInitialization'], True)
            self.assertIs(caps['appium:autoLaunch'], False)
            self.assertEqual(caps['appium:appPackage'], PKG)
        with patch.dict(os.environ, ATW_CAPTURE_MODE='paired-v2'):
            with self.assertRaises(OutsideTarget):
                Phone(self.root, interpreter=navigation_view).connect(target)
        with patch.dict(os.environ, ATW_CAPTURE_MODE=''), self.assertRaises(OutsideTarget):
            self.phone.observe()
        self.assertEqual(self.calls, [])

    def test_worker_rejects_mode_mismatch_before_connect(self):
        task = dict(target={'package': PKG}, capture_mode='paired-v1', profile='explore',
                    origin='console', manifest={}, retest_of=None)
        worker.check_capture_mode(task)
        for keys in (dict(profile='other'), dict(origin='other'), dict(capture_mode='paired-v2'),
                     dict(capture_mode=None), dict(capture_mode='')):
            with self.assertRaises(RuntimeError):
                worker.check_capture_mode(task | keys)
        with patch.dict(os.environ):
            del os.environ['ATW_CAPTURE_MODE']
            with self.assertRaises(RuntimeError):
                worker.check_capture_mode(task)
            with self.assertRaises(RuntimeError):
                worker.check_capture_mode(task | dict(capture_mode=None))
            del task['capture_mode']
            worker.check_capture_mode(task)
        put(self.root/'task.json', task)
        put(self.root/'run.json', self.run_data)
        with patch.object(worker, 'audit', return_value=lambda: None), \
                patch.object(worker, 'manifest', return_value={}), patch.object(worker, 'Phone') as phone, \
                patch.object(worker.signal, 'signal'):
            self.assertEqual(worker.execute(self.root, os.getppid()), 1)
            phone.assert_not_called()
        self.assertEqual(read(self.root/'run.json')['sessions'], [])

    def test_only_first_session_launch_keeps_a_copy(self):
        first = self.engine.move('launch', '探索')
        self.assertIs(first['session_start'], True)
        self.assertEqual(first['device_pairs'], [row()])
        self.phone.device_pairs[0]['host_ms'] = 900
        self.assertEqual(first['device_pairs'], [row()])
        self.responses = [pair()]
        second = self.engine.move('launch', '重访')
        self.assertNotIn('device_pairs', second)
        self.assertEqual(first['device_pairs'], [row()])

    def test_confirmed_launch_pairs_after_one_safe_probe(self):
        self.sources = iter([dynamic('促销甲')] * 6)
        captured = dynamic('促销乙')
        self.responses = [pair(captured, captured)]
        event = self.engine.move('launch', '探索')
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.assertEqual(self.calls.count('/source'), 1)
        self.assertEqual(self.calls.count('pair'), 1)
        self.assertNotIn('/screenshot', self.calls)
        self.assertEqual(event['device_pairs'], [row()])
        self.assertEqual((self.root/'frame-0001.xml').read_bytes(), captured.encode())
        self.assertEqual((self.root/'frame-0001.png').read_bytes(), PNG)
        self.assertEqual(self.settings, [150, 10000])

    def test_risk_transition_and_pair_own_xml(self):
        self.sources = iter([page('支付')] * 3 + [page('帮助')] * 2)
        self.engine.discover()
        self.assertEqual(self.calls.count('/source'), 5)
        self.assertEqual(self.calls.count('pair'), 1)
        self.assertNotIn('/screenshot', self.calls)
        self.assertEqual(self.calls[self.calls.index('pair') + 1], FRONT)
        self.assertEqual(self.phone.device_pairs, [row()])
        self.assertEqual(self.settings, [150, 10000])
        self.assertEqual((self.root/'frame-0001.xml').read_bytes(), STABLE.encode())
        self.assertEqual((self.root/'frame-0001.png').read_bytes(), PNG)
        self.assertFalse((self.root/'pending.xml').exists())
        for file in self.root.iterdir():
            self.assertNotIn(self.requests[0].encode(), file.read_bytes())

    def test_moving_labels_start_after_two_independent_probes(self):
        self.sources = iter(map(dynamic, ['促销甲', '促销乙', '促销丙']))
        self.responses = [pair(dynamic('促销丁'), dynamic('促销丁'))]
        _, xml, _, _ = self.phone.observe(launching=True)
        self.assertEqual(self.calls.count('/source'), 3)
        self.assertEqual(xml, dynamic('促销丁').encode())

    def test_all_risk_is_not_an_early_stop_even_during_spare(self):
        self.sources = iter([STABLE] * 2 + [page('支付')] * 2 + [BARRIER])
        self.responses = [pair(STABLE, page('discard-2'))]
        with self.assertRaises(OutsideTarget) as exc:
            self.engine.discover()
        self.assertEqual(exc.exception.code, 'barrier')
        self.assertEqual(self.calls.count('pair'), 1)
        self.assertEqual(self.phone.device_pairs, [row(False)])
        self.assertEqual(self.run_data['frames'], [])

    def test_drift_rolls_whole_pairs_once_per_read_and_never_relaunches(self):
        self.responses = [pair(page('discard-0'), page('discard-1'), DISCARDED_PNG),
                          pair(page('discard-2'), page('discard-3'), DISCARDED_PNG), pair()]
        self.engine.discover()
        self.assertEqual(self.phone.device_pairs, [row(False), row(False), row()])
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.assertNotIn('/screenshot', self.calls)
        self.assertEqual(self.calls.count('pair'), 3)
        self.assertEqual([e['action'] for e in read(self.root/'actions.json')], ['launch'])
        self.assertEqual(self.run_data['events'][0]['rolling_pairs'][0]['ms'], 1500)
        self.assertEqual((self.root/'frame-0001.xml').read_bytes(), STABLE.encode())
        self.assertEqual((self.root/'frame-0001.png').read_bytes(), PNG)
        fixtures.CaptureDrift.check_no_discarded_data(self)
        self.responses = [pair()]
        self.phone.observe()
        self.assertEqual(self.phone.device_pairs, [row()])

    def test_spare_roll_limit(self):
        self.responses = [pair(page('discard-0'), page('discard-1'))] * 6
        with self.assertRaises(OutsideTarget) as exc:
            self.engine.discover()
        self.assertEqual(exc.exception.code, 'drift')
        self.assertEqual(self.calls.count('pair'), 5)
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.assertEqual(self.phone.device_pairs, [row(False)] * 5)
        self.assertTrue(valid_device_pairs(self.phone.device_pairs))
        self.assertEqual(len(self.phone.rolling_pairs), 3)
        self.assertEqual(self.run_data['frames'], [])

    def test_new_policy_cannot_roll(self):
        self.responses = [pair(page('discard-0'), page('discard-1')),
                          pair(page('帮助'), page('支付')), pair()]
        with self.assertRaises(OutsideTarget) as exc:
            self.engine.discover()
        self.assertEqual(exc.exception.code, 'drift')
        self.assertEqual(self.calls.count('pair'), 2)
        self.assertEqual(self.phone.rolling_pairs, [])
        self.assertEqual(self.run_data['frames'], [])

    def test_timeout_or_wrong_driver_cannot_retry_or_fall_back(self):
        for error in (TimeoutError('discard'), ConnectionError('discard'), RemoteError('discard')):
            self.responses = [error, pair()]
            with self.subTest(error=type(error)), self.assertRaises(OutsideTarget) as exc:
                self.phone.observe(launching=True)
            self.assertNotIn('discard', str(exc.exception))
            self.assertEqual(len(self.responses), 1)
            self.assertEqual(self.phone.device_pairs, [])
            self.assertEqual(self.idle, 10000)
        self.assertNotIn('/screenshot', self.calls)
        self.assertFalse((self.root/'observation-retries.json').exists())

    def test_ambiguous_settings_restore_never_retries_drift(self):
        self.fail_restore = True
        self.responses = [pair(page('discard-0'), page('discard-1')), pair()]
        with self.assertRaises(OutsideTarget) as exc:
            self.engine.discover()
        self.assertEqual(exc.exception.code, 'invalid')
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.assertEqual(self.run_data['frames'], [])
        self.assertEqual(self.phone.device_pairs, [])
        self.assertNotIn('device_pairs', self.run_data['events'][0])

    def test_ambiguous_restore_drops_uncommitted_match(self):
        self.fail_restore = True
        with self.assertRaises(OutsideTarget):
            self.engine.discover()
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.phone.device_pairs, [])
        self.assertNotIn('device_pairs', self.run_data['events'][0])
        self.assertEqual(self.run_data['frames'], [])

    def test_uncertain_launch_never_observes_or_restarts(self):
        self.launch_timeout = True
        with self.assertRaises(UnknownAction):
            self.engine.discover()
        self.assertEqual(self.calls, ['/execute/sync'])
        self.assertEqual(self.requests, [])
        self.assertEqual(self.settings, [])
        self.focus.assert_not_called()
        self.assertNotIn('resampled', self.run_data['events'][0])
        self.assertEqual(self.run_data['frames'], [])

    def test_lost_foreground_read_does_not_resubmit(self):
        self.timeout_after_source = 1
        with self.assertRaises(OutsideTarget):
            self.phone.observe(launching=True)
        self.assertEqual(self.calls.count('/source'), 1)
        self.assertEqual(self.requests, [])
        self.timeout_after_source = None
        self.foreign_after_shot = True
        with self.assertRaises(OutsideTarget) as exc:
            self.phone.observe(launching=True)
        self.assertEqual(exc.exception.code, 'foreground')
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.phone.device_pairs, [])

    def test_changed_session_during_capture(self):
        def switch(*_):
            self.phone.route = '/session/other'
            return pair(request_id=self.requests[0])
        self.responses = [switch]
        self.idle = 150
        with self.assertRaises(OutsideTarget):
            self.phone.observe(launching=True)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.phone.device_pairs, [])

    def test_stop_and_budget_after_response(self):
        for reason in (Stopped, Limit):
            def guard():
                if self.requests:
                    raise reason()
            self.phone.retry_guard = guard
            self.requests.clear()
            self.responses = [pair()]
            with self.assertRaises(reason):
                self.phone.observe(launching=True)
            self.assertEqual(len(self.requests), 1)
            self.assertEqual(self.phone.device_pairs, [])
            self.assertEqual(self.run_data['frames'], [])

    def test_invalid_content_and_strict_schema(self):
        for field in (dict(schema=True), dict(request_id='0' * 32), dict(extra=None),
                      dict(interval_ms=True), dict(bitmap_ms=-1), dict(encode_ms=1400),
                      dict(image='invalid'), dict(image=base64.b64encode(PNG + b'x').decode()),
                      dict(before=BARRIER), dict(after=BARRIER), dict(after=page('discard', 'org.other')),
                      dict(before=STABLE.replace('package', 'password="true" package')),
                      dict(before=STABLE.replace('package', 'extra')),
                      dict(before='<!DOCTYPE hierarchy>' + STABLE),
                      dict(after='<hierarchy>discard'), dict(after='\ud800')):
            self.responses = [pair() | field]
            with self.subTest(field=list(field)), self.assertRaises(OutsideTarget) as exc:
                self.phone.observe(launching=True)
            self.assertNotIn('discard', str(exc.exception))
            self.assertEqual(self.phone.device_pairs, [])
        self.assertNotIn('/screenshot', self.calls)
        self.assertFalse((self.root/'pending.xml').exists())

    def test_original_http_body_is_bounded_and_duplicate_keys_rejected(self):
        def wire(method, path, body, timeout):
            raw = json.dumps({'value': pair(request_id=self.requests[-1])}).encode()
            with patch('workbench.blind.device.http.client.HTTPConnection') as connection:
                response = connection.return_value.getresponse.return_value
                response.status = 200
                response.length = None
                response.read.return_value = transform(raw)
                try:
                    return send(method, path, body, timeout)
                finally:
                    response.read.assert_called_once_with(MAX_PAIR_REPLY + 1)
                    connection.return_value.close.assert_called_once()
        for transform in (lambda raw: b'{"value": null,' + raw[1:],
                          lambda raw: raw.replace(b'"schema"', b'"schem\\u0061": 1, "schema"'),
                          lambda raw: b'{"other": 0,' + raw[1:],
                          lambda raw: raw + b'discard', lambda raw: b'\xff'):
            self.responses = [wire]
            with self.assertRaises(OutsideTarget):
                self.phone.observe(launching=True)
            self.assertEqual(self.phone.device_pairs, [])
        transform = lambda raw: raw
        self.responses = [wire]
        self.assertEqual(self.phone.observe(launching=True)[2], PNG)
        self.assertEqual(self.phone.device_pairs, [row()])

    def test_oversized_or_truncated_w3c_reply(self):
        for length in (0, MAX_PAIR_REPLY + 1, 512, None):
            with patch('workbench.blind.device.http.client.HTTPConnection') as connection:
                response = connection.return_value.getresponse.return_value
                response.status = 200
                response.length = length
                response.read.return_value = b'x' * (511 if length == 512 else 513)
                self.responses = [send]
                with self.assertRaises(OutsideTarget), patch('workbench.blind.device.MAX_PAIR_REPLY', 512):
                    self.phone.observe(launching=True)
                if length in (512, None):
                    response.read.assert_called_once_with(513)
                else:
                    response.read.assert_not_called()
                self.assertEqual(self.phone.device_pairs, [])

    def test_closed_metrics(self):
        self.assertTrue(valid_device_pairs([row(False)] * 4 + [row()]))
        for rows in ([], [row()] * 2, [row(False)] * 6, [row(excess='discard')],
                     [row(1)], [row(host_ms=True)], [row(bitmap_ms=231)], [row(host_ms=324)],
                     [row(host_ms=1_200_001)], [row(host_ms=50_000, interval_ms=30_001)],
                     [row(host_ms=100_000, encode_ms=90_001)]):
            self.assertFalse(valid_device_pairs(rows))
