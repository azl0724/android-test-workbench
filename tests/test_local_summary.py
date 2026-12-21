"""Loopback-only exploration exports with synthetic ledgers and reports."""
from concurrent.futures import ThreadPoolExecutor
import fcntl
from hashlib import sha256
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import patch
import zipfile

from workbench import console
from workbench.blind.engine import blank


class LocalSummaryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        (self.root / 'device.lock').touch()
        self.key = 'ex-1234567890abcdef'
        self.folder = self.root / 'clone-v1' / self.key
        self.folder.mkdir(parents=True)
        self.files = {'report.html': b'<p>private</p>', 'features.xlsx': b'PK-private',
                      'cases.json': b'[]', 'run.json': json.dumps(blank()).encode()}
        for name, content in self.files.items():
            (self.folder / name).write_bytes(content)
        self.write_task()
        self.server = console.Console(self.root)
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(self.server.shutdown)
        self.headers = {'Origin': 'http://' + self.server.host, 'X-Console-Token': self.server.token}
        self.view = f'/files/{self.key}/run-summary.json'
        self.save = '/api/export/' + self.key
        self.path = self.root / 'exports' / self.key / 'reports.zip'

    def write_task(self, **updates):
        task = dict(key=self.key, id=self.key, package='private.example', origin='console',
                    profile='explore', status='blocked', ended='2026-12-19T00:00:01+00:00',
                    artifacts={k: sha256(v).hexdigest() for k, v in self.files.items()})
        task.update(updates)
        (self.folder / 'task.json').write_text(json.dumps(task))

    def request(self, status=200, *, get=None, post=None, headers=None, body=None):
        client = HTTPConnection(self.server.host, timeout=5)
        try:
            client.request('GET' if get else 'POST', get or post or self.save, body=body,
                           headers={} if get else self.headers if headers is None else headers)
            response = client.getresponse()
            data = response.read()
            self.assertEqual(response.status, status, data)
            self.assertIsNone(response.getheader('Content-Disposition'))
            self.assertNotIn(b'private', data)
            self.assertNotIn(str(self.root).encode(), data)
            return data
        finally:
            client.close()

    def test_inline_and_atomic_repeat(self):
        before = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        summary = self.request(get=self.view)
        self.assertEqual(json.loads(summary), console.snapshot(self.folder)['run_summary'])
        self.assertNotIn(self.key.encode(), summary)
        self.assertFalse(self.path.parent.exists())
        with ThreadPoolExecutor(3) as pool:
            results = list(pool.map(lambda _: self.request(), range(3)))
        self.assertEqual(results, [results[0]] * 3)
        self.assertEqual(json.loads(results[0]), {'path': str(self.path.relative_to(self.root))})
        with zipfile.ZipFile(self.path) as archive:
            self.assertEqual(archive.namelist(), [*console.DISCOVERY_EXPORTS, 'run-summary.json'])
            for name in console.DISCOVERY_EXPORTS:
                self.assertEqual(archive.read(name), self.files[name])
            self.assertEqual(archive.read('run-summary.json'), summary)
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir()}, before)
        previous = self.path.stat()
        self.request()
        self.assertTrue(os.path.samestat(previous, self.path.stat()))
        self.assertEqual(self.path.stat().st_mtime_ns, previous.st_mtime_ns)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        self.path.write_bytes(b'incomplete')
        self.request(409)
        self.assertEqual(self.path.read_bytes(), b'incomplete')

    def test_token_empty_body_and_exact_route(self):
        with patch.object(self.server, 'submit') as submit:
            self.request(403, headers={})
            self.request(403, headers=dict(self.headers, Origin='null'))
            self.request(403, headers=dict(self.headers, **{'Sec-Fetch-Site': 'cross-site'}))
            self.request(400, body=b'{}')
            self.request(404, get=self.save)
            self.request(404, get=self.view.replace('/files/', '/download/'))
            for suffix in ('?path=test', '/../test', '%2f', '/'):
                self.request(404, post=self.save + suffix)
            self.request(404, post=self.save.replace('ex-', 'ui-'))
            submit.assert_not_called()
        self.assertFalse(self.path.parent.exists())

    def test_terminal_and_idle_only(self):
        for status in ('completed', 'failed', 'blocked', 'stopped', 'insufficient'):
            self.write_task(status=status)
            self.request(get=self.view)
            self.request()
            self.path.unlink()
        for update in ({'status': 'running'}, {'status': 'queued'}, {'checking': True},
                       {'ended': None}, {'ended': 'invalid'}, {'active': True}, {'origin': 'cli'}, {'profile': 'paired'}):
            self.write_task(**update)
            self.request(404, get=self.view)
            self.request(409)
        self.write_task(active=True)
        self.request(409)
        self.write_task()
        self.server.active = 'another'
        self.request(409)
        self.server.active = None
        with (self.root / 'device.lock').open('rb') as lease:
            fcntl.flock(lease, fcntl.LOCK_EX)
            self.request(409)
        self.assertFalse(self.path.exists())

    def test_changed_run_cannot_claim_coverage(self):
        run = blank()
        run['entries'] = [dict(entry=dict(kind='tap', key='private'), status='observed',
                               replay=dict(status='passed'))]
        (self.folder / 'run.json').write_text(json.dumps(run))
        self.request(404, get=self.view)
        self.request(409)
        summary = console.snapshot(self.folder)['run_summary']
        self.assertEqual(summary['导航覆盖'], {'可用记录': '缺失'})
        self.write_task(artifacts={})
        self.assertEqual(json.loads(self.request(get=self.view)), summary)

    def test_integrity_sources_and_no_partial_bundle(self):
        for name, content in self.files.items():
            source = self.folder / name
            source.write_bytes(content + b' ')
            self.request(409)
            source.unlink()
            self.request(409)
            source.symlink_to(self.root / 'device.lock')
            self.request(409)
            source.unlink()
            source.write_bytes(content)
        self.write_task(artifacts={})
        self.request(get=self.view)
        self.request(409)
        self.assertFalse(self.path.parent.exists())
        self.write_task()
        with patch.object(console.os, 'fsync', side_effect=OSError('private')):
            self.request(409)
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_existing_public_location_is_not_used_or_chmodded(self):
        for path in (self.root / 'exports', self.path.parent):
            path.mkdir()
            path.chmod(0o755)
            self.request(409)
            self.assertEqual(path.stat().st_mode & 0o777, 0o755)
            self.assertFalse(self.path.exists())
            path.chmod(0o700)
        self.request()
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.path.chmod(0o644)
        self.request(409)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o644)

    def test_output_links_and_racing_writer(self):
        elsewhere = self.root / 'untouched'
        elsewhere.mkdir()
        for path in (self.root / 'exports', self.path.parent, self.path):
            path.symlink_to(elsewhere)
            self.request(409)
            self.assertEqual(list(elsewhere.iterdir()), [])
            path.unlink()
            if path != self.path:
                path.mkdir(mode=0o700)
        link = os.link

        def race(*args, **kwargs):
            self.path.write_bytes(b'winner')
            link(*args, **kwargs)

        with patch.object(console.os, 'link', side_effect=race):
            self.request(409)
        self.assertEqual(self.path.read_bytes(), b'winner')
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
