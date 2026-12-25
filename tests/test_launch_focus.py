"""T036. No device, external files, live sessions or app-specific selectors."""
import os
import shutil
import subprocess
import unittest
from unittest.mock import patch

import test_ondevice as paired
from test_capture_drift import BARRIER, PKG, STABLE, page
from workbench.blind import device as d
from workbench.blind.common import read
from workbench.blind.engine import Stopped
from workbench.blind.report import foreground_diagnostic


WINDOW = '  Display: mDisplayId=0 init=100x100\n  mCurrentFocus=Window{abc u10 org.example.gallery/.Main}'
ACTIVITY = 'Display #0 (activities from top to bottom):\n    topResumedActivity=ActivityRecord{Abc12 u10 org.example.gallery/.Main t100}'


@unittest.skipUnless(shutil.which('bash') and shutil.which('sed') and os.name == 'posix', 'shell filter')
class Projection(unittest.TestCase):
    def project(self, window=WINDOW, activity=ACTIVITY, user='10', rc=0):
        # Run the actual filter with two in-memory services and controlled input.
        real = subprocess.run
        def simulate(args, **options):
            self.assertEqual(args[1:4], ['-s', 'fixture', 'shell'])
            prefix = '''am() { printf '%s\\n' "$CURRENT"; }
dumpsys() {
    if [ "$1 $2" = "window displays" ]; then
        printf '%s\\n' "$WINDOW"
    elif [ "$1 $2" = "activity activities" ]; then
        printf '%s\\n' "$ACTIVITY"
    else
        return 90
    fi
    return "$RC"
}
'''
            result = real(['bash', '-c', prefix + args[4]], env=dict(os.environ,
                WINDOW=window, ACTIVITY=activity, CURRENT=user, RC=str(rc)), **options)
            for line in result.stdout.splitlines():
                self.assertRegex(line, rb'^[WA][DTONX]$')
            return result
        with patch.object(d.subprocess, 'run', side_effect=simulate):
            return d.focus_snapshot('fixture', PKG, '10', 3)

    def test_window_and_activity_are_independent(self):
        self.assertEqual(self.project(), 'ready')
        other = WINDOW.replace(PKG, PKG + '.other')
        another = ACTIVITY.replace(PKG, 'orgXexampleXgallery')
        self.assertEqual(self.project(other), 'window')
        self.assertEqual(self.project(activity=another), 'activity')
        self.assertEqual(self.project(other, another), 'outside')
        self.assertEqual(self.project(WINDOW.split('Window{')[0]+'null'), 'pending')

    def test_malformed_multiple_cross_user_and_wrong_display_fail(self):
        for bad in ['', WINDOW+WINDOW, WINDOW+'\n'+WINDOW, WINDOW.replace('u10','u0'),
                    WINDOW.replace('Id=0', 'Id=1'), WINDOW.replace('Id=0','Id=00'),
                    WINDOW.replace('.Main}', '.Main} bad'), WINDOW+'\n  mCurrentFocus=null',
                    WINDOW.replace('Window{abc', 'Window{--')]:
            with self.subTest(bad=bad):
                self.assertEqual(self.project(bad), 'unknown')
        for bad in ['', ACTIVITY.replace('#0', '#1'), ACTIVITY+'\n'+ACTIVITY,
                    ACTIVITY.replace('.Main', '.Main!'), ACTIVITY.replace('u10', 'u1')]:
            self.assertEqual(self.project(activity=bad), 'unknown')
        self.assertEqual(self.project(user='0'), 'unknown')
        self.assertEqual(self.project(rc=1), 'unknown')

    def test_missing_resumed_is_pending_exiting_is_invalid(self):
        self.assertEqual(self.project(window=WINDOW.replace(PKG+'/.Main', 'Splash Screen '+PKG)), 'pending')
        self.assertEqual(self.project(activity=ACTIVITY.split('\n')[0]), 'pending')
        self.assertEqual(self.project(activity=ACTIVITY[:-1]+' f}}'), 'unknown')

    def test_command_and_response_boundaries(self):
        with patch.object(d.subprocess, 'run') as proc:
            for pkg,user in [('example;id.app','10'), (PKG,"1'"), (PKG,None), ('', '10')]:
                self.assertEqual(d.focus_snapshot('fixture', pkg, user, 3), 'unknown')
            proc.assert_not_called()
            proc.side_effect = subprocess.TimeoutExpired('private', 1)
            self.assertEqual(d.focus_snapshot('fixture', PKG, '10', 1), 'unknown')


