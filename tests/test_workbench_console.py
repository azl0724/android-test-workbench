"""Exercise the loopback protocol without touching a device."""
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from workbench import console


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

    def enqueue(self, root, key, profile, origin='cli'):
        folder = root / 'clone-v1' / key
        folder.mkdir(parents=True)
        task = dict(key=key, profile=profile, status='queued', queued=123,
                    origin=origin, submission_sha256='a' * 64)
        (folder / 'task.json').write_text(json.dumps(task))
        return task

    def test_loopback(self):
        self.assertEqual(self.server.server_address[0], '127.0.0.1')
        page = self.request('/').decode()
        self.assertIn(self.server.token, page)
        self.assertIn('frame-ancestors', self.headers['Content-Security-Policy'])
        self.assertIn('0.2.0-preview.3', page)
        self.assertNotIn('__TOKEN__', page)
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
                self.assertEqual(json.loads(self.request('/api/tasks'))['active'], key)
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
            enqueue.assert_called_once_with(self.root, key, profile='paired', origin='console')
            for status in ('running', 'verified', 'blocked', 'failed'):
                (self.server.folder / key / 'task.json').write_text(json.dumps(
                    dict(key=key, profile='paired', status=status)))
                self.post(retry, 409)
            self.assertEqual(work.call_count, 2)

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
            for consent in (None, False):
                folder = self.submit_and_wait(consent=consent)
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
            folder = self.submit_and_wait(consent=True)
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

    def test_requires_original_root(self):
        with self.assertRaises(ValueError):
            console.Console(self.root / 'device.lock')


if __name__ == '__main__':
    unittest.main()
