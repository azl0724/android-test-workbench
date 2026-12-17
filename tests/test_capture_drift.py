"""T005: synthetic Appium responses, real scoped capture and evidence writes."""
import base64
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from workbench.blind.common import read
from workbench.blind.device import OutsideTarget, Phone, RESAMPLE_IDLE_MS, SETTINGS, W3C, valid_screenshot
from workbench.blind.engine import Engine, Stopped, blank
from workbench.blind.screen import navigation_view


PKG = 'org.example.gallery'
PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4nGNg+A8AAQIBAEK+vGgAAAAASUVORK5CYII=')
DISCARDED_PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4nGP4/x8AAwAB//wl3FEAAAAASUVORK5CYII=')
FRONT = '/appium/device/current_package'


def page(label, package=PKG):
    return (f'<hierarchy><node package="{package}" text="{label}" class="Button" '
            'enabled="true" clickable="true"/></hierarchy>')


# Six distinct pre-screenshot views, then one fresh source after the screenshot.
INITIAL = [page(f'discard-{i}') for i in range(6)]
DRIFT = page('discard-6')
BARRIER = page('请先登录')
STABLE = page('完成页')
FIRST_ATTEMPT = (['/execute/sync'] + [FRONT, '/source', FRONT] * 6
                 + ['/screenshot', FRONT, '/source', FRONT])


def chunk(tag, payload=b''):
    return (struct.pack('>I', len(payload)) + tag + payload
            + struct.pack('>I', zlib.crc32(tag + payload)))


def header(width=1, height=1, color=6):
    return PNG[:8] + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, color, 0, 0, 0))


class ScreenshotFormat(unittest.TestCase):
    def test_grayscale_and_android_colors_with_split_stream(self):
        self.assertTrue(valid_screenshot(PNG))
        for color, channels in ((0, 1), (2, 3), (4, 2), (6, 4)):
            data = zlib.compress(b''.join(bytes([f]) + bytes(3 * channels) for f in range(5)))
            image = (header(3, 5, color) + chunk(b'sBIT', bytes([8]) * channels)
                     + chunk(b'sRGB', b'\x00') + chunk(b'pHYs', struct.pack('>IIB', 1, 1, 1))
                     + chunk(b'IDAT', data[:3]) + chunk(b'IDAT', data[3:]) + chunk(b'IEND'))
            self.assertTrue(valid_screenshot(image), color)

    def test_invalid_structure_crc_pixels_or_trailing_bytes(self):
        data = zlib.compress(bytes(5))
        body = chunk(b'IDAT', data) + chunk(b'IEND')
        broken = [PNG[:8] + b'IEND', header() + chunk(b'IEND'), header(0) + body,
                  header(8193) + body, header(8192, 8192) + body, header() + body + b'x',
                  header() + body[:-1], header() + body[:-1] + bytes([body[-1] ^ 1]),
                  header() + chunk(b'IHDR', bytes(13)) + body,
                  header() + chunk(b'IDAT') + chunk(b'sRGB', b'\x00') + body,
                  header() + chunk(b'acTL', bytes(8)) + body]
        for invalid in (data[:-1], data + data, data + b'x', b'not zlib', zlib.compress(bytes(4)),
                        zlib.compress(b'\x05' + bytes(4)), zlib.compress(bytes(100000))):
            broken.append(header() + chunk(b'IDAT', invalid) + chunk(b'IEND'))
        for index, image in enumerate(broken):
            with self.subTest(index=index):
                self.assertFalse(valid_screenshot(image))
        with patch('workbench.blind.device.MAX_PNG_BYTES', len(PNG) - 1):
            self.assertFalse(valid_screenshot(PNG))


