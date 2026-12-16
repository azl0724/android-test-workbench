"""Reproduce a warm resume at a non-home page. Never contact a device."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from scripts import mac_start
from test_operator_flow import SyntheticFixture, SyntheticPhone
from workbench import console
from workbench.blind import device
from workbench.blind.common import put, read, sha
from workbench.clone import idle_evidence as idle, paired, queue
from workbench.clone.port import HOST


class About(SyntheticPhone):
    def source(self):
        return ('<hierarchy><node class="android.widget.TextView" text="关于" '
                f'package="{HOST}" bounds="[0,0][100,100]" enabled="true" '
                'displayed="true" resource-id="title"/></hierarchy>')


class Absent(SyntheticFixture):
    def absent(self):
        super().absent()
        self.receipt.update(uid=None, installed=False, uid_verified=False, removed=False, absent_after=False)


class InterruptedLaunch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = root = Path(temp.name).resolve()
        (root/'device.lock').touch()
        apk = root/'demo.apk'
        apk.write_bytes(b'offline')
        apk.with_suffix('.apk.sha256').write_text(sha(b'offline'))

        def release(folder):
            put(folder/'session.private.json', dict(closed=True, at=device.now()))
            return 'confirmed'

        self.folder = folder = root/'clone-v1'/('ui-'+'a'*16)
        target = dict(package=HOST, version_code='763', app_version='4.1.0')
        prior = dict(profile='paired', version='0.3.0-preview.1', apk_sha256=sha(b'offline'),
                     operator_sha256='8c3c6072622e4333bb6ba4805c2b79b0802cbbc8cbe7d03b99fc465aeb9abaf4',
                     revision='e0b0da5dcc2df24d337c96b3f2bd676afd8c0b7f',
                     build='6fadd9ec75033eda5e870ebc6f4ebaa6009339d39bed3986c07dad9b481e03db')
        with patch.multiple(paired, APK=apk, Phone=About, Fixture=Absent, release=release,
                            identify=lambda _: ('synthetic', target), prepare=lambda: prior.copy(),
                            enrollment=lambda _: (sha(b'synthetic'), target)):
            queue.enqueue(root, folder.name, profile='paired', origin='console')
            self.task = queue.work(root, only=folder.name)
        self.assertEqual(self.task['status'], 'blocked')
        self.assertFalse(self.task['restored'])
        (folder/'deputy').mkdir()
        receipt = dict(task_sha256=idle.digest(folder/'task.json'), tool_calls=0, exit_code=2,
                       status='invalid', client_exit=0, ended=device.now())
        put(folder/'deputy.json', receipt)
        put(folder/'deputy'/'receipt.json', receipt)
        self.args = [str(folder), receipt['task_sha256'], idle.digest(folder/'deputy.json')]

    def review(self, option, code=0, args=None):
        with redirect_stdout(StringIO()):
            self.assertEqual(idle.main([option, *(args or self.args)]), code)

    def test_separate_decision_preserves_failure_and_is_required_at_both_gates(self):
        old = {p: p.read_bytes() for p in self.folder.rglob('*') if p.is_file()}
        idle.proof(self.folder)
        self.review('--check')
        self.review('--log-reviewed', 2, [*self.args[:2], '0'*64])
        self.assertFalse(mac_start.activation_idle(self.folder, self.task))
        with self.assertRaisesRegex(RuntimeError, '清理未确认'):
            queue.work(self.root)
        self.review('--log-reviewed')
        self.review('--log-reviewed', 2)
        self.assertTrue(mac_start.activation_idle(self.folder, self.task))
        with self.assertRaisesRegex(RuntimeError, '没有待执行任务'):
            queue.work(self.root)
        row = console.snapshot(self.folder)
        self.assertEqual((row['status'], row['restored'], row['activation_only']), ('blocked', False, True))
        self.assertEqual(old, {p: p.read_bytes() for p in self.folder.rglob('*') if p.is_file()})

    def test_changes_are_not_eligible(self):
        self.review('--log-reviewed')
        for rel in ('first/fixture.json', 'first/session.private.json', 'first/actions.json',
                    'deputy/receipt.json', 'submission.json', 'evidence.json', 'frames.json',
                    'frame-00001.png', 'frame-00001.xml', 'sessions.json', 'task.json'):
            path = self.folder/rel
            data = path.read_bytes()
            path.unlink()
            path.write_bytes(b'{}')
            self.assertFalse(idle.no_change(self.folder), rel)
            path.write_bytes(data)
        (self.folder/'replay').mkdir()
        self.assertFalse(idle.no_change(self.folder))

    def test_rehashed_action_cannot_be_approved(self):
        path = self.folder/'first/actions.json'
        put(path, read(path)*2)
        index = self.folder/'evidence.json'
        data = read(index)
        data['files']['first/actions.json'] = idle.digest(path)
        put(index, data)
        self.task['artifacts']['evidence.json'] = idle.digest(index)
        put(self.folder/'task.json', self.task)
        task_sha = idle.digest(self.folder/'task.json')
        old = read(self.folder/'deputy.json')
        old.update(task_sha256=task_sha)
        for name in ('deputy.json','deputy/receipt.json'):
            put(self.folder/name, old)
        self.review('--log-reviewed', 2, [self.args[0],task_sha,idle.digest(self.folder/'deputy.json')])
        self.assertFalse(idle.no_change(self.folder))
