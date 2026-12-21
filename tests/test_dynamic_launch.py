"""T029. Real scoped phone and worker, synthetic XML and controlled RPC latency."""
import unittest
from unittest.mock import patch

import test_blocked_launch as blocked
import test_capture_drift as fixtures
import test_launch_metrics as metrics
from test_capture_drift import BARRIER, DRIFT, INITIAL, PNG, STABLE, page
from workbench.blind.common import read
from workbench.blind.device import OutsideTarget, valid_rolls
from workbench.blind.report import launch_metrics


class DynamicLaunch(unittest.TestCase):
    setUp = fixtures.CaptureDrift.setUp
    reply = fixtures.CaptureDrift.reply
    check_rejected = fixtures.CaptureDrift.check_rejected
    check_no_discarded_data = fixtures.CaptureDrift.check_no_discarded_data

    def slow(self, values, ms=6000):
        self.sources = iter(INITIAL + [DRIFT] + values)
        # Time advances on each simulated screenshot, never on the local clock.
        self.enterContext(patch('workbench.blind.device.time.monotonic_ns',
                                side_effect=lambda: self.calls.count('/screenshot') * ms * 1_000_000))

    def test_transient_all_risk_screen_gets_remaining_preflight_reads(self):
        self.sources = iter([page('支付')] * 3 + [page('帮助')] * 3)
        view, xml, _, _ = self.phone.observe(launching=True)
        self.assertEqual(xml, page('帮助').encode())
        self.assertFalse(view.choices[0]['reason'])
        self.assertEqual(self.calls.count('/screenshot'), 1)

    def test_preflight_does_not_lose_a_barrier(self):
        self.sources = iter([page('支付')] * 2 + [BARRIER])
        with self.assertRaises(OutsideTarget) as error:
            self.phone.observe(launching=True)
        self.assertEqual(error.exception.code, 'barrier')
        self.assertNotIn('/screenshot', self.calls)

    def test_slow_link_takes_first_pair_after_two_independent_probes(self):
        def dynamic(t):
            return page('帮助').replace('</hierarchy>', page(t).split('<hierarchy>')[1])
        self.sources = iter(map(dynamic, ['促销甲', '促销乙', '促销丙', '促销丙']))
        with patch('workbench.blind.device.time.monotonic_ns',
                   side_effect=lambda: self.calls.count('/source') * 2_000_000_000):
            _, xml, _, _ = self.phone.observe(launching=True)
        self.assertEqual(xml, dynamic('促销丙').encode())
        self.assertEqual(self.calls.count('/source'), 4)

    def test_new_screenshot_after_transition_never_relaunches(self):
        self.slow([page('促销甲'), page('促销乙'), STABLE, STABLE])
        self.engine.discover()
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.assertEqual(self.calls.count('/screenshot'), 3)
        self.assertEqual(self.calls.count('/source'), 11)
        self.assertEqual(self.settings, [150, 10000])
        event, = self.run_data['events']
        self.assertEqual(event['rolling_pairs'], [dict(ms=6000, changes=['text', 'policy'])])
        self.assertEqual((self.root/'frame-0001.xml').read_bytes(), STABLE.encode())
        self.assertEqual((self.root/'frame-0001.png').read_bytes(), PNG)
        self.check_no_discarded_data()

    def test_same_layout_does_not_roll_past_new_risk(self):
        self.slow([page('帮助'), page('帮助'), page('支付')])
        with self.assertRaises(OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, 'drift')
        self.assertNotIn('rolling_pairs', self.run_data['events'][0])
        self.assertEqual(self.calls.count('/screenshot'), 2)
        self.check_rejected()

    def test_roll_requires_fresh_foreground_after_decoding(self):
        self.slow([STABLE, STABLE, page('促销乙')])
        actual = self.phone.front
        def front():
            if self.phone.rolling_pairs:
                return 'foreign'
            return actual()
        with patch.object(self.phone, 'front', front), self.assertRaises(OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, 'foreground')
        self.assertEqual(self.calls.count('/screenshot'), 2)
        self.check_rejected()

    def test_barrier_after_roll_cannot_be_retried(self):
        self.slow([STABLE, STABLE, page('促销乙'), BARRIER])
        with self.assertRaises(OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, 'post_barrier')
        self.assertEqual(self.calls.count('/screenshot'), 3)
        self.check_rejected()

    def test_continuous_drift_is_bounded_and_never_contributes_evidence(self):
        self.slow(INITIAL)
        with self.assertRaises(OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, 'drift')
        self.assertEqual(self.calls.count('/screenshot'), 5)
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.assertEqual(len(self.run_data['events'][0]['rolling_pairs']), 3)
        self.assertFalse(self.run_data['entries'])
        self.check_rejected()

    def test_slow_foreground_probe_must_not_start_late_window(self):
        self.slow(INITIAL)
        actual = self.phone.front
        def front():
            if self.phone.rolling_pairs:
                from workbench.blind import device
                device.time.monotonic_ns.side_effect = lambda: 50_000_000_000
            return actual()
        with patch.object(self.phone, 'front', front), self.assertRaises(OutsideTarget):
            self.engine.discover()
        self.assertEqual(self.calls.count('/screenshot'), 2)
        self.assertNotIn('rolling_pairs', self.run_data['events'][0])
        self.check_rejected()

    def test_cumulative_time_bound_stops_before_the_count_limit(self):
        self.slow(INITIAL, ms=11479)
        with self.assertRaises(OutsideTarget):
            self.engine.discover()
        self.assertEqual(self.calls.count('/screenshot'), 4)
        self.assertEqual(len(self.run_data['events'][0]['rolling_pairs']), 2)
        self.check_rejected()


class DynamicEvidence(unittest.TestCase):
    build = blocked.BlockedLaunch.build
    cli = blocked.BlockedLaunch.cli
    reject = blocked.BlockedLaunch.reject
    reexport = blocked.BlockedLaunch.reexport

    def test_worker_export_checks_all_intermediate_windows(self):
        fake = metrics.DRIVER.replace("        return 'iVB", "        device.time.sleep(.70)\n        return 'iVB")
        with patch.object(blocked, 'FAKE', fake):
            self.build()
        run = read(self.folder/'run.json')
        event, = run['events']
        rows = event['rolling_pairs']
        self.assertEqual(len(rows), 3)
        self.assertTrue(valid_rolls(rows))
        self.assertEqual(launch_metrics(run)['补采窗口 2（毫秒）'], rows[1]['ms'])
        self.assertFalse(run['frames'] or run['entries'])
        self.assertNotIn(b'privatevalue', b''.join(self.original.values()))
        result = self.cli()
        self.assertEqual((result.returncode, result.stderr), (2, ''))
        for forged in ([], rows*2, [dict(rows[0], ms=True)], [dict(rows[0], changes=['shape'])],
                       [dict(rows[0], label='private')], [dict(rows[0], ms=29000)]):
            with self.subTest(forged=forged):
                event['rolling_pairs'] = forged
                self.reexport(run)
                self.reject()
