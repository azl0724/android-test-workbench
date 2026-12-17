"""Exercise the independent preview.3 evidence reader with synthetic data only."""
from contextlib import contextmanager
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

import test_operator_flow as flow
from workbench.blind import device
from workbench.blind.common import put, read, sha
from workbench.clone import deepseek, paired
from workbench.clone.port import HOST
from workbench.console import Console


REVIEW = Path(__file__).resolve().parents[1] / 'scripts/review_pair.py'
VERSION = '7c1e36ff6d025e397e2c1ff8ff64003d5d498f87'
OLD_PROBE = 'dev.workbench.fixture.cloneprobe'
OLD_LABEL = 'ATW Probe'


@contextmanager
def historical_operator():
    # These synthetic records exercise the immutable preview.3 readers. The
    # current operator is covered separately by test_operator_flow and the ZIP.
    from workbench.clone import controls, deputy, paired_port, pair_verify, picker_scan, port, queue
    prepare = paired.prepare
    def fixture():
        fields = prepare()
        fields['operator_sha256'] = 'c63beed8b82762b38c446c5a221455d3168fd6dc9241d122afba4bfe7eb5e876'
        return fields
    version = '0.2.0-preview.3'
    # Pin the producer as well as the historical UI. These modules import the
    # identity by value and two selectors bind the label at function definition.
    defaults = (OLD_LABEL, OLD_LABEL + '(1)')
    with (patch.multiple(paired, VERSION=version, prepare=fixture),
          patch.multiple(flow, PROBE=OLD_PROBE, LABEL=OLD_LABEL),
          patch.multiple(controls, PROBE=OLD_PROBE, FIXTURE=OLD_LABEL),
          patch.multiple(port, PROBE=OLD_PROBE, LABEL=OLD_LABEL),
          patch.object(queue, 'PROBE', OLD_PROBE),
          patch.multiple(paired_port, PROBE=OLD_PROBE, LABEL=OLD_LABEL,
                         P=OLD_PROBE + ':id/', DEFAULTS=defaults),
          patch.multiple(pair_verify, VERSION=version, PROBE=OLD_PROBE,
                         LABEL=OLD_LABEL, DEFAULTS=defaults),
          patch.object(picker_scan, 'LABEL', OLD_LABEL),
          patch.dict(picker_scan.choose.__kwdefaults__, target_name=OLD_LABEL),
          patch.dict(paired_port._options.__kwdefaults__, expected=OLD_LABEL),
          patch.object(deputy, 'VERSION', version)):
        yield


def screenshot(stage, frame):
    def chunk(tag, data):
        return (struct.pack('>I', len(data)) + tag + data +
                struct.pack('>I', zlib.crc32(tag + data)))

    rgb = struct.pack('>BH', stage, frame)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 240, 240, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress((b'\x00' + rgb * 240) * 240)) + chunk(b'IEND', b''))