class LaunchWindow(unittest.TestCase):
    setUp = paired.OnDevice.setUp
    reply = paired.OnDevice.reply

    def test_wait_before_reading_then_one_acknowledged_launch(self):
        seen = iter(['outside','pending','ready','ready'])
        def snapshot(*args):
            response = next(seen)
            if response != 'ready':
                self.assertNotIn('/source', self.calls)
                self.assertEqual(self.requests, [])
            return response
        self.focus.side_effect = snapshot
        self.engine.discover()
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.focus.call_count, 4)
        self.assertEqual(len(self.run_data['frames']), 1)

    def rejected(self, stage, index, cause):
        with self.assertRaises(d.OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, 'foreground')
        run = read(self.root/'run.json')
        check = dict(stage=stage, index=index, focus=cause)
        self.assertEqual(run['foreground_check'], check)
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.assertFalse(run['frames'])
        self.assertFalse(list(self.root.glob('*.png'))+list(self.root.glob('*.xml')))
        self.assertFalse(self.phone.device_pairs)
        self.assertTrue(d.valid_foreground_check(check))
        run['capture_code'] = 'foreground'
        task = dict(profile='explore', capture_mode='paired-v1', status='blocked')
        self.assertIn(d.FOCUS_LABELS[cause], foreground_diagnostic(task, run))
        for extra in [dict(focus='private'), dict(focus=True), dict(index=True),
                      dict(index=7), dict(stage='after_pair'), dict(app='private')]:
            self.assertFalse(d.valid_foreground_check(check | extra))

    def test_no_read_while_unconfirmed(self):
        self.focus.return_value = 'pending'
        self.rejected('handoff', 6, 'pending')
        self.assertNotIn('/source', self.calls)
        self.assertEqual(self.requests, [])

    def test_uncertain_or_divergent_focus_not_retried(self):
        self.focus.side_effect = ['window', 'ready']
        self.rejected('handoff', 1, 'window')
        self.assertEqual(self.focus.call_count, 1)
        self.assertNotIn('/source', self.calls)

    def test_lost_after_pair_never_saved_or_retried(self):
        self.focus.side_effect = ['ready', 'outside', 'ready']
        self.rejected('paired_return', 2, 'outside')
        self.assertEqual(self.focus.call_count, 2)
        self.assertEqual(len(self.requests), 1)

    def test_no_wait_on_later_navigation_or_resampling(self):
        self.engine.move('launch', '探索')
        self.focus.reset_mock()
        self.focus.side_effect = ['outside', 'ready']
        self.calls.clear()
        with self.assertRaises(d.OutsideTarget):
            self.engine.move('launch', '重访')
        self.assertEqual(self.focus.call_count, 1)
        self.assertNotIn('/source', self.calls)
        self.assertNotIn('pair', self.calls)

    def test_drop_before_spare_rejects_without_second_read(self):
        self.focus.side_effect = ['ready', 'ready', 'outside', 'ready']
        self.responses = [paired.pair(page('x'), page('y'))]
        with self.assertRaises(d.OutsideTarget) as exc:
            self.engine.discover()
        self.assertEqual(exc.exception.foreground_check,
                         dict(stage='precheck', index=1, focus='outside'))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.calls.count('/source'), 2)
        self.assertEqual(self.calls.count('/execute/sync'), 1)

    def test_late_success_is_not_authority(self):
        with patch.object(d.time, 'monotonic', side_effect=[1., 1.1, 1. + d.HANDOFF_SECONDS]):
            with self.assertRaises(d.OutsideTarget) as error:
                self.phone._check_window('handoff')
        self.assertEqual(error.exception.foreground_check['focus'], 'deadline')

    def test_stop_mid_handoff_never_reads(self):
        def stop(*args):
            self.phone.guard = lambda: (_ for _ in ()).throw(Stopped())
            self.engine.guard = self.phone.guard
            return 'ready'
        self.focus.side_effect = stop
        with self.assertRaises(Stopped):
            self.engine.discover()
        self.assertNotIn('/source', self.calls)
        self.assertEqual(self.requests, [])

    def test_safe_probe_is_not_permission_to_accept_risk_transition(self):
        self.sources = iter([page('帮助')])
        self.responses = [paired.pair(page('支付'), page('支付'))]
        with self.assertRaises(d.OutsideTarget):
            self.engine.discover()
        self.assertEqual(self.run_data['frames'], [])
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.calls.count('/execute/sync'), 1)

    def test_barrier_stops_before_pair(self):
        self.sources = iter([BARRIER, STABLE])
        with self.assertRaises(d.OutsideTarget) as error:
            self.engine.discover()
        self.assertEqual(error.exception.code, 'barrier')
        self.assertEqual(self.requests, [])