class CaptureDrift(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.calls = []
        self.run_data = blank()
        self.foreign_after_shot = False
        self.launch_timeout = False
        self.timeout_after_source = None
        self.first_png = DISCARDED_PNG
        self.idle = 10000
        self.settings = []
        self.phone = Phone(self.root, interpreter=navigation_view)
        self.phone.route = '/session/fake'
        self.phone.package = PKG
        self.phone.details = {'activity': PKG + '/.Main'}
        self.engine = Engine(self.root, self.run_data, self.phone, lambda: None)
        self.enterContext(patch('workbench.blind.device.time.sleep'))
        self.enterContext(patch('workbench.blind.device.rpc', side_effect=self.reply))

    def reply(self, method, path, body, timeout):
        suffix = path.removeprefix(self.phone.route)
        self.calls.append(suffix)
        if suffix == SETTINGS:
            if method == 'POST':
                self.idle = body['settings']['waitForIdleTimeout']
                self.assertEqual(body, {'settings': {'waitForIdleTimeout': self.idle}})
                self.settings.append(self.idle)
                return None
            self.assertEqual((method, body), ('GET', None))
            return {'waitForIdleTimeout': self.idle}
        if method == 'POST':
            self.assertEqual((suffix, body['script']), ('/execute/sync', 'mobile: startActivity'))
            if self.launch_timeout:
                raise TimeoutError()
            return None
        self.assertEqual(method, 'GET')
        if suffix == FRONT:
            if (self.timeout_after_source and self.calls[-2] == '/source'
                    and self.calls.count('/source') == self.timeout_after_source):
                raise TimeoutError()
            if self.foreign_after_shot and '/screenshot' in self.calls:
                return 'org.other'
            return PKG
        if suffix == '/source':
            xml = next(self.sources)
            if isinstance(xml, Exception):
                raise xml
            return xml
        self.assertEqual(suffix, '/screenshot')
        # Distinguish the discarded capture from the final one.
        return base64.b64encode(self.first_png if self.calls.count(suffix) == 1 else PNG).decode()

    def check_first_attempt(self):
        self.assertEqual(self.calls[:len(FIRST_ATTEMPT)], FIRST_ATTEMPT)
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.assertEqual([e['action'] for e in read(self.root/'actions.json')], ['launch'])
        self.assertEqual(self.run_data['actions'], 1)

    def check_no_discarded_data(self):
        for file in self.root.iterdir():
            data = file.read_bytes()
            self.assertNotIn(b'discard', data)
            self.assertNotIn('请先登录'.encode(), data)
            self.assertNotIn(self.first_png, data)

    def check_rejected(self):
        self.assertFalse(self.run_data['frames'])
        self.assertFalse(list(self.root.glob('*.xml')) + list(self.root.glob('*.png')))
        self.assertNotIn('partial', self.run_data)
        self.check_no_discarded_data()

    def test_t009_anonymous_counterexamples_at_the_actual_capture_boundary(self):
        # Every case goes through the real foreground, tree, policy and PNG checks.
        # Source and screenshot are synthetic and not extracted from a prior task.
        base = page('帮助')
        def changed(before, after):
            while True:
                yield after if '/screenshot' in self.calls else before

        for category, before, after, field in (
            ('button', base, base.replace('enabled="true"', 'enabled="false"'), 'control'),
            ('risk', page('确认支付'), base, 'policy'),
            ('ordinary time', page('取件时间 13:00'), page('取件时间 14:00'), 'text'),
            ('scroll', base, base.replace('class="Button"', 'class="Button" scrollable="true"'), 'shape'),
            ('accessibility', base, base.replace('class="Button"', 'class="Button" content-desc="支付"'), 'description'),
            ('clickable', base, base.replace('clickable="true"', 'clickable="false"'), 'shape'),
        ):
            with self.subTest(category=category):
                self.calls.clear()
                self.sources = changed(before, after)
                with self.assertRaises(OutsideTarget) as error:
                    self.phone.observe(launching=True)
                self.assertEqual(error.exception.code, 'drift')
                self.assertIn(field, error.exception.changes)
                self.assertEqual(self.calls.count('/screenshot'), 1)
                self.assertNotIn('/execute/sync', self.calls)
                self.check_rejected()

        # Different valid renderings do not prove a change in the UI tree.
        # Countdown normalization also remains narrower than arbitrary time values.
        for before, after in ((base, base), (page('剩余 8 秒'), page('剩余 7 秒'))):
            views = []
            for image in (PNG, DISCARDED_PNG):
                self.calls.clear()
                self.first_png = image
                self.sources = changed(before, after)
                observed, _, data, _ = self.phone.observe(launching=True)
                self.assertEqual(data, image)
                self.assertNotIn('/execute/sync', self.calls)
                views.append(observed.state)
            self.assertEqual(views[0], views[1])

    def test_each_scope_boundary_still_stops_on_foreground_loss(self):
        expected = [FRONT, '/source', FRONT] * 2 + ['/screenshot', FRONT, '/source', FRONT]
        original = self.phone.front
        for index, command in enumerate(expected):
            if command != FRONT:
                continue
            with self.subTest(boundary=index):
                self.calls.clear()
                self.sources = iter([STABLE] * 3)

                def front():
                    found = original()
                    return 'org.other' if len(self.calls) == index + 1 else found

                with patch.object(self.phone, 'front', front), self.assertRaises(OutsideTarget) as exc:
                    self.engine.capture()
                self.assertEqual(exc.exception.code, 'foreground')
                self.assertEqual(self.calls, expected[:index + 1])
                self.check_rejected()

    def test_sixth_probe_has_no_gap_before_screenshot(self):
        self.sources = iter(INITIAL + [INITIAL[-1]])
        sleeps = []
        with patch('workbench.blind.device.time.sleep', side_effect=lambda n: sleeps.append(len(self.calls))):
            self.phone.observe(launching=True)
        self.assertEqual(sleeps, [0, 3, 6, 9, 12, 15])
        self.assertEqual(self.calls, FIRST_ATTEMPT[1:])
        self.assertEqual(self.calls.count(FRONT), 14)

    def test_spare_reads_at_changed_cadence_and_requires_exact_adjacent_match(self):
        # Two changing captions on the same layout. The second persists over
        # the shot, then disappears before the old sixth read.
        self.sources = iter(INITIAL + [DRIFT, page('discard-7'), STABLE, STABLE] + INITIAL)
        self.engine.discover()
        self.check_first_attempt()
        self.assertEqual(self.settings, [RESAMPLE_IDLE_MS, 10000])
        self.assertEqual(self.calls[len(FIRST_ATTEMPT):],
                         [SETTINGS] * 3 + [FRONT, '/source', FRONT] * 2 +
                         ['/screenshot', FRONT, '/source', FRONT] + [SETTINGS] * 2)
        self.assertEqual((self.root/'frame-0001.xml').read_text(), STABLE)
        self.check_no_discarded_data()

    def test_different_control_or_shape_is_not_an_early_window(self):
        for changed in [STABLE.replace('true', 'false'),
                        STABLE.replace('</hierarchy>', '<node/></hierarchy>').replace(
                            '<node/>', f'<node package="{PKG}"/>')]:
            with self.subTest(changed=changed):
                self.calls.clear()
                self.sources = iter([changed, STABLE, STABLE, STABLE])
                self.phone.observe(after_drift=True)
                self.assertEqual(self.calls.count('/source'), 4)

    def test_already_short_timeout_never_increased(self):
        self.idle = 90
        self.sources = iter(INITIAL + [DRIFT, STABLE, STABLE, STABLE])
        self.engine.discover()
        self.assertEqual(self.settings, [])
        self.assertEqual(self.calls.count(SETTINGS), 1)

    def test_stop_after_adjustment_sends_no_further_rpc(self):
        def guard():
            if self.settings:
                raise Stopped()
        self.phone.guard = guard
        with self.assertRaises(Stopped):
            self.phone.observe(after_drift=True)
        self.assertEqual(self.calls, [SETTINGS, SETTINGS])
        self.check_rejected()

    def test_known_barrier_survives_restore_timeout(self):
        self.sources = iter([BARRIER])
        original = self.phone.cmd
        def restore(method, suffix, body=None):
            if suffix == SETTINGS and method == 'POST' and self.settings:
                raise TimeoutError()
            return original(method, suffix, body)
        with patch.object(self.phone, 'cmd', side_effect=restore), self.assertRaises(OutsideTarget) as exc:
            self.phone.observe(after_drift=True)
        self.assertEqual(exc.exception.code, 'barrier')
        self.assertNotIn('/screenshot', self.calls)
        self.check_rejected()

    def test_unconfirmed_setting_or_restore_cannot_yield_a_frame(self):
        original = self.phone.cmd
        for fail_on in (1, 2, 3):
            with self.subTest(read=fail_on):
                self.idle = 10000
                self.calls.clear()
                self.settings.clear()
                self.sources = iter([STABLE] * 3)
                def wrong(method, suffix, body=None):
                    result = original(method, suffix, body)
                    if method == 'GET' and suffix == SETTINGS and len(self.settings) == fail_on - 1:
                        return {'waitForIdleTimeout': True if fail_on == 1 else 999}
                    return result
                with patch.object(self.phone, 'cmd', side_effect=wrong), self.assertRaises(RuntimeError):
                    self.phone.observe(after_drift=True)
                self.assertEqual(self.calls.count('/screenshot'), int(fail_on == 3))
                self.assertEqual(self.idle, 10000)
                self.check_rejected()

    def test_barrier_after_lookup_prevents_tap_and_capture_even_if_front_times_out(self):
        current = navigation_view(page('帮助'), PKG, PKG)
        self.engine.current, self.engine.frame = current, 'frame-0001'
        self.sources = iter([BARRIER])
        self.timeout_after_source = 1
        original = self.phone.cmd
        def locate(method, suffix, body=None):
            if suffix == '/elements':
                return [{W3C: 'fixture'}]
            return original(method, suffix, body)
        with patch.object(self.phone, 'cmd', side_effect=locate), self.assertRaises(OutsideTarget) as exc:
            self.engine.move(current.choices[0], '探索')
        self.assertEqual(exc.exception.code, 'barrier')
        self.assertEqual(self.calls, [FRONT, FRONT, '/source', FRONT])
        self.assertFalse((self.root/'actions.json').exists())
        self.check_rejected()

    def test_same_layout_does_not_excuse_changed_labels_and_policy(self):
        def label(text, description):
            return page(text).replace('class="Button"', f'class="Button" content-desc="{description}"')
        before = label('帮助', '更多')
        after = label('设置', '关于')
        danger = label('确定支付', '立即购买')
        self.sources = iter([before, before, after, after, after, danger])
        with self.assertRaises(OutsideTarget) as exc:
            self.engine.discover()
        self.assertEqual(exc.exception.code, 'drift')
        event, = self.run_data['events']
        self.assertEqual(event['drift_checks'], [['text', 'description', 'policy']] * 2)
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.assertEqual(self.calls.count('/screenshot'), 2)
        self.assertEqual(self.run_data['actions'], 1)
        self.check_rejected()
        for path in self.root.iterdir():
            for value in ('帮助', '更多', '设置', '关于', '确定支付', '立即购买'):
                self.assertNotIn(value.encode(), path.read_bytes())

    def test_unusable_live_element_stops_tap_and_scroll_without_capture(self):
        for xml in (page('帮助'), page('').replace('clickable', 'scrollable').replace('Button', 'ListView')):
            current = navigation_view(xml, PKG, PKG)
            self.engine.current, self.engine.frame = current, 'frame-0001'
            for value in (None, '', False, 17, '.', '..', 'x/y', 'x\n', ' a', '%2f', 'x' * 257):
                self.calls.clear()
                with self.subTest(value=value, kind=current.choices[0]['kind']), \
                     patch.object(self.phone, 'front', return_value=PKG), \
                     patch.object(self.phone, 'cmd', return_value=[{W3C: value}]) as cmd, \
                     self.assertRaises(OutsideTarget) as exc:
                    self.engine.move(current.choices[0], '探索')
                self.assertEqual(exc.exception.code, 'pre_action')
                self.assertEqual(cmd.call_count, 1)
                self.assertFalse((self.root/'actions.json').exists())
                self.check_rejected()

    def test_stale_selector_or_risk_stops_before_tap_and_post_action_capture(self):
        current = navigation_view(page('帮助'), PKG, PKG)
        self.engine.current, self.engine.frame = current, 'frame-0001'
        original = self.phone.cmd
        for changed in (page('确认支付'), page('帮助').replace('enabled="true"', 'enabled="false"'), None):
            with self.subTest(changed=changed):
                self.sources = iter([changed])
                def locate(method, suffix, body=None):
                    if suffix == '/elements':
                        return [{W3C: 'fixture'}] if changed else []
                    return original(method, suffix, body)
                with patch.object(self.phone, 'cmd', side_effect=locate), self.assertRaises(OutsideTarget) as exc:
                    self.engine.move(current.choices[0], '探索')
                self.assertEqual(exc.exception.code, 'pre_action')
                self.assertNotIn('/screenshot', self.calls)
                self.assertFalse((self.root/'actions.json').exists())
                self.check_rejected()

    def test_accessibility_only_change_cannot_authorize_an_action(self):
        before = page('帮助').replace('class="Button"', 'class="Button" content-desc="更多"')
        after = before.replace('更多', '确认支付')
        self.sources = iter([before, before, after])
        with self.assertRaises(OutsideTarget) as exc:
            self.engine.capture()
        self.assertEqual(exc.exception.changes, ('description', 'policy'))
        self.assertFalse(navigation_view(before, PKG, PKG).choices[0]['reason'])
        self.assertTrue(navigation_view(after, PKG, PKG).choices[0]['reason'])
        self.assertNotIn('/execute/sync', self.calls)
        self.check_rejected()

    def test_drift_recaptures_only_the_pair_and_never_relaunches(self):
        self.sources = iter(INITIAL + [DRIFT] + [STABLE] * 3)
        self.engine.discover()
        self.check_first_attempt()
        self.assertEqual(self.calls.count('/screenshot'), 2)
        self.assertEqual(self.calls.count('/source'), 10)
        event, = self.run_data['events']
        self.assertIs(event['resampled'], True)
        self.assertIn('text', event['drift_checks'][0])
        self.assertEqual(len(event['drift_checks']), 1)
        self.assertIs(read(self.root/'run.json')['events'][0]['resampled'], True)
        frame, = self.run_data['frames']
        self.assertEqual(frame['name'], event['after'])
        self.assertEqual((self.root/(frame['name']+'.png')).read_bytes(), PNG)
        self.assertEqual((self.root/(frame['name']+'.xml')).read_text(), STABLE)
        self.check_no_discarded_data()

    def test_identical_request_prefix_but_new_barrier_stops_immediately(self):
        self.sources = iter(INITIAL + [BARRIER])
        with self.assertRaises(OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, 'post_barrier')
        self.check_first_attempt()
        self.assertEqual(self.calls, FIRST_ATTEMPT)
        self.check_rejected()

    def check_second_rejected(self, last, code):
        self.sources = iter(INITIAL + [DRIFT, STABLE, STABLE, last])
        with self.assertRaises(OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, code)
        self.check_first_attempt()
        self.assertEqual(self.calls.count('/screenshot'), 2)
        self.check_rejected()

    def test_second_drift_drops_both_pairs(self):
        self.check_second_rejected(DRIFT, 'drift')
        checks = self.run_data['events'][0]['drift_checks']
        self.assertEqual(len(checks), 2)
        self.assertTrue(all('text' in row for row in checks))

    def test_barrier_on_second_attempt_drops_both_pairs(self):
        self.check_second_rejected(BARRIER, 'post_barrier')

    def test_bad_screenshot_cannot_masquerade_as_drift(self):
        self.first_png = b'no-image'
        self.sources = iter(INITIAL + [DRIFT])
        with self.assertRaises(OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, 'invalid')
        self.check_first_attempt()
        self.assertEqual(self.calls, FIRST_ATTEMPT)
        self.check_rejected()

    def test_signature_and_end_marker_alone_never_become_evidence(self):
        self.first_png = PNG[:8] + b'IEND'
        self.sources = iter([STABLE] * 3)
        with self.assertRaises(OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, 'invalid')
        self.assertEqual(self.calls.count('/screenshot'), 1)
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.check_rejected()

    def test_malformed_base64_is_invalid_not_a_retry(self):
        original = self.phone.cmd
        def corrupt(method, suffix, body=None):
            value = original(method, suffix, body)
            return 'not-base64' if suffix == '/screenshot' else value
        self.sources = iter([STABLE] * 3)
        with patch.object(self.phone, 'cmd', side_effect=corrupt), self.assertRaises(OutsideTarget) as e:
            self.engine.discover()
        self.assertEqual(e.exception.code, 'invalid')
        self.assertEqual(self.calls.count('/screenshot'), 1)
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.check_rejected()

    def test_unconfirmed_launch_never_earns_resampling(self):
        self.launch_timeout = True
        self.sources = iter(INITIAL + [DRIFT])
        with self.assertRaises(OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, 'drift')
        self.check_first_attempt()
        self.assertEqual(self.calls, FIRST_ATTEMPT)
        self.assertNotIn('acknowledged', read(self.root/'actions.json')[0])
        self.assertIn('error', self.run_data['events'][0])
        self.assertNotIn('resampled', self.run_data['events'][0])
        self.check_rejected()

    def test_mixed_tree_after_screenshot_does_not_resample(self):
        mixed = STABLE.replace('</hierarchy>', '<node package="org.other"/></hierarchy>')
        self.sources = iter(INITIAL + [mixed])
        with self.assertRaises(OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, 'tree')
        self.assertEqual(self.calls[-1], '/source')
        self.assertEqual(self.calls.count('/source'), 7)
        self.check_rejected()

    def test_foreground_lost_after_screenshot_stops_before_next_source(self):
        self.foreign_after_shot = True
        self.sources = iter(INITIAL)
        with self.assertRaises(OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, 'foreground')
        self.assertEqual(self.calls[-2:], ['/screenshot', FRONT])
        self.check_rejected()

    def test_stop_after_drift_allows_no_further_requests(self):
        def guard():
            if len(self.calls) >= len(FIRST_ATTEMPT):
                raise Stopped()
        self.engine.guard = self.phone.guard = guard
        self.sources = iter(INITIAL + [DRIFT])
        with self.assertRaises(Stopped):
            self.engine.discover()
        self.assertEqual(self.calls, FIRST_ATTEMPT)
        self.check_rejected()

    def test_expired_budget_allows_no_resampling(self):
        self.sources = iter(INITIAL + [DRIFT])
        with patch('workbench.blind.engine.time.monotonic',
                   side_effect=lambda: 2000 if len(self.calls) >= len(FIRST_ATTEMPT) else 0):
            with self.assertRaises(OutsideTarget) as error:
                self.engine.discover()
        self.assertEqual(error.exception.code, 'drift')
        self.assertEqual(self.calls, FIRST_ATTEMPT)
        self.check_rejected()

    def check_barrier_before_timeout(self, prefix, code):
        self.sources = iter(prefix + [BARRIER] + [STABLE] * 3)
        self.timeout_after_source = len(prefix) + 1
        with self.assertRaises(OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, code)
        self.assertEqual(self.calls[-2:], ['/source', FRONT])
        self.assertEqual(self.calls.count('/source'), self.timeout_after_source)
        self.assertEqual(self.calls.count('/screenshot'), int(bool(prefix)))
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.assertFalse((self.root/'observation-retries.json').exists())
        self.check_rejected()

    def test_pre_barrier_survives_foreground_timeout(self):
        self.check_barrier_before_timeout([], 'barrier')

    def test_post_barrier_survives_foreground_timeout(self):
        self.check_barrier_before_timeout([STABLE, STABLE], 'post_barrier')

    def test_expired_budget_allows_no_transport_retry(self):
        self.sources = iter([TimeoutError()] + [STABLE] * 3)
        with patch('workbench.blind.engine.time.monotonic',
                   side_effect=lambda: 2000 if '/source' in self.calls else 0):
            self.engine.discover()
        self.assertEqual(self.run_data['end'], '探索时间达到上限')
        self.assertEqual(self.calls, ['/execute/sync', FRONT, '/source'])
        self.assertFalse((self.root/'observation-retries.json').exists())
        self.check_rejected()

    def check_expiry_during_retry_wait(self, drift):
        self.sources = iter((INITIAL + [DRIFT] if drift else [TimeoutError()]) + [STABLE] * 3)
        expected = FIRST_ATTEMPT if drift else ['/execute/sync', FRONT, '/source']
        clock = [0.0]

        def sleep(seconds):
            if seconds == .24:
                clock[0] = 1200.15

        def monotonic():
            if self.calls == expected and not clock[0]:
                clock[0] = 1199.91
            return clock[0]

        with patch('workbench.blind.engine.time.monotonic', side_effect=monotonic), \
             patch('workbench.blind.device.time.sleep', side_effect=sleep):
            self.engine.discover()
        self.assertEqual(self.run_data['end'], '探索时间达到上限')
        self.assertEqual(self.run_data['elapsed'], 1200.15)
        self.assertEqual(self.calls, expected)
        self.check_rejected()

    def test_drift_retry_expires_during_settling_wait(self):
        self.check_expiry_during_retry_wait(True)

    def test_transport_retry_expires_during_settling_wait(self):
        self.check_expiry_during_retry_wait(False)

    def test_transport_retry_and_resampling_share_one_spare_attempt(self):
        self.sources = iter([TimeoutError(), STABLE, STABLE, DRIFT])
        with self.assertRaises(OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, 'drift')
        self.assertEqual(self.calls.count('/source'), 4)
        self.assertEqual(self.calls.count('/screenshot'), 1)
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.check_rejected()

    def test_timeout_during_resampling_does_not_get_another_retry(self):
        self.sources = iter(INITIAL + [DRIFT, TimeoutError()])
        with self.assertRaises(TimeoutError):
            self.engine.discover()
        self.check_first_attempt()
        self.assertEqual(self.calls.count('/source'), 8)
        self.assertEqual(self.calls.count('/screenshot'), 1)
        self.check_rejected()

    def test_barrier_before_screenshot_stops_immediately(self):
        self.sources = iter([BARRIER])
        with self.assertRaises(OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, 'barrier')
        self.assertNotIn('/screenshot', self.calls)
        self.assertEqual(self.calls.count('/source'), 1)
        self.check_rejected()

    def test_malformed_xml_is_invalid_without_retry(self):
        self.sources = iter(['<hierarchy>'])
        with self.assertRaises(OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, 'invalid')
        self.assertEqual(self.calls, ['/execute/sync', FRONT, '/source'])
        self.check_rejected()

    def test_nonlaunch_drift_is_not_retried(self):
        self.sources = iter([STABLE, STABLE, DRIFT])
        with self.assertRaises(OutsideTarget) as error:
            self.engine.capture()
        self.assertEqual(error.exception.code, 'drift')
        self.assertEqual(self.calls.count('/screenshot'), 1)
        self.check_rejected()

    def test_legacy_capture_does_not_add_new_observations(self):
        self.sources = iter([STABLE, STABLE])
        self.engine.phone = Phone(self.root)
        self.engine.phone.package = PKG
        self.engine.phone.route = self.phone.route
        self.engine.capture(launching=True)
        self.assertEqual(self.calls, ['/source', FRONT, '/source', FRONT, '/screenshot'])