class ReviewTest(unittest.TestCase):
    def audit(self, folder, gate):
        result = subprocess.run([sys.executable, '-I', '-B', '-S', str(REVIEW), str(folder)],
                                capture_output=True, timeout=20, check=False)
        self.assertEqual(result.returncode, 0 if gate == 'ok' else 2, result.stdout)
        self.assertEqual(result.stderr, b'')
        self.assertNotIn(folder.name.encode(), result.stdout)
        self.assertNotIn(b'ATW', result.stdout)
        summary = json.loads(result.stdout)
        self.assertEqual(summary['gate'], gate)
        return summary

    def test_isolated_reader_and_mismatched_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'device.lock').touch()
            apk = root/'clone-probe.apk'
            apk.write_bytes(b'synthetic')
            apk.with_suffix('.apk.sha256').write_text(sha(apk.read_bytes()), encoding='ascii')
            (root/'SOURCE_COMMIT').write_text(VERSION + '\n', encoding='ascii')
            (root/'workbench').mkdir()
            for name in ('console.py', 'console.html', '__main__.py'):
                (root/'workbench'/name).write_bytes((paired.ROOT/'workbench'/name).read_bytes())
            target = dict(package=HOST, app_version='4.1.0', version_code='763',
                          activity=HOST+'/.MainActivity', model='offline', sdk='33')

            def release(phase):
                put(phase/'session.private.json', dict(closed=True, at=device.now()))
                return 'confirmed'

            opinion = dict(focus='L10', diagnosis='需要复查重开前后的进程差异',
                           counterexample='如果进程没有变化，可能读到旧界面',
                           check='对照停止前、重开后的进程记录')
            response = dict(model=deepseek.MODEL, route=deepseek.CLIENT, http_status=None,
                            model_source='client_config', tool_calls=0, client_exit=0,
                            usage=dict(prompt_tokens=10, completion_tokens=5, total_tokens=20),
                            response_sha256='a'*64, content=json.dumps(opinion, ensure_ascii=False))
            with (historical_operator(),
                  patch.multiple(paired, ROOT=root, APK=apk, Phone=flow.SyntheticPhone,
                                 Fixture=flow.SyntheticFixture, release=release,
                                 identify=lambda p: ('synthetic', target),
                                 enrollment=lambda r: (sha(b'synthetic'), target)),
                  patch.object(flow, 'screenshot', screenshot),
                  patch.object(deepseek, 'call', return_value=response) as model,
                  Console(root, deepseek=True) as console):
                key = console.submit(None, consent=True)
                console.worker.join(timeout=30)
                self.assertFalse(console.worker.is_alive())
                model.assert_called_once()
            folder = root/'clone-v1'/key
            summary = self.audit(folder, 'ok')
            self.assertTrue(summary['independent'] and summary['business'] and summary['deputy'])
            self.assertEqual(summary['usage_check'], 'unreconciled')
            for phase in ('first', 'replay'):
                self.assertEqual(summary[phase]['passed'], 11)
            for name, gate in [('frame-00001.xml', 'frames'), ('frame-00002.png', 'frames'),
                               ('first/actions.json', 'artifacts'), ('deputy/request.txt', 'request'),
                               ('deputy/result.txt', 'answer'), ('deputy.json', 'request')]:
                with self.subTest(file=name):
                    path = folder/name
                    original = path.read_bytes()
                    path.write_bytes(b'{}')
                    self.audit(folder, gate)
                    path.write_bytes(original)
            self.assertEqual(read(folder/'task.json')['status'], 'verified')
            self.assertEqual(self.audit(folder, 'ok'), summary)