class HandOffTiming(unittest.TestCase):
    """Virtual time, simulated Android focus transition, no live device."""

    setUp = paired.OnDevice.setUp
    reply = paired.OnDevice.reply

    def clock(self, sequence, step=.125):
        self.seconds = 0
        self.polls = []
        def advance(seconds):
            self.seconds += seconds
        def project(*args):
            self.polls.append(self.seconds)
            advance(step)
            return sequence(self.seconds)
        self.focus.side_effect = project
        self.enterContext(patch.object(d.time, 'monotonic', side_effect=lambda: self.seconds))
        self.enterContext(patch.object(d.time, 'sleep', side_effect=advance))

    def test_five_second_transfer_without_additional_launch_or_reads(self):
        self.clock(lambda sec: 'outside' if sec < 5 else 'ready')
        self.engine.discover()
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.calls.count('/source'), 2)
        self.assertNotIn('handoff_trace', self.run_data)
        self.assertLessEqual(len(self.polls), 7)  # includes the paired return
        self.assertGreaterEqual(self.polls[-2], 5)

    def test_outside_preserves_every_result_and_no_other_app(self):
        status = iter(['pending'] + ['outside']*5)
        self.clock(lambda sec: next(status))
        with self.assertRaises(d.OutsideTarget):
            self.engine.discover()
        check = self.run_data['foreground_check']
        trace = self.run_data['handoff_trace']
        self.assertTrue(d.valid_handoff_trace(trace, check))
        self.assertEqual([r['focus'] for r in trace['samples']], ['pending'] + ['outside']*5)
        self.assertEqual(trace['samples'][-1]['ms'], 7500)
        self.assertEqual(self.calls.count('/execute/sync'), 1)
        self.assertNotIn('/source', self.calls)
        self.assertEqual(self.requests, [])
        self.assertEqual(len(self.polls), 6)

    def test_slow_snapshot_times_out_before_read(self):
        self.clock(lambda sec: 'ready' if sec > 13 else 'outside', step=5)
        with self.assertRaises(d.OutsideTarget):
            self.engine.discover()
        check = self.run_data['foreground_check']
        self.assertEqual(check['focus'], 'deadline')
        self.assertTrue(d.valid_handoff_trace(self.run_data['handoff_trace'], check))
        self.assertNotIn('/source', self.calls)
        self.assertFalse(self.requests)

    def test_reply_categories_and_no_private_output(self):
        for response, expected in [
                (None, 'empty'), ('Status: ok\nActivity: private', 'ok'),
                ('Status: ok\nStatus: error', 'other'), ({'status':'timeout'}, 'timeout'),
                ({'status':True}, 'other'), ('Status: private','other'), ('client error','other')]:
            self.assertEqual(d._launch_reply(response), expected)
        check = dict(stage='handoff', focus='window', index=2)
        for forged in [
            [{'ms':3, 'focus':'ready'}, {'ms':300, 'focus':'window'}],
            [{'ms':True, 'focus':'pending'}, {'ms':300, 'focus':'window'}],
            [{'ms':3, 'focus':'pending'}, {'ms':300, 'focus':'outside'}],
            [{'ms':3, 'focus':'pending'}, {'ms':300, 'focus':'window', 'text':'private'}]]:
            self.assertFalse(d.valid_handoff_trace(dict(samples=forged, reply='empty'), check))
