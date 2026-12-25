"""Exercise continuation receipts, locks and the unmodified explorer offline."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

if os.name == 'nt':
    raise unittest.SkipTest('Requires POSIX workbench locks')

from scripts import continue_unlaunched as resume
from workbench.blind import verify
from workbench.blind.common import canonical, put, read, sha
from workbench.clone import exploration, queue


KEY = 'ex-' + 'a' * 16
PKG = 'org.example.fixture'
TARGET = dict(package=PKG, model='demo', sdk='34', activity=PKG+'/.Start',
              version_code='1', app_version='1')
PROOF = b'def confirmed_abort(folder): return True\nfresh_handoff = confirmed_abort\n'
# No ADB executable and no network. Exercise the real Phone, Engine, worker,
# report and offline verifier with exactly one acknowledged synthetic launch.
FAKE = """
import json, runpy, sys
from workbench.blind import device
target = json.loads(sys.argv.pop())
device.adb = None
device.require_capture_assistants = lambda serial, guard: guard()
device.focus_snapshot = lambda serial, package, user, timeout: 'ready'
device.identify = lambda package: ('fixture', target.copy())
started = False
def reply(method, path, body=None, timeout=20):
    global started
    if path == '/status': return dict(ready=True)
    if path == '/session':
        assert body['capabilities']['alwaysMatch']['appium:skipServerInstallation'] is True
        return dict(sessionId='fixture')
    if method == 'DELETE': return None
    if path.endswith('/execute/sync'):
        assert not started and body['script'] == 'mobile: startActivity'
        started = True
        return None
    if path.endswith('/appium/settings'): return dict(waitForIdleTimeout=150)
    if path.endswith('/current_package') and started: return 'org.example.foreign'
    raise AssertionError()
