"""Exercise the loopback protocol without touching a device."""
from http.client import HTTPConnection
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from workbench import console
from workbench.clone import exploration


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / 'device.lock').touch()
        self.server = console.Console(self.root)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.02,))
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(self.server.shutdown)
        self.write_headers = {'Origin': 'http://' + self.server.host,
                              'X-Console-Token': self.server.token}

    def test_capture_is_bound_to_one_exploration_and_worker(self):
        package = 'org.example.demo'
        target = dict(model='synthetic', sdk='34', package=package, app_version='1')
        with patch.dict(console.os.environ, ATW_CAPTURE_MODE='paired-v1',
                        AT01_APPIUM_PORT='4723', APPIUM_HOME='not-for-worker'), \
                patch.object(exploration, 'enrollment', return_value=(exploration.sha(b'local'), {})), \
                patch.object(exploration, 'identify', return_value=('local', target)), \
                patch.object(exploration.subprocess, 'run') as process:
            process.return_value.returncode = 2
            for only in (True, False):
                with self.subTest(only=only), console.Console(self.root, explore_only=only) as server:
                    mode = {'capture_mode': 'paired-v1'} if only else {}
                    key = server.submit(None, package=package)
                    self.assertTrue(key)
                    server.worker.join(5)
                    self.assertFalse(server.worker.is_alive())
                    self.assertIsNone(server.submit(None, package=package))
                    process.assert_called_once()
                    env = process.call_args.kwargs['env']
                    self.assertEqual(env['AT01_APPIUM_PORT'], '14723' if only else '4723')
                    self.assertEqual(env['ANDROID_SERIAL'], 'local')
                    self.assertNotIn('APPIUM_HOME', env)
                    self.assertEqual('ATW_CAPTURE_MODE' in env, only)
                    self.assertEqual(env.get('ATW_CAPTURE_MODE'), mode.get('capture_mode'))
                    process.reset_mock()
                    data = server.tasks()
                    task = next(t for t in data['tasks'] if t['key'] == key)
                    for record in (data, task, task['run_summary']['任务'],
                                   exploration.read(server.folder/key/'task.json'),
                                   exploration.read(server.folder/key/'submission.json')):
                        self.assertEqual('capture_mode' in record, only)
                        self.assertEqual(record.get('capture_mode'), mode.get('capture_mode'))

    def test_capture_invalid_or_mismatched_mode_cannot_claim_queued_work(self):
        key = 'ex-' + 'b'*16
        options = dict(package='org.example.demo', origin='console', profile='explore')
        with patch.dict(console.os.environ, ATW_CAPTURE_MODE='unknown'):
            with self.assertRaises(ValueError):
                console.Console(self.root, explore_only=True)
        for only, mode in ((True, 'invalid'), (False, 'paired-v1')):
            with self.assertRaises(RuntimeError):
                console.queue.enqueue(self.root, key, explore_only=only, capture_mode=mode, **options)
        task = console.queue.enqueue(self.root, key, explore_only=True, capture_mode='paired-v1', **options)
        with patch.object(exploration, 'identify') as identify:
            with self.assertRaises(RuntimeError):
                console.queue.work(self.root, only=key, explore_only=True)
            self.assertFalse(self.server.tasks()['tasks'][0]['retryable'])
            self.assertIsNone(self.server.submit(key))
            self.assertEqual(exploration.read(self.server.folder/key/'task.json'), task)
            identify.assert_not_called()

    def request(self, path, expected=200, method='GET', body=None, **headers):
        client = HTTPConnection(self.server.host, timeout=3)
        try:
            client.request(method, path, body=body, headers=headers)
            response = client.getresponse()
            self.assertEqual(response.status, expected, path)
            self.headers = response.headers
            return response.read()
        finally:
            client.close()

    def post(self, path, expected=202, consent=None):
        headers = dict(self.write_headers)
        body = None
        if consent is not None:
            headers['Content-Type'] = 'application/json'
            body = json.dumps(dict(deputyConsent=consent))
        return json.loads(self.request(path, expected, 'POST', body=body, **headers))

    def enqueue(self, root, key, profile, origin='cli', *, require_idle=False):
        folder = root / 'clone-v1' / key
        folder.mkdir(parents=True)
        task = dict(key=key, profile=profile, status='queued', queued=123,
                    origin=origin, submission_sha256='a' * 64)
        (folder / 'task.json').write_text(json.dumps(task))
        return task

    @unittest.skipUnless(shutil.which('node'), 'JavaScript runtime not installed')
    def test_exploration_prefill_is_valid_local_and_does_not_dispatch(self):
        page = self.request('/').decode()
        script = page[page.index('const packageValid='):page.index('function switchMode(')]
        on_input = next(line for line in page.splitlines() if line.startswith("$('package').oninput="))
        # No submit, network or storage primitives are provided to the fragment.
        subprocess.run(['node', '-e', """
const assert=require('node:assert/strict')
const field={value:''}, $=id=>field, controls=()=>{}
""" + script + on_input + """
const row=package=>({profile:'explore', package})
const current={...row('org.active'),this_handoff:true}
const invalid=[{profile:'paired',package:'org.ignore',this_handoff:true},
               row('bad'),row('org.'+'a'.repeat(252)),row(null),row('org.demo ')]
prefillPackage(invalid)
assert.equal(field.value,'')
prefillPackage([...invalid,row('org.newer'),current])
assert.equal(field.value,'org.active')
field.value=''
prefillPackage([current])
assert.equal(field.value,'')
packageChosen=false
prefillPackage([...invalid,row('org.latest'),row('org.old')])
assert.equal(field.value,'org.latest')
packageChosen=false
field.value='org.custom'
field.oninput()
prefillPackage([current])
assert.equal(field.value,'org.custom')
field.value=''
field.oninput()
prefillPackage([current])
assert.equal(field.value,'')
"""], check=True, timeout=10)

    def test_loopback(self):
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
        page = self.request('/').decode()
        self.assertIn(self.server.token, page)
        self.assertIn('frame-ancestors', self.headers['Content-Security-Policy'])
        self.assertIn('0.3.0-preview.23', page)
        self.assertNotIn('__TOKEN__', page)
        self.assertNotIn('id="consent"', page)
        self.assertNotIn("$('consent')", page)
        self.assertNotIn('<input', page.split('id="pairedForm">', 1)[1].split('</div>', 1)[0])
        for name in ('exploreScope', 'exploreCapture', 'exploreStart'):
            self.assertIn(f'id="{name}"', page)
        self.assertIn('aria-describedby="exploreScope exploreCapture"', page)
        self.assertIn("JSON.stringify({package:packageName()})", page)
        for retired in ('checkbox', 'exploreConsent', 'resetExploreConsent', '确认授权', '授权确认'):
            self.assertNotIn(retired, page)
        self.assertNotRegex(page, r'''(?i)\bconsent["']?\s*[:=]''')
        self.assertNotRegex(page, r'\bconfirm\s*\(')
        self.assertIn('aria-describedby="pairScope pairCapture"', page)
        self.assertNotIn('deputyConsent', page)
        self.assertNotIn('id="scope"', page)
        self.assertNotIn('付费复核', page)
        self.assertTrue(json.loads(self.request('/api/tasks'))['deepseek'])
        self.assertEqual(json.loads(self.request('/api/tasks'))['tasks'], [])
        self.request('/', 403, Host='other.example')
        self.request('/api/tasks', 403, Origin='null')
        self.request('/api/start', 404)
        with patch.object(console.queue, 'enqueue') as enqueue:
            for headers in ({}, {'Origin': self.write_headers['Origin']},
                            {'X-Console-Token': self.server.token},
                            dict(self.write_headers, Origin='https://other.example'),
                            dict(self.write_headers, Host='other.example'),
                            {**self.write_headers, 'Sec-Fetch-Site': 'cross-site'}):
                self.request('/api/start', 403, 'POST', **headers)
            self.post('/api/start?profile=other', 404)
            self.post('/api/retry/other', 404)
            enqueue.assert_not_called()

    def test_locked_then_explicit_retry(self):
        entered, release = threading.Event(), threading.Event()

        def worker(root, only):
            entered.set()
            release.wait(3)
            raise BlockingIOError()

        with patch.object(console.queue, 'enqueue', side_effect=self.enqueue) as enqueue, \
                patch.object(console.queue, 'work', side_effect=worker) as work:
            key = self.post('/api/start')['key']
            retry = '/api/retry/' + key
            try:
                self.assertTrue(entered.wait(2))
                self.post('/api/start', 409)
                self.post(retry, 409)
                data = json.loads(self.request('/api/tasks'))
                self.assertEqual(data['active'], key)
                self.assertIsNone(data['blocker'])
            finally:
                release.set()
                self.server.worker.join(3)
            work.assert_called_once_with(self.root, only=key)
            row, = json.loads(self.request('/api/tasks'))['tasks']
            self.assertTrue(row['retryable'])
            self.assertIn('锁', row['message'])
            self.assertEqual(self.post(retry)['key'], key)
            self.server.worker.join(3)
            self.assertEqual(work.call_count, 2)
            work.assert_called_with(self.root, only=key)
            enqueue.assert_called_once_with(self.root, key, profile='paired', origin='console', require_idle=True)
            for status in ('running', 'verified', 'blocked', 'failed'):
                (self.server.folder / key / 'task.json').write_text(json.dumps(
                    dict(key=key, profile='paired', status=status)))
                self.post(retry, 409)
            self.assertEqual(work.call_count, 2)

    def test_unresolved_history_blocks_both_modes_and_retries(self):
        paired = 'ui-' + '1' * 16
        explore = 'ex-' + '2' * 16
        self.enqueue(self.root, paired, 'paired', 'console')
        console.queue.enqueue(self.root, explore, profile='explore', origin='console', package='org.app')
        key = 'ex-' + '3' * 16
        task = console.queue.enqueue(self.root, key, profile='explore', origin='console', package='org.app')
        path = self.server.folder / key / 'task.json'
        def state():
            return json.loads(self.request('/api/tasks'))
        self.assertIsNone(state()['blocker'])
        with patch.object(console.queue, 'enqueue') as enqueue, patch.object(console.queue, 'work') as work, \
                patch('workbench.clone.deputy.dispatch') as dispatch:
            for change, reason in (
                    (dict(status='blocked', restored=False, cleanup='unknown'), 'cleanup'),
                    (dict(status='failed', restored=False), 'restore'),
                    (dict(status='running'), 'running'), (dict(status='starting'), 'running'),
                    (dict(status='stopping'), 'running'), (dict(status='blocked', checking=True), 'running')):
                with self.subTest(change=change):
                    path.write_text(json.dumps({**task, **change}))
                    before = {p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
                    data = state()
                    self.assertEqual(data['blocker'], dict(profile='explore', key=key, reason=reason))
                    self.assertFalse(any(t['retryable'] for t in data['tasks']))
                    self.post('/api/start', 409)
                    self.explore(expected=409)
                    for queued in (paired, explore):
                        self.post('/api/retry/' + queued, 409)
                    self.assertEqual(before, {p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
            enqueue.assert_not_called()
            work.assert_not_called()
            dispatch.assert_not_called()
            self.assertIsNone(self.server.worker)
        path.write_text(json.dumps(dict(task, status='blocked', restored=True, cleanup='confirmed')))
        data = state()
        self.assertIsNone(data['blocker'])
        self.assertEqual({t['key'] for t in data['tasks'] if t['retryable']}, {paired, explore})

    def test_legacy_blocker_and_unknown_scan_are_private(self):
        folder = self.root / 'exploration' / 'private.path'
        folder.mkdir(parents=True)
        (folder / 'task.json').write_text(json.dumps(dict(status='running', id=folder.name, error='private')))
        data = json.loads(self.request('/api/tasks'))
        self.assertEqual(data['blocker'], dict(reason='running', profile='legacy', key=None))
        self.assertEqual(data['tasks'], [])
        with patch.object(console.queue, 'unresolved', side_effect=ValueError('private.path')):
            data = json.loads(self.request('/api/tasks'))
            self.assertEqual(data['blocker'], dict(reason='unknown', profile='legacy', key=None))
            self.post('/api/start', 409)
            self.explore(expected=409)
            self.assertFalse(self.server.folder.exists())

    def test_activation_only_requires_verified_exception(self):
        task = self.enqueue(self.root, 'old', 'paired')
        task.update(status='blocked', restored=False, cleanup='confirmed')
        (self.server.folder / 'old' / 'task.json').write_text(json.dumps(task))
        self.assertEqual(self.server.tasks()['blocker']['reason'], 'restore')
        with patch.object(console.queue.idle_evidence, 'no_change', return_value=True):
            data = self.server.tasks()
            self.assertTrue(data['tasks'][0]['activation_only'])
            self.assertIsNone(data['blocker'])

    def test_history_changes_before_lock(self):
        for request in (lambda: self.post('/api/start', 409), lambda: self.explore(expected=409)):
            with patch.object(console.queue, 'unresolved', side_effect=[None, self.root / 'old']) as scan, \
                    patch.object(console.queue, 'frozen') as frozen:
                request()
                self.assertEqual(scan.call_count, 2)
                frozen.assert_not_called()
                self.assertIsNone(self.server.worker)
                self.assertFalse(any(self.server.folder.glob('*/task.json')))

    def test_history_and_evidence(self):
        key = 'run-1'
        task = self.enqueue(self.root, key, 'paired')
        self.enqueue(self.root, 'old', 'legacy')
        folder = self.server.folder / key
        task.update(status='blocked', error='/private/data', exit_code=2,
                    restored=False, cleanup='unknown')
        (folder / 'task.json').write_text(json.dumps(task))
        progress = dict(stage='first', step='L02', state='blocked',
                        counts=dict(first=1, replay=0), frames=1)
        (folder / 'progress.json').write_text(json.dumps(progress))
        for name in ('frame-00001.xml', 'frame-00001.png', 'report.html', 'features.xlsx'):
            (folder / name).write_bytes(b'example')
        row, = json.loads(self.request('/api/tasks'))['tasks']
        self.assertEqual(row['progress'], progress)
        self.assertFalse(row['restored'])
        self.assertEqual(row['exit_code'], 2)
        self.assertNotIn('/private', row['error'])
        self.assertEqual(row['frames'], ['frame-00001'])
        self.assertEqual(self.request('/files/run-1/report.html'), b'example')
        self.assertIn('sandbox', self.headers['Content-Security-Policy'])
        self.request('/files/run-1/frame-00001.xml')
        self.assertEqual(self.headers.get_content_type(), 'text/plain')
        self.request('/download/run-1/features.xlsx')
        self.assertIn('attachment', self.headers['Content-Disposition'])
        (folder / 'cases.json').symlink_to(folder / 'task.json')
        (self.server.folder / 'linked').symlink_to(folder)
        (self.server.folder / 'old' / 'report.html').write_bytes(b'legacy')
        for path in ('run-1/cases.json', 'run-1/task.json', 'linked/report.html',
                     'old/report.html', '../report.html', 'run-1/%2e%2e/report.html'):
            self.request('/files/' + path, 404)

    def finish(self, root, only):
        path = root / 'clone-v1' / only / 'task.json'
        task = json.loads(path.read_text())
        task.update(status='failed', exit_code=1)
        path.write_text(json.dumps(task))
        return task

    def submit_and_wait(self, path='/api/start', consent=None):
        key = self.post(path, consent=consent)['key']
        self.server.worker.join(3)
        self.assertFalse(self.server.worker.is_alive())
        return self.server.folder / key

    @patch('workbench.clone.deputy.dispatch')
    def test_disabled_and_old_queue_do_not_dispatch(self, dispatch):
        self.server.deepseek = False
        self.assertFalse(json.loads(self.request('/api/tasks'))['deepseek'])
        with patch.object(console.queue, 'enqueue', side_effect=self.enqueue), \
                patch.object(console.queue, 'work', side_effect=self.finish):
            self.post('/api/start', 403, True)
            folder = self.submit_and_wait()
            self.assertFalse((folder / console.CONSENT).exists())
            key = 'ui-' + '1' * 16
            self.enqueue(self.root, key, 'paired', 'console')
            self.server.deepseek = True
            self.post('/api/start', 400, 1)
            self.post('/api/start', 400, 'true')
            self.post('/api/retry/' + key, 400, True)
            folder = self.submit_and_wait(consent=False)
            self.assertFalse((folder / console.CONSENT).exists())
            self.submit_and_wait('/api/retry/' + key)
            self.request('/api/tasks')
            dispatch.assert_not_called()

    @patch('workbench.clone.deputy.dispatch')
    @patch('workbench.clone.deputy.verify', return_value=0)
    def test_receipt_only_after_terminal_return(self, verify, dispatch):
        self.server.deepseek = True
        receipt = dict(status='completed', assignment='gap', elapsed_ms=230, model='stub',
                       usage={'total_tokens': 42}, input_sha256='1' * 64, output_sha256='2' * 64,
                       result=dict(focus='L02', diagnosis='gap', counterexample='x', check='y'))

        def review(folder):
            self.assertEqual(console.record(folder, 'task.json')['status'], 'failed')
            (folder / 'deputy.json').write_text(json.dumps(receipt))
            (folder / 'deputy').mkdir()
            (folder / 'deputy' / 'input.json').write_text('private')
            (folder / 'deputy' / 'output.txt').write_text('private')
            return 0

        dispatch.side_effect = review
        with patch.object(console.queue, 'enqueue', side_effect=self.enqueue), \
                patch.object(console.queue, 'work', side_effect=BlockingIOError) as work:
            folder = self.submit_and_wait()
            self.assertEqual(console.record(folder, console.CONSENT), dict(
                key=folder.name, submission_sha256='a' * 64,
                source='paired-default', review='codex-deputy-v1'))
            self.assertTrue(json.loads(self.request('/api/tasks'))['tasks'][0]['review_consent'])
            dispatch.assert_not_called()
            work.side_effect = self.finish
            self.submit_and_wait('/api/retry/' + folder.name)
            self.post('/api/retry/' + folder.name, 409)
        for _ in range(3):
            data = self.request('/api/tasks')
            self.assertNotIn(b'private', data)
            row, = json.loads(data)['tasks']
            self.assertEqual((row['status'], row['exit_code']), ('failed', 1))
            self.assertEqual(row['deputy'], receipt)
        base = '/download/' + folder.name + '/'
        self.assertEqual(json.loads(self.request(base + 'deputy.json')), receipt)
        self.assertIn('attachment', self.headers['Content-Disposition'])
        for name in ('deputy/input.json', 'deputy/output.txt', console.CONSENT):
            self.request(base + name, 404)
        self.request('/files/' + folder.name + '/deputy.json', 404)
        verify.assert_called_with(folder)
        verify.return_value = 2
        row, = json.loads(self.request('/api/tasks'))['tasks']
        self.assertEqual(row['deputy'], dict(status='invalid'))
        self.request(base + 'deputy.json', 404)
        for status in ('running', 'pending'):
            (folder / 'deputy.json').write_text(json.dumps(dict(receipt, status=status)))
            row, = json.loads(self.request('/api/tasks'))['tasks']
            self.assertEqual(row['deputy'], dict(status='unknown'))
            self.request(base + 'deputy.json', 404)
        dispatch.assert_called_once_with(folder)

    @patch('workbench.clone.deputy.dispatch', side_effect=RuntimeError('private'))
    def test_provider_failure_is_separate(self, dispatch):
        self.server.deepseek = True
        with patch.object(console.queue, 'enqueue', side_effect=self.enqueue), \
                patch.object(console.queue, 'work', side_effect=self.finish):
            folder = self.submit_and_wait(consent=True)
        for _ in range(2):
            row, = json.loads(self.request('/api/tasks'))['tasks']
            self.assertEqual(row['status'], 'failed')
            self.assertIn('协作不可用', row['message'])
            self.assertNotIn('private', row['message'])
        dispatch.assert_called_once_with(folder)

    def test_cli_defaults_and_explicit_shutdown(self):
        for args, environment, expected in [
                ([], {}, True), (['--no-deepseek'], {}, False),
                ([], {'ATW_DEEPSEEK': '0'}, False),
                (['--deepseek'], {'ATW_DEEPSEEK': '0'}, True)]:
            with self.subTest(args=args, env=environment), patch.dict(console.os.environ, environment, clear=True), \
                    patch.object(console, 'Console') as server, patch.object(console.os, 'umask'):
                server.return_value.__enter__.return_value.host = 'localhost'
                self.assertEqual(console.main(['--root', str(self.root), '--no-open', *args]), 0)
                self.assertIs(server.call_args.kwargs['deepseek'], expected)

    @patch('workbench.clone.deputy.dispatch')
    def test_changed_review_record_does_not_dispatch_on_retry(self, dispatch):
        with patch.object(console.queue, 'enqueue', side_effect=self.enqueue), \
                patch.object(console.queue, 'work', side_effect=BlockingIOError) as work:
            folder = self.submit_and_wait()
            path = folder / console.CONSENT
            original = path.read_bytes()
            for wrong in (original.replace(b'paired-default', b'unknown'),
                          original.replace(b'"source":', b'"source":0,"source":'),
                          original.replace(b'a' * 64, b'b' * 64)):
                path.chmod(0o600)
                path.write_bytes(wrong)
                self.assertFalse(console.opted_in(folder, console.record(folder, 'task.json')))
            work.side_effect = self.finish
            self.submit_and_wait('/api/retry/' + folder.name)
        dispatch.assert_not_called()

    def test_requires_original_root(self):
        with self.assertRaises(ValueError):
            console.Console(self.root / 'device.lock')

    def explore(self, package='com.example.demo', expected=202, raw=None):
        headers = dict(self.write_headers, **{'Content-Type': 'application/json'})
        body = json.dumps(dict(package=package)) if raw is None else raw
        return json.loads(self.request('/api/explore', expected, 'POST', body, **headers))

    def test_explore_rejects_ambiguous_or_unauthorized_requests(self):
        for body in ['', '{', '{}', 'null', '[]', '"org.app"', '[["package","org.app"]]',
                     '[{"package":"org.app"}]', '{"package":"com.app","consent":1}',
                     '{"package":"org.app","consent":null}', '{"package":"org.app","consent":"true"}',
                     '{"package":"org.app","package":"org.app"}', '{"consent":true}',
                     '{"package":"org.app","consent":true,"consent":true}',
                     '{"package":"org.app","deputyConsent":true}', '{"package":"org.app","flow":"a"}',
                     '{"consent":true,"package":"org.app","flow":"a"}',
                     '{"package":"org.app","consent":true,"consent":false}',
                     '{"package":"org.app","consent":true,"deputyConsent":true}',
                     '{"package":"org.app","consent":false}']:
            with self.subTest(body=body):
                self.explore(expected=400, raw=body)
        for invalid in ('', 'org', 'org..app', 'com.example/Name', 'org.app\n', 22, 'org.'+'x'*253):
            self.explore(invalid, 400)
        body = '{"package":"org.app"}'
        self.request('/api/explore', 400, 'POST', body, **self.write_headers)
        for headers in ({}, {'Origin': self.write_headers['Origin']},
                        {'X-Console-Token': self.server.token},
                        dict(self.write_headers, Origin='https://other.example'),
                        dict(self.write_headers, Host='other.example'),
                        {**self.write_headers, 'Sec-Fetch-Site': 'cross-site'}):
            self.request('/api/explore', 403, 'POST', body, **{'Content-Type': 'application/json', **headers})
        self.post('/api/stop/ui-'+'a'*16, 404)
        self.assertFalse(self.server.folder.exists())

    def test_explore_accepts_package_or_legacy_true_without_review(self):
        with patch.object(self.server, 'submit', return_value='ex-' + 'a' * 16) as submit:
            for body in ('{"package":"org.app"}', '{"consent":true,"package":"org.app"}'):
                self.explore(raw=body)
                submit.assert_called_once_with(None, None, package='org.app')
                submit.reset_mock()

    @patch('workbench.clone.deputy.dispatch')
    def test_explore_not_enrolled_and_reports(self, dispatch):
        self.server.deepseek = True
        key = self.explore()['key']
        self.server.worker.join(3)
        row, = json.loads(self.request('/api/tasks'))['tasks']
        self.assertEqual((row['profile'], row['status'], row['exit_code']), ('explore', 'blocked', 2))
        self.assertIn('未连接设备', row['error'])
        self.assertFalse(row['review_consent'])
        self.assertFalse(row['retryable'])
        self.assertEqual(set(row['artifacts']), set(console.DISCOVERY_EXPORTS))
        self.post('/api/stop/'+key, 409)
        self.post('/api/retry/'+key, 409)
        for name in row['artifacts']:
            self.assertTrue(self.request('/download/'+key+'/'+name))
        for name in ('session.private.json', 'task.json', 'run.json', 'inputs.json',
                     'deputy.json', 'frozen.json', 'actions.json', 'worker.log'):
            self.request('/files/'+key+'/'+name, 404)
        (self.server.folder/key/'report.html').write_text('changed')
        self.request('/files/'+key+'/report.html', 409)
        dispatch.assert_not_called()

    def test_explore_cancellation_targets_only_active_worker(self):
        entered, release = threading.Event(), threading.Event()
        def run(root, only):
            path = self.server.folder / only / 'task.json'
            task = json.loads(path.read_bytes())
            task['status'] = 'running'
            path.write_text(json.dumps(task))
            entered.set()
            release.wait(3)
        with patch.object(console.queue, 'work', side_effect=run):
            key = self.explore()['key']
            try:
                self.assertTrue(entered.wait(2))
                self.post('/api/start', 409)
                self.explore(expected=409)
                self.post('/api/stop/ex-'+'b'*16, 409)
                self.assertEqual(self.post('/api/stop/'+key)['status'], 'stopping')
                self.assertTrue((self.server.folder/key/'stop').is_file())
            finally:
                release.set()
                self.server.worker.join(3)

    def test_explore_queue_to_second_session_and_exports_offline(self):
        # A local W3C double and a disposable fake adb, never a real phone.
        import os
        import test_blind_local as local
        from workbench.blind.common import sha
        from workbench.blind.verify import verify
        from workbench.clone import exploration
        phone = local.ThreadingHTTPServer(('127.0.0.1', 0), local.Fake)
        phone.sessions = phone.closed = 0
        self.addCleanup(phone.server_close)
        self.addCleanup(phone.shutdown)
        threading.Thread(target=phone.serve_forever, args=(.05,), daemon=True).start()
        adb = self.root / 'offline-only'
        adb.write_text("""#!/bin/sh
case "$*" in
  'devices -l') echo 'test device';;
  *ro.product.model) echo Device;;
  *ro.build.version.sdk) echo 33;;
  *dumpsys*) echo 'versionName=1.0 versionCode=100';;
  *resolve-activity*) echo com.example.demo/.Start;;
  *) exit 1;;
esac
""")
        adb.chmod(0o700)
        env = dict(ANDROID_SERIAL='test', AT01_MODEL='Device', AT01_ADB=str(adb),
                   AT01_APPIUM_PORT=str(phone.server_port))
        binding = sha(b'test'), dict(model='Device', sdk='33')
        with patch.dict(os.environ, env), patch.object(exploration, 'enrollment', return_value=binding):
            key = self.explore()['key']
            self.server.worker.join(60)
            self.assertFalse(self.server.worker.is_alive())
        folder = self.server.folder / key
        row, = json.loads(self.request('/api/tasks'))['tasks']
        self.assertEqual((phone.sessions, phone.closed), (2, 2), row)
        self.assertTrue(verify(folder)['minimum_met'])
        self.assertEqual((row['status'], row['exit_code']), ('completed', 0))
        self.assertEqual([row['progress'][k] for k in ('entries','matched','uncovered','depth')], [3,2,1,2])
        for name in console.DISCOVERY_EXPORTS:
            self.assertEqual(self.request('/download/'+key+'/'+name), (folder/name).read_bytes())
        self.assertEqual(json.loads(self.request('/files/'+key+'/cases.json'))['business'], 'unverified')
        self.request('/files/'+key+'/report.html')
        self.assertIn('img-src data:', self.headers['Content-Security-Policy'])
        frame = row['frames'][0]
        self.request('/files/'+key+'/'+frame+'.png')
        (folder / (frame + '.xml')).write_text('changed')
        self.request('/files/'+key+'/'+frame+'.xml', 409)


if __name__ == '__main__':
    unittest.main()