class LoadingPickerReviewTest(unittest.TestCase):
    def run_pair(self, fault=''):
        from test_picker_scan import baseline_picker
        from workbench.clone import queue

        class Phone(flow.SyntheticPhone):
            observations = 0
            moved = False

            def cmd(self, method, path, payload):
                if fault in ('scroll', 'moving'):
                    if path == '/actions':
                        assert self.screen == 'picker'
                        self.moved = True
                        return
                    if path == '/back':
                        self.moved = False
                    if path == '/back' and self.screen in ('tasks', 'menu'):
                        self.screen = 'menu' if self.screen == 'tasks' else 'home'
                        return
                return super().cmd(method, path, payload)

            def observe(self, launching=False):
                if self.screen == 'picker' and not self.installed:
                    self.observations += 1
                    if fault == 'timeout' and self.stage == 2 and self.observations == 2:
                        with patch.object(self, '_observe', side_effect=TimeoutError()):
                            return device.Phone.observe(self)
                return super().observe(launching)

            def source(self):
                if self.screen != 'picker':
                    return super().source()
                if fault == 'moving':
                    from test_picker_scan import page
                    if not self.moved:
                        return page('Alpha', 'Apple', scroll=True)
                    names = ('Apple', flow.LABEL, 'Beta') if self.installed else ('Apple', 'Beta')
                    return page(*names, section=None)
                if fault == 'scroll':
                    # Bottom-aligned, motionless drag followed by a read with no dispatch.
                    from test_picker_scan import page
                    names = ('Alpha', flow.LABEL, 'Beta') if self.installed else ('Alpha', 'Beta')
                    return page(*names, scroll=True, offset=420 - 100 * len(names))
                count = self.observations
                stage = 1 if fault == 'first' else 2
                loading = self.stage == stage and not self.installed and (
                    count == 1 or (fault == 'twice' and count == 2))
                raw = baseline_picker(self.stage, loading=loading, installed=self.installed)
                if loading and fault == 'reading':
                    return raw.replace('Synthetic', '正在扫描已安装的应用…').replace(
                        '[48,0][380,100]', '[48,0][280,100]')
                if loading and fault == 'unsafe':
                    return raw.replace('Synthetic', '账户')
                if self.stage == 2 and not self.installed:
                    if fault == 'changed' and count == 2:
                        return raw.replace('Other', 'Changed')
                    if fault == 'window' and count == 2:
                        return raw.replace('window-id="2"', 'window-id="3"')
                    if fault == 'drift' and count == 3:
                        return raw.replace('scrollable="false"', 'scrollable="true"')
                return raw

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        (root/'device.lock').touch()
        apk = root/'clone-probe.apk'
        apk.write_bytes(b'synthetic')
        apk.with_suffix('.apk.sha256').write_text(sha(apk.read_bytes()), encoding='ascii')
        target = dict(package=HOST, app_version='4.1.0', version_code='763',
                      activity=HOST+'/.MainActivity', model='offline', sdk='33')

        def release(phase):
            put(phase/'session.private.json', dict(closed=True, at=device.now()))
            return 'confirmed'

        with patch.multiple(paired, APK=apk, Phone=Phone, Fixture=flow.SyntheticFixture,
                            release=release, identify=lambda p: ('synthetic', target),
                            enrollment=lambda r: (sha(b'synthetic'), target)):
            queue.enqueue(root, 'demo', profile='paired')
            task = queue.work(root, only='demo')
        return root/'clone-v1'/'demo', task

    def test_one_read_same_actions_and_independent_verification(self):
        from workbench.clone import pair_verify
        folder, task = self.run_pair()
        self.assertEqual(task['status'], 'verified', task.get('error'))
        pair_verify.check(folder)
        first, replay = folder/'first', folder/'replay'
        self.assertNotIn('baseline_loading', read(first/'witnesses.json'))
        points = read(replay/'witnesses.json')
        scan = read(replay/'picker.json')[0]
        self.assertEqual(len(scan), 1)
        sequence = [points[k] for k in ('baseline_add', 'baseline_loading', 'baseline_picker')] + scan
        positions = [int(p['name'].split('-')[-1]) for p in sequence]
        self.assertEqual(positions, list(range(positions[0], positions[0]+4)))
        self.assertEqual([a['action'] for a in read(first/'actions.json')],
                         [a['action'] for a in read(replay/'actions.json')])
        self.assertEqual(read(folder/'progress.json')['counts'], dict(first=11, replay=11))

    def test_passive_loading_title_width_never_adds_a_dispatch(self):
        from workbench.clone import pair_verify
        folder, task = self.run_pair('reading')
        self.assertEqual(task['status'], 'verified', task.get('error'))
        pair_verify.check(folder)
        self.assertIn('baseline_loading', read(folder/'replay/witnesses.json'))
        self.assertEqual([a['action'] for a in read(folder/'first/actions.json')],
                         [a['action'] for a in read(folder/'replay/actions.json')])

    def test_absent_reference_risk_timeout_or_changed_list_never_passes(self):
        from workbench.clone import pair_verify
        for fault in ('first', 'unsafe', 'timeout', 'twice', 'changed', 'window', 'drift'):
            with self.subTest(fault=fault):
                folder, task = self.run_pair(fault)
                self.assertEqual(task['status'], 'blocked')
                self.assertEqual(pair_verify.verify(folder), 2)
                phase = folder / ('first' if fault == 'first' else 'replay')
                points = read(phase/'witnesses.json')
                self.assertEqual('baseline_loading' in points, fault not in ('first', 'unsafe'))
                self.assertNotIn('original', points)
                self.assertFalse((phase/'observation-retries.json').exists())
                actions = [a['action'] for a in read(phase/'actions.json')]
                # Only existing recovery may return home. It cannot complete L01.
                self.assertEqual(actions, ['activate', 'tap', 'tap', 'back', 'tap', 'back'])
                self.assertIn('abort_home', points)
                self.assertEqual(read(folder/'progress.json')['counts'][phase.name], 0)

    def test_scroll_confirmation_and_return_via_menu(self):
        from workbench.clone import pair_verify
        folder, task = self.run_pair('scroll')
        self.assertEqual(task['status'], 'verified', task.get('error'))
        pair_verify.check(folder)
        phase = folder/'first'
        scans = read(phase/'picker.json')
        self.assertEqual([len(scan) for scan in scans], [3, 3, 1])
        actions = read(phase/'actions.json')
        kinds = [a['action'] for a in actions]
        self.assertEqual(kinds.count('scroll'), 2)
        i = kinds.index('scroll')
        self.reject_actions(folder, phase, actions[:i] + actions[i+1:])
        stamp = actions[i]['ended_at']
        extra = dict(actions[i], requested_at=stamp, sent_at=stamp)
        self.reject_actions(folder, phase, actions[:i+1] + [extra] + actions[i+1:])

    def timed_pair(self, fault=""):
        from datetime import datetime, timedelta
        from itertools import count
        from workbench.clone import queue

        origin = datetime.fromisoformat(device.now())
        ticks = count()

        def clock():
            return (origin + timedelta(milliseconds=next(ticks))).isoformat(timespec='milliseconds')

        with patch.object(device, 'now', clock), patch.object(queue, 'now', clock):
            return self.run_pair(fault)

    def test_scroll_after_reopening_must_follow_the_first_scan_frame(self):
        from workbench.clone import pair_verify
        folder, task = self.timed_pair('moving')
        self.assertEqual(task['status'], 'verified', task.get('error'))
        pair_verify.check(folder)
        phase = folder/'replay'
        scans = read(phase/'picker.json')
        self.assertEqual([len(scan) for scan in scans], [2, 2, 2])
        actions = read(phase/'actions.json')
        kinds = [a['action'] for a in actions]
        i = kinds.index('select') - 1
        self.assertEqual(kinds[i-1:i+1], ['tap', 'scroll'])
        self.reject_actions(folder, phase, actions[:i] + actions[i+1:])
        # Counts, kinds and global time order remain intact.
        actions[i]['requested_at'] = actions[i-1]['ended_at']
        self.reject_actions(folder, phase, actions)

    def reject_actions(self, folder, phase, actions):
        from workbench.clone import pair_verify
        path = phase/'actions.json'
        saved = {p: p.read_bytes() for p in (path, folder/'evidence.json', folder/'task.json')}
        try:
            put(path, actions)
            index = read(folder/'evidence.json')
            index['files'][phase.name+'/actions.json'] = sha(path.read_bytes())
            put(folder/'evidence.json', index)
            task = read(folder/'task.json')
            task['artifacts']['evidence.json'] = sha((folder/'evidence.json').read_bytes())
            put(folder/'task.json', task)
            with self.assertRaisesRegex(RuntimeError, '动作次序'):
                pair_verify.check(folder)
        finally:
            for p, data in saved.items():
                p.write_bytes(data)

    def test_rehashed_full_dispatch_sequence_even_when_timestamps_tie(self):
        from workbench.clone import pair_verify, queue
        # The order must follow the actual capture slots even at millisecond resolution.
        stamp = device.now()
        with patch.object(device, 'now', return_value=stamp), patch.object(queue, 'now', return_value=stamp):
            folder, task = self.run_pair()
        self.assertEqual(task['status'], 'verified', task.get('error'))
        pair_verify.check(folder)
        for stage in ('first', 'replay'):
            phase = folder/stage
            actions = read(phase/'actions.json')
            kinds = [a['action'] for a in actions]
            select = kinds.index('select')
            self.assertEqual(kinds[select-2:select], ['back', 'tap'])
            for pos, extra in ((select-2, 'back'), (select-2, 'scroll'), (select-1, 'tap'),
                               (len(actions), 'tap')):
                with self.subTest(stage=stage, pos=pos, extra=extra):
                    self.reject_actions(folder, phase, actions[:pos] + [dict(actions[0], action=extra)] + actions[pos:])
            for bad in (actions[:select-1] + actions[select:], actions[:-2],
                        actions[:select-2] + actions[select-2:select][::-1] + actions[select:]):
                self.reject_actions(folder, phase, bad)

    @contextmanager
    def changed_intermediate(self, folder, following, edit):
        # These reads are between named witnesses. Only frames.json and its
        # enclosing indexes bind their XML, so update all three before review.
        frames = read(folder/'frames.json')
        i = next(i for i, frame in enumerate(frames) if frame['name'] == following['name'])
        frame = frames[i - 1]
        path = folder/(frame['name'] + '.xml')
        saved = {p: p.read_bytes() for p in (path, folder/'frames.json',
                                             folder/'evidence.json', folder/'task.json')}
        try:
            raw = edit(saved[path].decode()).encode()
            self.assertNotEqual(raw, saved[path])
            path.write_bytes(raw)
            frame['xml'] = sha(raw)
            put(folder/'frames.json', frames)
            index = read(folder/'evidence.json')
            index['frames'] = sha((folder/'frames.json').read_bytes())
            put(folder/'evidence.json', index)
            task = read(folder/'task.json')
            for filename in ('frames.json', 'evidence.json'):
                task['artifacts'][filename] = sha((folder/filename).read_bytes())
            put(folder/'task.json', task)
            yield
        finally:
            for p, data in saved.items():
                p.write_bytes(data)

    def test_rehashed_task_entry_and_raw_window(self):
        from workbench.clone import pair_verify
        folder, task = self.timed_pair()
        self.assertEqual(task['status'], 'verified')
        points = read(folder/'first'/'witnesses.json')

        def renamed(raw):
            return raw.replace('任务管理', '查看日志')

        def overlay(attributes):
            return lambda raw: raw.replace('</hierarchy>', f'<node {attributes}/></hierarchy>')

        for key in ('initial_tasks', 'running', 'final_tasks'):
            with self.subTest(key=key), self.changed_intermediate(folder, points[key], renamed):
                with self.assertRaisesRegex(RuntimeError, '任务管理入口'):
                    pair_verify.check(folder)
        for key in ('original', 'preselect', 'reopened', 'final_original'):
            for attrs in ('package="outside.app" displayed="true"', 'password="true"'):
                with self.subTest(key=key, attrs=attrs), self.changed_intermediate(folder, points[key], overlay(attrs)):
                    with self.assertRaisesRegex(paired.lifecycle.Blocked, '外部窗口或密码提示'):
                        pair_verify.check(folder)

        # Match the producer's content-description and visibility rules.
        def described(raw):
            return raw.replace('text="任务管理" content-desc=""', 'text="" content-desc="任务管理"')

        with self.changed_intermediate(folder, points['running'], described):
            pair_verify.check(folder)
        hidden = overlay('package="outside.app" password="true" displayed="false"')
        with self.changed_intermediate(folder, points['original'], hidden):
            pair_verify.check(folder)

    def test_rehashed_mismatched_picker_evidence_is_rejected(self):
        from workbench.clone import pair_verify
        folder, task = self.timed_pair()
        self.assertEqual(task['status'], 'verified')
        replay = folder/'replay'
        for fault in ('duplicate', 'back', 'scroll', 'early', 'missing', 'swapped', 'partial',
                      'recovery', 'unsafe', 'changed', 'unstable_first', 'extra_after_activate',
                      'pre_task', 'pre_replay', 'replay_before_start', 'closed_early'):
            with self.subTest(fault=fault):
                phase = folder/'first' if fault in ('unstable_first', 'pre_task') else replay
                points = read(phase/'witnesses.json')
                actions = read(phase/'actions.json')
                frames = read(folder/'frames.json')
                index = read(folder/'evidence.json')
                changed = {}

                def save(path, value):
                    changed[path] = path.read_bytes()
                    put(path, value)

                try:
                    if fault in ('duplicate', 'back', 'scroll'):
                        actions.insert(5, dict(actions[4], action='tap' if fault == 'duplicate' else fault))
                    elif fault == 'extra_after_activate':
                        stamp = actions[7]['ended_at']
                        actions.insert(8, dict(actions[8], requested_at=stamp, sent_at=stamp, ended_at=stamp))
                    elif fault in ('pre_task', 'pre_replay', 'replay_before_start'):
                        stamp = '2001-01-01T00:00:00.000+00:00'
                        if fault == 'pre_replay':
                            stamp = task['started']
                        if fault == 'replay_before_start':
                            for frame in frames:
                                if frame['session'] == frames[-1]['session']:
                                    frame['at'] = '2001' + frame['at'][4:]
                            for action in actions:
                                for key in ('requested_at', 'sent_at', 'ended_at'):
                                    action[key] = '2001' + action[key][4:]
                        else:
                            actions[0].update(requested_at=stamp, sent_at=stamp, ended_at=stamp)
                    elif fault == 'closed_early':
                        path = phase/'session.private.json'
                        save(path, dict(closed=True, at=task['started']))
                        index['files'][phase.name+'/'+path.name] = sha(path.read_bytes())
                    elif fault == 'early':
                        actions[5]['requested_at'] = actions[4]['ended_at']
                    elif fault == 'missing':
                        points.pop('baseline_loading')
                    elif fault == 'swapped':
                        points['baseline_picker'] = read(phase/'picker.json')[0][0]
                    elif fault == 'partial':
                        points['baseline_loading'].pop('png')
                    elif fault == 'recovery':
                        points['abort_home'] = points['baseline_add']
                    else:
                        proof = points['baseline_loading' if fault == 'unsafe' else 'baseline_picker']
                        path = folder/(proof['name'] + '.xml')
                        raw = path.read_bytes().replace(b'Synthetic', b'account').replace(b'Beta', b'Changed')
                        self.assertNotEqual(sha(raw), proof['xml'])
                        save(path, raw)
                        frame = next(f for f in frames if f['name'] == proof['name'])
                        frame['xml'] = proof['xml'] = sha(raw)
                    for name, data in (('actions.json', actions), ('witnesses.json', points)):
                        save(phase/name, data)
                        index['files'][phase.name+'/'+name] = sha((phase/name).read_bytes())
                    save(folder/'frames.json', frames)
                    index['frames'] = sha((folder/'frames.json').read_bytes())
                    save(folder/'evidence.json', index)
                    updated = read(folder/'task.json')
                    for name in ('frames.json', 'evidence.json'):
                        updated['artifacts'][name] = sha((folder/name).read_bytes())
                    save(folder/'task.json', updated)
                    with self.assertRaisesRegex((RuntimeError, paired.lifecycle.Blocked),
                                                '选择页|占位页|首轮对照|安装前后存在额外操作|动作次序|会话时间'):
                        pair_verify.check(folder)
                finally:
                    for path, original in changed.items():
                        path.write_bytes(original)
        pair_verify.check(folder)
