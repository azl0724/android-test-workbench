"""T027. Exercise the actual loopback server, FIFO and locks with no enrollment."""
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import call, patch

from workbench import console
from workbench.clone import queue


PAIR = 'ui-' + '1' * 16
EXPLORE = 'ex-' + '2' * 16
PACKAGE = 'org.example.demo'


class Page(HTMLParser):
    def __init__(self, raw):
        super().__init__()
        self.attrs = {}
        self.feed(raw.decode())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        self.attrs[attrs.get('id', tag)] = attrs


class ExploreOnlyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (self.root / 'device.lock').touch()
        for target in ('deputy.dispatch', 'deepseek.call', 'paired.execute_pair', 'exploration.identify'):
            mock = self.enterContext(patch('workbench.clone.' + target))
            self.addCleanup(mock.assert_not_called)
        self.start_server(only=True)

    def start_server(self, *, only):
        self.server = self.enterContext(console.Console(self.root, explore_only=only, deepseek=True))
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(self.server.shutdown)

    def request(self, path, expected=200, *, body=None, authorized=True, previous=None):
        client = HTTPConnection(self.server.host, timeout=3)
        method = 'GET' if path in ('/', '/api/tasks') or path.startswith('/files/') else 'POST'
        headers = {}
        if method == 'POST' and authorized:
            headers.update({'Origin': 'http://' + self.server.host, 'X-Console-Token': self.server.token})
        if previous is not None:
            headers['X-Explore-Previous'] = previous
        if body is not None:
            headers['Content-Type'] = 'application/json'
            body = json.dumps(body)
        try:
            client.request(method, path, body=body, headers=headers)
            response = client.getresponse()
            raw = response.read()
            self.assertIn(response.status, expected if isinstance(expected, tuple) else (expected,), (path, raw))
            return json.loads(raw) if path.startswith('/api/') else raw
        finally:
            client.close()

    def wait(self):
        self.server.worker.join(3)
        self.assertFalse(self.server.worker.is_alive())

    def pair(self, key=PAIR, **changes):
        folder = self.server.folder / key
        folder.mkdir(parents=True)
        task = dict(key=key, profile='paired', status='queued', origin='console',
                    queued=1, submission_sha256='a' * 64)
        task.update(changes)
        queue.put(folder / 'task.json', task)
        queue.frozen(folder / console.CONSENT, queue.review_record(task, automatic=False))
        return folder

    def files(self):
        return {p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def test_cli_mode_and_ordinary_defaults(self):
        for options, only, review in (([], False, True), (['--no-deepseek'], False, False),
                (['--explore-only'], True, False), (['--explore-only', '--deepseek'], True, False),
                (['--no-deepseek', '--explore-only'], True, False)):
            with self.subTest(options=options), patch.dict(console.os.environ, ATW_DEEPSEEK='1'), \
                    patch.object(console.os, 'umask'), patch('builtins.print'), \
                    patch.object(console.Console, 'serve_forever', autospec=True) as serve:
                self.assertEqual(console.main(['--root', str(self.root), '--no-open', *options]), 0)
                state = serve.call_args.args[0].tasks()
                expected = dict(tasks=[], blocker=None, active=None, deepseek=review)
                if only:
                    expected['explore_only'] = True
                self.assertEqual(state, expected)

    def test_initial_page_before_javascript_and_no_automatic_submission(self):
        for _ in range(2):
            raw = self.request('/')
            page = Page(raw).attrs
            self.assertEqual(page['html']['data-explore-only'], 'true')
            self.assertEqual(page['exploreMode']['aria-pressed'], 'true')
            self.assertEqual(page['pairedMode']['aria-pressed'], 'false')
            self.assertIn('配对记录（只读）', raw.decode())
            self.assertIn('hidden', page['pairedForm'])
            self.assertIn('hidden', page['pairedProgress'])
            self.assertIn('disabled', page['start'])
            self.assertNotIn('hidden', page['exploreForm'])
            self.assertNotIn('hidden', page['exploreProgress'])
            self.assertIn('disabled', page['exploreStart'])
            self.assertNotIn(b'checkbox', raw)
            self.assertEqual(self.request('/api/tasks'), dict(tasks=[], active=None, blocker=None,
                                                            explore_only=True, deepseek=False))
        self.assertFalse(self.server.folder.exists())

    def test_pair_denied_even_with_explicit_review_or_legacy_opt_out(self):
        with patch.object(queue, 'enqueue') as enqueue, patch.object(queue, 'work') as work:
            for consent in (None, False, True):
                body = None if consent is None else dict(deputyConsent=consent)
                self.assertIn('通用探索', self.request('/api/start', 403, body=body)['error'])
                self.assertIsNone(self.server.submit(None, consent))
            self.assertFalse(self.server.folder.exists())
            self.pair()
            before = self.files()
            self.request('/api/retry/' + PAIR, 403)
            self.assertIsNone(self.server.submit(PAIR))
            self.assertIsNone(self.server.submit(PAIR, package=PACKAGE))
            self.assertEqual(self.files(), before)
            enqueue.assert_not_called()
            work.assert_not_called()
            self.assertIsNone(self.server.worker)

    def test_paired_head_blocks_new_exploration_and_later_retry_without_writes(self):
        self.pair()
        queue.enqueue(self.root, EXPLORE, 'explore', origin='console', package=PACKAGE)
        before = self.files()
        data = self.request('/api/tasks')
        self.assertEqual(data['blocker'], dict(reason='queued', profile='paired', key=PAIR))
        self.assertEqual([row['key'] for row in data['tasks']], [EXPLORE, PAIR])
        self.assertTrue(data['tasks'][1]['review_consent'])
        self.assertFalse(any(row['retryable'] for row in data['tasks']))
        self.request('/api/explore', 409, body=dict(package=PACKAGE))
        self.request('/api/retry/' + EXPLORE, 409)
        self.assertIsNone(self.server.submit(None, package=PACKAGE))
        self.assertIsNone(self.server.submit(EXPLORE))
        self.assertEqual(self.files(), before)
        self.assertIsNone(self.server.worker)

    def test_profile_matters_even_with_an_exploration_key(self):
        self.pair(EXPLORE)
        before = self.files()
        row, = self.request('/api/tasks')['tasks']
        self.assertFalse(row['retryable'])
        self.request('/api/retry/' + EXPLORE, 409)
        self.assertIsNone(self.server.submit(EXPLORE))
        self.assertEqual(self.files(), before)
        self.assertIsNone(self.server.worker)

    def test_same_key_replaced_with_pair_before_worker_takes_lease(self):
        queue.enqueue(self.root, EXPLORE, 'explore', origin='console', package=PACKAGE)
        work = queue.work
        replaced = {}

        def replace_then_work(root, **options):
            path = self.server.folder / EXPLORE / 'task.json'
            queue.put(path, dict(queue.read(path), profile='paired'))
            replaced.update(self.files())
            return work(root, **options)

        with patch.object(queue, 'work', side_effect=replace_then_work) as worker:
            self.request('/api/retry/' + EXPLORE, 202)
            self.wait()
        worker.assert_called_once_with(self.root, only=EXPLORE, explore_only=True)
        self.assertEqual(self.files(), replaced)
        row, = self.request('/api/tasks')['tasks']
        self.assertEqual((row['profile'], row['status'], row['retryable']), ('paired', 'queued', False))

    def test_pair_arriving_before_enqueue_blocks_under_queue_lock(self):
        enqueue = queue.enqueue
        before = {}

        def pair_then_enqueue(*args, **options):
            self.server.folder.mkdir()
            with queue.exclusive(self.server.folder / 'queue.lock'):
                self.pair()
            before.update(self.files())
            return enqueue(*args, **options)

        with patch.object(queue, 'enqueue', side_effect=pair_then_enqueue) as submit:
            self.request('/api/explore', 409, body=dict(package=PACKAGE))
        self.assertTrue(submit.call_args.kwargs['explore_only'])
        self.assertEqual(self.files(), before)
        self.assertIsNone(self.server.worker)

    def test_locked_exploration_can_retry_only_itself_before_a_later_pair(self):
        with patch.object(queue, 'work', wraps=queue.work) as work:
            with queue.exclusive(self.root / 'device.lock'):
                key = self.request('/api/explore', 202, body=dict(package=PACKAGE))['key']
                self.wait()
            folder = self.pair(queued=10**20)
            saved = (folder / 'task.json').read_bytes()
            data = self.request('/api/tasks')
            self.assertIsNone(data['blocker'])
            self.assertEqual([row['key'] for row in data['tasks'] if row['retryable']], [key])
            self.request('/api/explore', 409, body=dict(package=PACKAGE))
            self.request('/api/retry/' + PAIR, 403)
            self.assertEqual(self.request('/api/retry/' + key, 202), dict(key=key))
            self.wait()
            self.assertEqual(work.call_args_list, [call(self.root, only=key, explore_only=True)] * 2)
        data = self.request('/api/tasks')
        self.assertEqual(data['blocker']['key'], PAIR)
        self.assertEqual(data['tasks'][1]['status'], 'blocked')  # No device enrollment.
        self.assertEqual((folder / 'task.json').read_bytes(), saved)
        self.assertFalse((self.server.folder / key / console.CONSENT).exists())

    def test_six_concurrent_posts_and_late_replays_have_one_receipt(self):
        barrier = threading.Barrier(6)

        def post(_):
            barrier.wait(3)
            return self.request('/api/explore', (202, 409), body=dict(package=PACKAGE))

        with patch.object(queue, 'work', wraps=queue.work) as work, \
                patch.object(queue, 'enqueue', wraps=queue.enqueue) as enqueue:
            with ThreadPoolExecutor(max_workers=6) as pool:
                replies = list(pool.map(post, range(6)))
            self.wait()
            key, = {r['key'] for r in replies}
            self.assertEqual(sum('error' not in r for r in replies), 1)
            before = self.files()
            for _ in range(5):
                self.request('/')
                data = self.request('/api/tasks')
                row, = data['tasks']
                self.assertEqual((row['key'], row['status'], row['this_handoff']), (key, 'blocked', True))
                self.assertIsNone(data['active'])
                self.assertIsNone(data['blocker'])
                self.assertEqual(self.request('/api/explore', 409, body=dict(package=PACKAGE))['key'], key)
            self.request('/api/explore', 409, body=dict(package=PACKAGE, consent=True))
            self.assertEqual(self.request('/api/explore', 409, body=dict(package=PACKAGE), previous=key)['key'], key)
            self.request('/api/retry/' + key, 409)
            self.assertIsNone(self.server.submit(None, package=PACKAGE))
            self.assertEqual(self.files(), before)
            enqueue.assert_called_once()
            work.assert_called_once_with(self.root, only=key, explore_only=True)
            saved = self.request('/api/export/' + key)
            self.assertTrue((self.root / saved['path']).is_file())
            self.assertEqual(self.request('/api/export/' + key), saved)
            self.assertEqual(len(self.request('/api/tasks')['tasks']), 1)

    def test_scope_is_per_package_and_per_handoff_not_permanent_history(self):
        first = self.request('/api/explore', 202, body=dict(package=PACKAGE))['key']
        self.wait()
        self.request('/api/explore', 202, body=dict(package='org.example.other'))
        self.wait()
        self.request('/api/explore', 409, body=dict(package=PACKAGE))
        for only in (True, False):
            with console.Console(self.root, explore_only=only, deepseek=False) as fresh:
                self.assertFalse(any(row.get('this_handoff') for row in fresh.tasks()['tasks']))
                key = fresh.submit(None, package=PACKAGE)
                self.assertIsNotNone(key)
                self.assertNotEqual(first, key)
                fresh.worker.join(3)
                self.assertFalse(fresh.worker.is_alive())
                self.assertIsNone(fresh.submit(None, package=PACKAGE))

    def test_normal_console_only_advances_once_per_explicit_terminal_key(self):
        self.start_server(only=False)
        body = dict(package=PACKAGE)
        self.request('/api/explore', 400, body=body, previous=PAIR)
        self.request('/api/explore', 409, body=body, previous=EXPLORE)
        first = self.request('/api/explore', 202, body=body)['key']
        self.wait()
        before = self.files()
        for _ in range(5):
            self.request('/')
            self.assertEqual(self.request('/api/explore', 409, body=body)['key'], first)
        self.request('/api/explore', 409, body=dict(package='org.example.other'), previous=first)
        self.assertEqual(self.files(), before)
        barrier = threading.Barrier(6)

        def advance(_):
            barrier.wait(3)
            return self.request('/api/explore', (202, 409), body=body, previous=first)

        with ThreadPoolExecutor(max_workers=6) as pool:
            replies = list(pool.map(advance, range(6)))
        self.wait()
        second, = {r['key'] for r in replies}
        self.assertNotEqual(first, second)
        self.assertEqual(sum('error' not in r for r in replies), 1)
        for prior in (None, first, EXPLORE):
            self.assertEqual(self.request('/api/explore', 409, body=body, previous=prior)['key'], second)
        latest, original = self.request('/api/tasks')['tasks']
        self.assertTrue(latest['this_handoff'])
        self.assertNotIn('this_handoff', original)
        self.assertEqual((latest['key'], original['key']), (second, first))
        third = self.request('/api/explore', 202, body=body, previous=second)['key']
        self.wait()
        for prior in (None, first, second):
            self.assertEqual(self.request('/api/explore', 409, body=body, previous=prior)['key'], third)
        self.assertEqual(len(self.request('/api/tasks')['tasks']), 3)

    def test_normal_console_no_new_round_while_original_is_queued(self):
        self.start_server(only=False)
        body = dict(package=PACKAGE)
        with queue.exclusive(self.root / 'device.lock'):
            key = self.request('/api/explore', 202, body=body)['key']
            self.wait()
        self.assertEqual(self.request('/api/explore', 409, body=body, previous=key)['key'], key)
        self.assertEqual(self.request('/api/retry/' + key, 202)['key'], key)
        self.wait()
        self.assertEqual(len(self.request('/api/tasks')['tasks']), 1)

    def test_lost_receipt_after_write_only_allows_original_queued_retry(self):
        enqueue = queue.enqueue

        def write_then_fail(*args, **options):
            enqueue(*args, **options)
            raise OSError

        with patch.object(queue, 'enqueue', side_effect=write_then_fail):
            self.request('/api/explore', 409, body=dict(package=PACKAGE))
        row, = self.request('/api/tasks')['tasks']
        self.assertTrue(row['this_handoff'] and row['retryable'])
        key = row['key']
        self.request('/api/explore', 409, body=dict(package=PACKAGE))
        self.request('/api/retry/' + key, 202)
        self.wait()
        self.assertEqual(self.request('/api/explore', 409, body=dict(package=PACKAGE))['key'], key)
        self.assertEqual(len(self.request('/api/tasks')['tasks']), 1)

    def test_existing_queued_retry_uses_handoff_and_cannot_run_second_key(self):
        for key in (EXPLORE, 'ex-' + '3' * 16):
            queue.enqueue(self.root, key, 'explore', origin='console', package=PACKAGE)
        self.request('/api/retry/' + EXPLORE, 202)
        self.wait()
        later, old = self.request('/api/tasks')['tasks']
        self.assertTrue(old['this_handoff'])
        self.assertFalse(later['retryable'])
        self.request('/api/retry/' + later['key'], 409)
        self.assertEqual(self.request('/api/explore', 409, body=dict(package=PACKAGE))['key'], EXPLORE)

    def test_history_readable_cleanup_still_blocks_and_legacy_explore_still_works(self):
        folder = self.pair(status='blocked', restored=True, cleanup='unknown')
        (folder / 'report.html').write_bytes(b'old report')
        before = self.files()
        self.assertEqual(self.request('/files/' + PAIR + '/report.html'), b'old report')
        self.assertEqual(self.request('/api/tasks')['blocker']['reason'], 'cleanup')
        self.request('/api/explore', 409, body=dict(package=PACKAGE))
        self.assertEqual(self.files(), before)
        path = folder / 'task.json'
        queue.put(path, dict(queue.read(path), cleanup='confirmed'))
        self.request('/api/explore', 403, body=dict(package=PACKAGE), authorized=False)
        self.request('/api/explore', 400, body=dict(package=PACKAGE, consent=False))
        key = self.request('/api/explore', 202, body=dict(package=PACKAGE, consent=True))['key']
        self.wait()
        row, old = self.request('/api/tasks')['tasks']
        self.assertEqual((row['key'], row['profile'], row['package']), (key, 'explore', PACKAGE))
        self.assertFalse(row['review_consent'])
        self.assertEqual(row['deputy'], {})
        self.assertEqual(old['key'], PAIR)
        self.assertTrue(old['review_consent'])
        self.assertFalse(any(self.root.rglob('deputy.json')))