device.rpc = reply
runpy.run_module('workbench.blind.worker', run_name='__main__')
"""


class ContinueUnlaunched(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = temp/'root'
        self.bundle = temp/'bundle'
        self.bundle.mkdir()
        (self.bundle/'SOURCE_COMMIT').write_text(resume.SOURCE + '\n')
        for i in range(143):
            (self.bundle/str(i)).touch()
        self.enterContext(patch.object(resume, 'BUNDLE_SHA256', sha(canonical(resume.inventory(self.bundle)))))
        self.proof = temp/'proof.py'
        self.proof.write_bytes(PROOF)
        self.enterContext(patch.object(resume, 'EVIDENCE', self.proof))
        self.enterContext(patch.object(resume, 'LAUNCH_EVIDENCE_SHA256', sha(PROOF)))
        self.folder = self.root/'clone-v1'/KEY
        self.folder.mkdir(parents=True)
        (self.root/'exploration').mkdir()
        self.lease = self.enterContext(queue.exclusive(self.root/'device.lock'))
        self.lock = self.folder.parent/'queue.lock'
        self.lock.touch()
        self.store = self.root/'.unlaunched-v1'
        self.claim = self.store/(KEY + '.claim.json')
        self.dest = self.store/KEY
        receipt = dict(key=KEY, status='queued', queued=time.time_ns(), exit_code=2,
                       capture_mode='paired-v1', **exploration.prepare(KEY, 'console', PKG))
        put(self.folder/'submission.json', receipt)
        put(self.folder/'task.json', dict(receipt, submission_sha256=sha(canonical(receipt)),
            status='blocked', phase='受阻', started=exploration.now(), ended=exploration.now(),
            cleanup='unknown', worker_exit=1, restored=True, device_key=sha(b'fixture'), target=TARGET))
        put(self.folder/'run.json', dict(exploration.blank(), phase='失败', error='RemoteError'))
        put(self.folder/'session.private.json', dict(creating=exploration.now()))
        self.original = resume.inventory(self.folder)
        self.enterContext(patch.object(exploration, 'enrollment',
                          return_value=(sha(b'fixture'), dict(model='demo', sdk='34'))))
        self.identify = self.enterContext(patch.object(exploration, 'identify', return_value=('fixture', TARGET)))
        self.enqueue = self.enterContext(patch.object(queue, 'enqueue', side_effect=AssertionError))
        self.dispatch = self.enterContext(patch.object(queue, 'work', side_effect=AssertionError))
        self.worker = self.enterContext(patch.object(exploration, '_run', side_effect=self.fake_worker))
        self.assistants = self.enterContext(patch.object(resume, 'require_assistants'))
        self.job = resume.Continuation()

    def test_missing_helpers_cannot_consume_receipt(self):
        self.assistants.side_effect = ValueError
        with self.assertRaises(ValueError):
            self.consume()
        self.assertFalse(self.store.exists())
        self.worker.assert_not_called()

    def consume(self):
        with queue.exclusive(self.lock):
            return self.job.consume(self.bundle, self.root, KEY, self.lease, exploration, queue, verify)

    def fake_worker(self, folder, serial, lease, *, capture_mode):
        self.assertEqual((folder, serial, lease, capture_mode), (self.dest, 'fixture', self.lease, 'paired-v1'))
        self.assertTrue(self.claim.is_file())
        self.assertEqual(resume.inventory(self.folder), self.original)
        with self.assertRaises(BlockingIOError):
            queue.exclusive(self.lock)
        with (folder/'worker.log').open('xb') as log:
            return subprocess.run([sys.executable, '-BES', '-c', FAKE, str(folder), str(os.getpid()),
                                   json.dumps(TARGET)], cwd=exploration.ROOT,
                                  env=dict(os.environ, ATW_CAPTURE_MODE=capture_mode),
                                  pass_fds=(lease.fileno(),), stdout=log, stderr=log, timeout=12).returncode

    def test_original_receipt_and_one_native_export(self):
        summary, code = self.consume()
        self.assertEqual(code, 2)
        self.assertEqual(summary, dict(status='blocked', cleanup='confirmed', verified=True,
                                      sessions=1, frames=0, actions=1))
        self.assertEqual(resume.inventory(self.folder), self.original)
        self.assertEqual({f.name for f in self.folder.parent.iterdir()}, {KEY, 'queue.lock'})
        self.assertEqual((self.dest/'submission.json').read_bytes(), (self.folder/'submission.json').read_bytes())
        self.assertFalse((self.dest/'submission.json').samefile(self.folder/'submission.json'))
        original = read(self.folder/'task.json')
        final = read(self.dest/'task.json')
        self.assertEqual(final['queued'], original['queued'])
        self.assertEqual(read(self.claim), dict(schema=1, key=KEY, started=final['started'],
            bundle_sha256=resume.BUNDLE_SHA256, original_task_sha256=self.original['task.json'],
            submission_sha256=self.original['submission.json'], original_files_sha256=sha(canonical(self.original))))
        self.assertEqual(self.claim.stat().st_mode & 0o777, 0o400)
        self.assertEqual([e['action'] for e in read(self.dest/'actions.json')], ['launch'])
        self.assertEqual(verify._blocked_launch(self.dest, final)['reason_code'], 'foreground')
        with self.assertRaises(ValueError):
            self.consume()
        self.worker.assert_called_once()
        self.enqueue.assert_not_called()
        self.dispatch.assert_not_called()

    def test_lease_must_be_held_and_match_original_descriptor(self):
        resume.check_lease(self.root, self.lease.fileno())
        with (self.root/'device.lock').open('rb') as foreign, self.assertRaises(BlockingIOError):
            resume.check_lease(self.root, foreign.fileno())
        with self.lock.open('rb') as wrong, self.assertRaises(ValueError):
            resume.check_lease(self.root, wrong.fileno())
        self.lease.close()
        with (self.root/'device.lock').open('rb') as unlocked, self.assertRaises(ValueError):
            resume.check_lease(self.root, unlocked.fileno())

    def test_missing_or_changed_review_never_contacts_worker(self):
        for evidence in (b'def confirmed_abort(folder): return False', b'def confirmed_abort(folder): return 1'):
            self.proof.write_bytes(evidence)
            with self.assertRaises(ValueError):
                self.consume()
            with patch.object(resume, 'LAUNCH_EVIDENCE_SHA256', sha(evidence)), self.assertRaises(ValueError):
                self.consume()
        self.identify.assert_not_called()
        self.worker.assert_not_called()
        self.assertFalse(self.store.exists())

    def test_claim_precedes_any_worker_and_survives_interruption(self):
        with patch.object(exploration, 'execute_exploration', side_effect=KeyboardInterrupt), \
                self.assertRaises(KeyboardInterrupt):
            self.consume()
        self.assertTrue(self.claim.exists())
        self.assertEqual(read(self.dest/'task.json')['status'], 'running')
        with self.assertRaises(ValueError):
            self.consume()
        self.worker.assert_not_called()
        self.assertEqual(resume.inventory(self.folder), self.original)

    def test_never_overwrite_claim_or_orphaned_attempt(self):
        self.store.mkdir(mode=0o700)
        self.claim.write_bytes(b'prior')
        with self.assertRaises(ValueError):
            self.consume()
        with self.assertRaises(FileExistsError):
            resume.create(self.claim, b'new')
        self.assertEqual(self.claim.read_bytes(), b'prior')
        self.claim.unlink()
        self.dest.mkdir()
        with self.assertRaises(ValueError):
            self.consume()
        self.identify.assert_not_called()
        self.worker.assert_not_called()

    def test_any_previous_action_session_or_extra_receipt_prevents_launch(self):
        original = read(self.folder/'run.json')
        for delta in (dict(actions=1), dict(sessions=[{}]), dict(events=[{}]), dict(frames=[{}])):
            put(self.folder/'run.json', original | delta)
            with self.assertRaises(ValueError):
                self.consume()
        put(self.folder/'run.json', original)
        for name in ('actions.json', 'stop', 'frozen.json'):
            put(self.folder/name, {} if name.endswith('.json') else b'')
            with self.assertRaises(ValueError):
                self.consume()
            (self.folder/name).unlink()
        self.identify.assert_not_called()
        self.worker.assert_not_called()

    def test_other_tasks_behind_original_blocker_still_checked(self):
        for parent in (self.root, self.root/'exploration', self.root/'clone-v1'):
            other = parent/'zzz'
            other.mkdir()
            for data in (dict(status='queued'), dict(status='running'),
                         dict(status='failed', cleanup='unknown'), dict(status='blocked', active=True)):
                put(other/'task.json', data)
                with self.assertRaises(ValueError):
                    self.consume()
            (other/'task.json').unlink()
            other.rmdir()
        self.identify.assert_not_called()
        self.worker.assert_not_called()

    def test_changed_target_or_package_inventory_denied(self):
        self.identify.return_value = ('fixture', TARGET | dict(version_code='2'))
        with self.assertRaises(ValueError):
            self.consume()
        self.identify.return_value = ('fixture', TARGET)
        (self.bundle/'0').write_text('changed')
        with self.assertRaises(ValueError):
            self.consume()
        self.assertFalse(self.claim.exists())
        self.worker.assert_not_called()

    def test_cli_denials_are_anonymous(self):
        run = subprocess.run([sys.executable, '-I', '-B', '-S', str(Path(resume.__file__).resolve()),
                              '--bundle', str(self.bundle), '--root', str(self.root), '--key', KEY,
                              '--lease-fd', str(self.lease.fileno())], pass_fds=(self.lease.fileno(),),
                             capture_output=True, timeout=12)
        self.assertEqual((run.returncode, run.stderr), (2, b''))
        self.assertEqual(json.loads(run.stdout), dict(status='held', stage='bundle'))


class PairInstallation(unittest.TestCase):
    def test_helpers_must_match_at_point_of_use(self):
        replies = ['0']
        for package, digest in resume.APKS.items():
            path = '/data/app/~~Ab=/'+package+'-Ab_Q==/base.apk'
            replies.extend(['package:'+path, digest+'  '+path])
        replies.extend(['instrumentation:'+resume.HELPER+
             '.test/androidx.test.runner.AndroidJUnitRunner (target='+resume.HELPER+')', '0'])
        with patch('workbench.blind.device.adb', side_effect=replies):
            resume.require_assistants('fixture')
        for i in range(len(replies)):
            broken = replies.copy()
            broken[i] = 'unverified'
            with patch('workbench.blind.device.adb', side_effect=broken), self.assertRaises(ValueError):
                resume.require_assistants('fixture')
