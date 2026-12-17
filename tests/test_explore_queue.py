"""Queue and release boundaries. No real ADB endpoint, device, model or external service."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

if os.name == 'nt':
    raise unittest.SkipTest('Requires the workbench POSIX lease')

from workbench.blind.common import put, read, sha
from workbench.blind.engine import blank
from workbench.clone import exploration, queue


KEY = 'ex-' + 'a' * 16
NEXT = 'ex-' + 'b' * 16
PKG = 'org.example.demo'
DEVICE = dict(model='synthetic', sdk='34')
TARGET = dict(**DEVICE, package=PKG, app_version='1', version_code='2', activity=PKG+'/.Start')


class ExploreQueueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.lock = self.root/'device.lock'
        self.lock.touch()
        self.folder = self.root/'clone-v1'/KEY
        self.identify = self.enterContext(patch.object(exploration, 'identify', return_value=('test', TARGET)))
        self.real_worker = exploration._run
        self.worker = self.enterContext(patch.object(exploration, '_run', return_value=1))

    def enroll(self):
        # The enrolled sample's package, version and workflow must not become prerequisites.
        folder = self.root/'exploration'/('f'*16)
        folder.mkdir(parents=True)
        put(folder/'run.json', {'states': {'old': 'ignored'}})
        base = queue.report.BASE
        self.enterContext(patch.dict(base['sha256'], {'run.json':sha((folder/'run.json').read_bytes())}))
        put(folder/'task.json', dict(status='completed', cleanup='confirmed', exit_code=0,
                                    commit=base['commit'], manifest=dict(build=base['build']),
                                    artifacts=base['sha256'], device_key=sha(b'test'),
                                    target=dict(**DEVICE, package='org.example.previous', app_version='7')))
        return folder

    def submit(self, key=KEY, package=PKG):
        return queue.enqueue(self.root, key, 'explore', origin='console', package=package)

    def work(self):
        return queue.work(self.root, only=KEY)

    def test_admission_rechecks_all_three_histories_under_queue_lock(self):
        self.submit()
        self.assertIsNone(queue.unresolved(self.root))
        initial = read(self.folder/'task.json')
        for parent in (self.root/'exploration', self.root, self.folder.parent):
            other = parent/'prior'
            other.mkdir(parents=True)
            for fields in (dict(status='running'), dict(status='starting'), dict(status='stopping'),
                           dict(status='blocked', checking=True), dict(status='failed', cleanup='unknown'),
                           dict(status='blocked', cleanup='confirmed', restored=False)):
                with self.subTest(parent=parent, fields=fields):
                    put(other/'task.json', fields)
                    self.assertEqual(queue.unresolved(self.root), other)
                    result = queue.enqueue(self.root, NEXT, 'explore', origin='console',
                                           package=PKG, require_idle=True)
                    self.assertIsNone(result)
                    self.assertFalse((self.folder.parent/NEXT).exists())
                    with self.assertRaisesRegex(RuntimeError, '清理未确认'):
                        self.work()
                    self.assertEqual(read(self.folder/'task.json'), initial)
            put(other/'task.json', dict(status='blocked', cleanup='confirmed', restored=True))
            self.assertIsNone(queue.unresolved(self.root))
        next_task = queue.enqueue(self.root, NEXT, 'explore', origin='console',
                                  package=PKG, require_idle=True)
        self.assertEqual(next_task['key'], NEXT)
        self.identify.assert_not_called()
        self.worker.assert_not_called()

    def test_incomplete_history_blocks_both_dispatch_and_admission(self):
        self.submit()
        prior = self.folder.parent/('ui-'+'1'*16)
        (prior/'first').mkdir(parents=True)
        put(prior/'first'/'session.private.json', dict(creating='fixture'))
        for record in (None, dict(status='blocked', cleanup='pending'),
                       dict(status='aborting'), dict(status='verified', active=True),
                       dict(status='verified', restored=True, cleanup='confirmed')):
            with self.subTest(record=record):
                if record:
                    put(prior/'task.json', record)
                self.assertEqual(queue.unresolved(self.root), prior)
                self.assertIsNone(queue.enqueue(self.root, NEXT, 'explore', origin='console',
                                                package=PKG, require_idle=True))
                with self.assertRaisesRegex(RuntimeError, '清理未确认'):
                    self.work()
                self.assertFalse((self.folder.parent/NEXT).exists())
        self.identify.assert_not_called()
        self.worker.assert_not_called()

    def test_stale_session_overrides_summary_in_both_modes_and_paired_cli(self):
        prior = self.folder.parent/('ui-'+'1'*16)
        for sub in ('', 'first', 'replay'):
            phase = prior/sub
            phase.mkdir(parents=True, exist_ok=True)
            put(prior/'task.json', dict(status='blocked', cleanup='confirmed', restored=True))
            marker = phase/'session.private.json'
            for bad in (dict(creating=1), dict(id='old'), dict(closed=True, id='old'), dict(closed=1)):
                put(marker, bad)
                self.assertEqual(queue.unresolved(self.root), prior)
            marker.write_text('{')
            self.assertEqual(queue.unresolved(self.root), prior)
            marker.unlink()
            marker.symlink_to(phase/'missing')
            self.assertEqual(queue.unresolved(self.root), prior)
            marker.unlink()
            put(marker, dict(closed=True, at=1))
            self.assertIsNone(queue.unresolved(self.root))
        put(marker, dict(creating=1))
        with patch('sys.stderr'), patch.object(queue.os, 'umask'):
            self.assertEqual(queue.main(['enqueue', '--profile', 'paired', '--key', 'later',
                                         '--root', str(self.root)]), 2)
        self.assertFalse((self.folder.parent/'later').exists())
        self.identify.assert_not_called()
        self.worker.assert_not_called()

    def test_broken_history_cannot_be_admitted_as_idle(self):
        self.submit()
        invalid = self.folder.parent/'bad'
        invalid.mkdir()
        path = invalid/'task.json'
        for value in (b'{', b'[]'):
            put(path, value)
            with self.assertRaises((ValueError, RuntimeError)):
                queue.enqueue(self.root, NEXT, 'explore', origin='console',
                              package=PKG, require_idle=True)
            self.assertFalse((self.folder.parent/NEXT).exists())
        path.unlink()
        path.symlink_to(self.folder/'task.json')
        with self.assertRaisesRegex(RuntimeError, '任务路径不符'):
            self.work()
        self.identify.assert_not_called()

    def test_explicit_target_and_console_only(self):
        for value in ('', 'invalid.', 'org.app foo', 'org.demo/Activity', '../org.app', ['org.app']):
            with self.subTest(package=value), self.assertRaises(RuntimeError):
                self.submit(package=value)
        with self.assertRaises(RuntimeError):
            self.submit('ui-' + 'a' * 16)
        with self.assertRaises(RuntimeError):
            queue.enqueue(self.root, KEY, 'explore', package=PKG)
        with self.assertRaises(RuntimeError):
            queue.enqueue(self.root, KEY, 'paired', origin='console', package=PKG)
        task = self.submit()
        self.assertEqual(self.submit(), task)
        with self.assertRaises(RuntimeError):
            self.submit(package='org.example.other')
        with self.assertRaises(RuntimeError):
            queue.work(self.root)
        self.assertEqual(read(self.folder/'task.json'), task)
        self.identify.assert_not_called()

    def test_stale_submission_never_identifies_or_overwrites_evidence(self):
        for key, delta in ((KEY, dict(package='org.example.other')), (NEXT, dict(revision='a'*40))):
            task = self.submit(key)
            path = self.folder.parent/key
            put(path/'task.json', {**task, **delta})
            result = queue.work(self.root, only=key)
            self.assertEqual((result['exit_code'], result['error']), (2, exploration.CHANGED))
        third = 'ex-'+'c'*16
        self.submit(third)
        prior = self.folder.parent/third/'report.html'
        prior.write_bytes(b'prior')
        result = queue.work(self.root, only=third)
        self.assertEqual(result['artifacts'], {})
        self.assertEqual(prior.read_bytes(), b'prior')
        self.identify.assert_not_called()
        self.worker.assert_not_called()

    def test_lease_fifo_unknown_previous_cleanup_and_missing_binding(self):
        self.submit()
        self.submit(NEXT)
        with queue.exclusive(self.lock), self.assertRaises(BlockingIOError):
            self.work()
        with self.assertRaises(RuntimeError):
            queue.work(self.root, only=NEXT)
        other = self.folder.parent/'ui-prior'
        other.mkdir()
        put(other/'task.json', dict(profile='paired', status='blocked', cleanup='unknown'))
        with self.assertRaises(RuntimeError):
            self.work()
        self.assertEqual(read(self.folder/'task.json')['status'], 'queued')
        put(other/'task.json', dict(profile='paired', status='blocked', cleanup='not_created'))
        result = self.work()
        self.assertEqual(result['error'], exploration.BINDING)
        self.assertEqual((result['status'], result['exit_code'], result['cleanup']),
                         ('blocked', 2, 'not_created'))
        self.assertFalse(result['summary']['minimum_met'])
        self.assertEqual(read(self.folder/'cases.json')['cases'], [])
        self.assertIn(exploration.BINDING, (self.folder/'report.html').read_text())
        self.assertTrue((self.folder/'features.xlsx').is_file())
        self.identify.assert_not_called()
        self.worker.assert_not_called()

    def test_changed_device_and_private_errors_never_dispatch(self):
        self.enroll()
        for serial, target, msg in [('other', TARGET, exploration.MISMATCH),
                                    ('test', dict(TARGET, sdk='35'), exploration.MISMATCH),
                                    ('test', dict(TARGET, package='org.other'), exploration.MISMATCH)]:
            self.identify.return_value = (serial, target)
            key = 'ex-%016x' % self.identify.call_count
            self.submit(key)
            self.assertEqual(queue.work(self.root, only=key)['error'], msg)
        self.identify.side_effect = RuntimeError('unknown private address')
        self.submit()
        task = self.work()
        self.assertEqual(task['status'], 'blocked')
        self.assertNotIn('private address', str(task))
        self.assertNotIn('private address', (self.folder/'report.html').read_text())
        self.worker.assert_not_called()

    def test_unknown_cleanup_cannot_be_upgraded_by_worker_exit_zero(self):
        self.enroll()
        self.submit()

        def run(folder, serial, lease):
            self.assertEqual(folder, self.folder)
            self.assertEqual(serial, 'test')
            self.assertFalse(lease.closed)
            with self.assertRaises(BlockingIOError):
                queue.exclusive(self.lock)
            task = read(folder/'task.json')
            self.assertEqual(task['target'], TARGET)
            self.assertNotIn('org.example.previous', str(task))
            self.assertEqual(task['cleanup'], 'unknown')
            put(folder/'session.private.json', dict(creating='now'))
            return 0

        self.worker.side_effect = run
        result = self.work()
        self.assertEqual((result['status'], result['cleanup'], result['exit_code']),
                         ('blocked', 'unknown', 2))
        self.submit(NEXT)
        with self.assertRaises(RuntimeError):
            queue.work(self.root, only=NEXT)
        self.worker.assert_called_once()

    def test_stop_before_session_and_during_worker(self):
        self.enroll()
        self.submit()
        (self.folder/'stop').touch()
        self.assertEqual(self.work()['status'], 'stopped')
        self.identify.assert_not_called()
        self.worker.assert_not_called()

        def run(folder, serial, lease):
            (folder/'stop').touch()
            put(folder/'session.private.json', dict(closed=True))
            return 2

        self.worker.side_effect = run
        self.submit(NEXT)
        result = queue.work(self.root, only=NEXT)
        self.assertEqual((result['status'], result['exit_code'], result['cleanup']),
                         ('stopped', 2, 'confirmed'))

    def test_empty_trace_never_counts_even_with_confirmed_cleanup(self):
        self.enroll()
        self.submit()
        def run(folder, serial, lease):
            data = blank()
            data['sessions'].append(dict(alias='one', cleanup='confirmed'))
            put(folder/'run.json', data)
            put(folder/'session.private.json', dict(closed=True))
            return 0
        self.worker.side_effect = run
        task = self.work()
        self.assertEqual((task['status'], task['exit_code']), ('blocked', 2))
        self.assertFalse(task['summary']['minimum_met'])
        self.assertFalse(task.get('checking'))

    def test_no_session_when_worker_cannot_start(self):
        self.enroll()
        self.submit()
        self.worker.side_effect = FileNotFoundError('private path')
        task = self.work()
        self.assertEqual((task['status'], task['cleanup']), ('blocked', 'not_created'))
        self.assertNotIn('private path', str(task))

    def test_missing_cleanup_proof_is_not_inferred_from_session_list(self):
        self.enroll()
        self.submit()

        def run(folder, serial, lease):
            data = blank()
            data['sessions'].append(dict(alias='one', cleanup='confirmed'))
            put(folder/'run.json', data)
            return 0

        self.worker.side_effect = run
        task = self.work()
        self.assertEqual((task['status'], task['cleanup']), ('blocked', 'unknown'))

    def test_invalid_worker_trace_is_preserved_and_blocks_following_tasks(self):
        self.enroll()
        self.submit()

        def run(folder, serial, lease):
            put(folder/'run.json', dict(phase='interrupted'))
            return 1

        self.worker.side_effect = run
        task = self.work()
        self.assertEqual(task['cleanup'], 'unknown')
        self.assertEqual(read(self.folder/'run.json'), dict(phase='interrupted'))
        self.submit(NEXT)
        with self.assertRaises(RuntimeError):
            queue.work(self.root, only=NEXT)

    def test_worker_inherits_device_lease_without_model_or_python_settings(self):
        self.submit()
        with queue.exclusive(self.lock) as lease, patch.dict(os.environ, {
                'PYTHONPATH':'do-not-load', 'ATW_DEEPSEEK':'1', 'ANDROID_SERIAL':'previous'}), \
                patch.object(exploration.subprocess, 'run') as invoke:
            invoke.return_value.returncode = 2
            self.assertEqual(self.real_worker(self.folder, 'current', lease), 2)
            command = invoke.call_args.args[0]
            options = invoke.call_args.kwargs
            self.assertIn('workbench.blind.worker', command)
            self.assertEqual(options['pass_fds'], (lease.fileno(),))
            self.assertEqual(options['cwd'], exploration.ROOT)
            self.assertEqual(options['env']['ANDROID_SERIAL'], 'current')
            self.assertNotIn('PYTHONPATH', options['env'])
            self.assertNotIn('ATW_DEEPSEEK', options['env'])
