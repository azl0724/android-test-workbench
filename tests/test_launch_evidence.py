"""Synthetic binding and tamper checks for one rejected instrumented session."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from workbench.clone import launch_evidence as proof
from workbench.blind.common import canonical, sha
from workbench.blind.engine import blank


class RejectedSession(unittest.TestCase):
    def setUp(self):
        if os.name != 'posix':
            self.skipTest('Requires POSIX metadata')
        self.root = root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.key = key = 'ex-'+'a'*16
        self.folder = folder = root/'clone-v1'/key
        folder.mkdir(parents=True)
        (root/'device.lock').touch()
        self.enterContext(patch.object(proof, 'STORE', root))
        self.log = root/('e'*32+'.log')
        sid = '1'*32
        self.log.write_bytes(('Welcome to Appium\n[Appium] Requiring driver at ./index.js\n'
                              'ATW_CAPTURE_DRIVER_8_7_3_READY_V1\nAppium REST http interface listener started\n'
                              '--> POST /session -\nNew driver session created successfully, session '+sid+
                              '\n<-- POST /session 200 -\n--> DELETE /session/'+sid+' -\nRemoving session '+
                              sid+' from session list\n<-- DELETE /session/'+sid+' 200 -\n').encode()+proof.ABORT)
        sub = dict(profile='explore', origin='console', capture_mode='paired-v1',
                   status='queued', revision=proof.SOURCE, commit=proof.SOURCE,
                   id=key, key=key, queued=1, package='org.example.target', build='test',
                   manifest={}, operator_sha256='a'*64)
        (folder/'submission.json').write_bytes(canonical(sub))
        self.task = dict(sub, status='blocked', worker_exit=1, exit_code=2, cleanup='unknown',
                         restored=True, started='2026-01-01', ended='2026-01-03',
                         submission_sha256=sha(canonical(sub)), device_key='b'*64, target={})
        (folder/'task.json').write_bytes(canonical(self.task))
        (folder/'run.json').write_bytes(canonical(dict(blank(), phase='失败', error='RemoteError')))
        (folder/'session.private.json').write_bytes(canonical(dict(creating='2026-01-02')))
        self.path = root/'paired-abort-v1.json'
        self.pin = self.enterContext(patch.object(proof, 'APPROVED', ''))
        self.bind()

    def bind(self):
        self.files = {p.name:sha(p.read_bytes()) for p in self.folder.iterdir()}
        lock = proof._identity(self.root/'device.lock')
        data = self.log.read_bytes()
        raw = canonical(dict(schema=1, key=self.key, root=proof._identity(self.root, directory=True),
             lock=lock, files=self.files, observations=[0,0,0,0,None,0,2,2], scoped_instrumentation_absent=True,
             handoff=dict(phase='console', explore_only=True, capture_mode='paired-v1', inode=lock,
                          log=self.log.name), driver_log=proof._identity(self.log)+[len(data),sha(data)]))
        self.path.write_bytes(raw)
        self.path.chmod(0o600)
        proof.APPROVED = sha(raw)

    def test_review_covers_exact_bytes_without_rewriting_them(self):
        self.assertTrue(proof.confirmed_abort(self.folder))
        data = self.log.read_bytes()
        self.assertEqual(proof.reviewed_abort(self.root, self.log, data), data[:-len(proof.ABORT)])
        self.assertIsNone(proof.reviewed_abort(self.root, self.root/'another', b''))
        self.assertEqual(self.log.read_bytes(), data)
        self.path.chmod(0o644)
        self.assertFalse(proof.confirmed_abort(self.folder))
        self.path.chmod(0o600)
        self.path.write_bytes(self.path.read_bytes()+b' ')
        self.assertFalse(proof.confirmed_abort(self.folder))

    def test_never_absolve_a_start_or_ambiguous_session(self):
        for change in (dict(actions=1), dict(sessions=[{}]), dict(events=[{}]), dict(frames=[{}])):
            (self.folder/'run.json').write_bytes(canonical(dict(blank(), phase='失败', error='RemoteError', **change)))
            self.bind()
            self.assertFalse(proof.confirmed_abort(self.folder))
        (self.folder/'run.json').write_bytes(canonical(dict(blank(), phase='失败', error='RemoteError')))
        (self.folder/'actions.json').write_bytes(b'[]')
        self.bind()
        self.assertFalse(proof.confirmed_abort(self.folder))

    def test_no_reuse_for_a_new_log_or_second_creation(self):
        original = self.log.read_bytes()
        self.log.write_bytes(original+proof.ABORT)
        self.assertFalse(proof.confirmed_abort(self.folder))
        self.bind()
        self.assertFalse(proof.confirmed_abort(self.folder))
        self.log.write_bytes(original.replace(b'POST /session 500',b'POST /session 200'))
        self.bind()
        self.assertFalse(proof.confirmed_abort(self.folder))

    def test_continuation_needs_original_receipt_and_confirmed_cleanup(self):
        store = self.root/'.unlaunched-v1'
        folder = store/self.key
        folder.mkdir(parents=True)
        self.assertFalse(proof.confirmed_abort(self.folder))
        job = dict(self.task, started='2026-01-04', ended='2026-01-05', cleanup='confirmed')
        claim = store/(self.key+'.claim.json')
        claim.write_bytes(canonical(dict(schema=1, key=self.key, started=job['started'], bundle_sha256=proof.BUNDLE,
            original_task_sha256=self.files['task.json'], submission_sha256=self.files['submission.json'],
            original_files_sha256=sha(canonical(self.files)))))
        (folder/'task.json').write_bytes(canonical(job))
        (folder/'submission.json').write_bytes((self.folder/'submission.json').read_bytes())
        (folder/'run.json').write_bytes(canonical(dict(sessions=[dict(cleanup='confirmed')])))
        marker = folder/'session.private.json'
        marker.write_bytes(canonical(dict(closed=True, at='2026-01-05')))
        self.assertTrue(proof.confirmed_abort(self.folder))
        marker.write_bytes(canonical(dict(creating='2026-01-04')))
        self.assertFalse(proof.confirmed_abort(self.folder))

    def test_loader_inside_both_requests_and_retired_generation(self):
        load = b'[Appium] Requiring driver at ./index.js\n'
        post = b'--> POST /session -\n'
        data = self.log.read_bytes().replace(post, post+load)
        self.log.write_bytes(data)
        self.bind()
        self.assertTrue(proof.confirmed_abort(self.folder))
        self.assertEqual(proof.reviewed_abort(self.root, self.log, data),
                         data[:data.rindex(post)]+load)
        snap = proof._proof()
        old = snap['handoff']
        old.update(scope='A', original='test', alias='x', driver=[1], console=[2])
        self.path.write_bytes(canonical(snap))
        proof.APPROVED = sha(canonical(snap))
        fresh = dict(old, log='f'*32+'.log', driver=[3], console=[4])
        (self.root/'handoff.json').write_bytes(canonical(fresh))
        (self.root/fresh['log']).write_bytes(b'ATW_CAPTURE_DRIVER_8_7_3_READY_V1\n')
        with self.assertRaises(ValueError):
            proof.fresh_handoff(self.folder)
        retired = canonical(dict(old, phase='restored'))
        (self.root/('handoff-restored-'+sha(retired)+'.json')).write_bytes(retired)
        self.assertTrue(proof.fresh_handoff(self.folder))
        self.log.write_bytes(data.replace(load, b'[Appium] Requiring driver at ./changed/index.js\n', 1))
        self.bind()
        self.assertFalse(proof.confirmed_abort(self.folder))
