"""T005: synthetic Appium responses, real scoped capture and evidence writes."""
import base64
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench.blind.common import read
from workbench.blind.device import OutsideTarget, Phone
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
FIRST_ATTEMPT = (['/execute/sync'] + [FRONT, '/source', FRONT, FRONT] * 6
                 + [FRONT, '/screenshot', FRONT, FRONT, '/source', FRONT])


class CaptureDrift(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.calls = []
        self.run_data = blank()
        self.foreign_after_shot = False
        self.launch_timeout = False
        self.first_png = DISCARDED_PNG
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
        if method == 'POST':
            self.assertEqual((suffix, body['script']), ('/execute/sync', 'mobile: startActivity'))
            if self.launch_timeout:
                raise TimeoutError()
            return None
        self.assertEqual(method, 'GET')
        if suffix == FRONT:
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

    def test_drift_recaptures_only_the_pair_and_never_relaunches(self):
        self.sources = iter(INITIAL + [DRIFT] + [STABLE] * 3)
        self.engine.discover()
        self.check_first_attempt()
        self.assertEqual(self.calls.count('/screenshot'), 2)
        self.assertEqual(self.calls.count('/source'), 10)
        event, = self.run_data['events']
        self.assertIs(event['resampled'], True)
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
