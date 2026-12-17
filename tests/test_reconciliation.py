import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
import subprocess
from unittest.mock import patch
from workbench import console
from workbench.clone import idle_evidence as m, queue

STATUS = (b'[HTTP] --> GET /status\n'
          b'[AppiumDriver@f123] Calling AppiumDriver.getStatus() with args: []\n'
          b'[AppiumDriver@f123] Responding to client with driver.getStatus() result: {"ready":true}\n'
          b'[HTTP] <-- GET /status 200 1.1 ms - 98\n')
EXIT = (b'[Appium] Received SIGTERM - shutting down\n'
        b'[AppiumDriver@f123] There are no active sessions for cleanup\n'
        b'[HTTP] Closing Appium HTTP server\n'
        b'[HTTP] Appium HTTP server has been successfully closed after 3ms\n')


@unittest.skipUnless(Path('/usr/bin/openssl').is_file(), 'system OpenSSL required')
class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Temporary test signer only. No real account, operator or device key.
        cls.signer = subprocess.check_output(['/usr/bin/openssl', 'genrsa', '3072'],
                                             stderr=subprocess.DEVNULL)
        cls.public = subprocess.check_output(['/usr/bin/openssl', 'rsa', '-pubout'],
                                            input=cls.signer, stderr=subprocess.DEVNULL)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        workspace = root/'workspace'
        store = root/'store'
        self.enterContext(patch.object(m, '_STORE', store))
        self.old = workspace/'clone-v1'/('ui-'+'c'*16)
        self.audit = store/'reconciled'/self.old.name
        (self.old/'first').mkdir(parents=True)
        self.audit.mkdir(parents=True)
        (workspace/'device.lock').touch()
        self.task = self.old/'task.json'
        self.task.write_text(json.dumps(dict(key=self.old.name, version='0.3.0-preview.11',
            revision='88ffb4c966d4dd74434ba780b6c2637451dfd1b0', profile='paired',
            origin='console', phase='first', status='blocked', exit_code=2, cleanup='unknown',
            restored=False, ended=123)))
        sid='f'*36
        cleanup='b'*36
        (self.audit/'session.private.json').write_text(json.dumps({'closed':True}))
        (self.old/'first/session.private.json').write_text(json.dumps(dict(id=sid)))
        self.driver=store/('a'*32+'.log')
        self.raw=('process start\n--> DELETE /session/'+sid+' HTTP\n--> DELETE /session/'+cleanup+' HTTP\n<-- DELETE /session/'+cleanup+' 200 1 ms\n').encode()
        self.driver.write_bytes(self.raw)
        self.store = store
        lock = (workspace/'device.lock').stat()
        self.state = dict(phase='console', log=self.driver.name, inode=[lock.st_dev,lock.st_ino],
                          alias='synthetic', original='f'*64, driver=[123,'fixture'], scope='e'*64)
        for path in (self.audit/'original-handoff.json', store/'handoff.json'):
            path.write_text(json.dumps(self.state))
        self.report = self.audit/'review.json'
        self.report.write_text(json.dumps(dict(task=hashlib.sha256(self.task.read_bytes()).hexdigest(),
            log=self.driver.name, length=len(self.raw), decision='independently-restored-v1',
            outcome='independent-cleanup-only', previous_delete='unconfirmed', original_session_gone=True,
            original_marker_verified=True, unique_process_restart=True, marker_cleared=True,
            only_test_clone_removed=True, inventory_restored=True, original_untouched=True,
            only_temporary_install_removed=True, cleanup_session=cleanup)))
        self.testfile=self.audit/'test.json'
        self.testfile.write_text('{}')
        self.pin=m._attestation(self.old)[0]
        self.assertFalse(m.reconciled(self.old))
        self.assertEqual(queue.unresolved(workspace), self.old)
        pem = root/'synthetic.pem'
        pem.write_bytes(self.signer)
        payload = ('atw-offline-restore-v1/' + self.pin + '\n').encode('ascii')
        sig = subprocess.check_output(['/usr/bin/openssl','dgst','-sha256','-sign',str(pem)], input=payload)
        pem.unlink()
        self.signature = self.audit.with_suffix('.sig')
        self.signature.write_bytes(sig)
        self.enterContext(patch.object(m,'_REVIEWER_KEY',self.public))

    def test_replay_preserves_old_result(self):
        for i in range(2):
            self.assertTrue(m.reconciled(self.old))
            self.assertEqual(m.reviewed_prefix(self.old,self.driver,self.raw),len(self.raw))
            self.assertEqual('blocked',json.loads(self.task.read_text())['status'])
        other=self.driver.with_name('b'*32+'.log')
        other.write_bytes(self.raw)
        self.assertIsNone(m.reviewed_prefix(self.old,other,self.raw))
        with self.assertRaises(ValueError):
            m.reviewed_prefix(self.old,self.driver,self.raw[:-1])

    def test_original_failure_remains_visible_and_receipt_is_not_disclosed(self):
        before = self.task.read_bytes()
        row = console.snapshot(self.old)
        self.assertTrue(row['reconciled'])
        self.assertEqual((row['status'],row['restored'],row['cleanup']), ('blocked',False,'unknown'))
        self.assertNotIn(self.pin,json.dumps(row))
        self.assertNotIn(self.driver.name,json.dumps(row))
        self.assertEqual(self.task.read_bytes(),before)
        self.signature.unlink()
        self.assertFalse(console.snapshot(self.old)['reconciled'])
        self.assertEqual(queue.unresolved(self.old.parents[1]),self.old)

    def test_original_log_tail(self):
        workspace=self.old.parents[1]
        self.assertIsNone(queue.unresolved(workspace))
        for tail in (b'unrelated\n', b'[HTTP] --> GET /status\n[HTTP] <-- GET /status 500 1 ms - 141\n',
                     b'[Appium] Received SIGTERM - shutting down\n[HTTP] --> GET /status\n',
                     b'--> GET /status 123\n', b'--> POST /session HTTP\n', b'Welcome to Appium\n',
                     b'--> GET /status 123\n<-- GET /status 500 3\n', b'bad'):
            self.driver.write_bytes(self.raw+tail)
            self.assertFalse(m.reconciled(self.old))
            self.assertEqual(queue.unresolved(workspace), self.old)
        self.driver.write_bytes(self.raw+STATUS)
        self.assertTrue(m.reconciled(self.old))
        self.assertIsNone(queue.unresolved(workspace))

    def test_only_complete_requests_and_one_clean_exit(self):
        for good in (b'', STATUS, EXIT, STATUS*2+EXIT):
            self.driver.write_bytes(self.raw + good)
            self.assertTrue(m.reconciled(self.old))
        for bad in (STATUS+EXIT+STATUS, EXIT+EXIT, STATUS+EXIT.replace(b'f123',b'f456'),
                    STATUS.replace(b'true',b'false'), STATUS.replace(b'200',b'500'),
                    STATUS.replace(b'GET',b'POST'), STATUS.replace(b'getStatus()',b'getSession()'),
                    STATUS[:-1], EXIT.splitlines(keepends=True)[0], EXIT+b'unknown\n'):
            self.driver.write_bytes(self.raw + bad)
            self.assertFalse(m.reconciled(self.old))

    def test_independent_close_required_before_any_approval(self):
        self.driver.write_bytes(self.raw.replace(b'200', b'500'))
        with self.assertRaises(ValueError):
            m._attestation(self.old)
        self.driver.write_bytes(self.raw)
        (self.old/'session.private.json').write_bytes(b'{"creating":true}')
        with self.assertRaises(ValueError):
            m._attestation(self.old)
        self.assertEqual(queue.unresolved(self.old.parents[1]), self.old)

    def test_subsequent_handoff_needs_archived_return(self):
        current = self.store/'handoff.json'
        current.write_text(json.dumps(dict(self.state, driver=[321,'fixture'])))
        self.assertFalse(m.reconciled(self.old))
        current.write_text(json.dumps(dict(self.state, log='c'*32+'.log')))
        self.assertFalse(m.reconciled(self.old))
        done = json.dumps(dict(self.state, phase='restored')).encode()
        archive = self.store/('handoff-restored-'+hashlib.sha256(done).hexdigest()+'.json')
        archive.write_bytes(done)
        self.assertTrue(m.reconciled(self.old))
        archive.write_bytes(done+b' ')
        self.assertFalse(m.reconciled(self.old))

    def test_dirty(self):
        for file in (self.driver,self.testfile,self.report,self.task,self.old/'first/session.private.json'):
            data=file.read_bytes()
            file.write_bytes(b' '+data)
            self.assertFalse(m.reconciled(self.old))
            file.write_bytes(data)
            self.assertTrue(m.reconciled(self.old))
        self.driver.write_bytes(self.raw.splitlines(keepends=True)[0])
        self.assertFalse(m.reconciled(self.old))
        with self.assertRaises(ValueError):
            m.reviewed_prefix(self.old, self.driver, self.driver.read_bytes())

    def test_identity(self):
        self.testfile.rename(self.audit/'temp')
        self.testfile.write_text('{}')
        (self.audit/'temp').unlink()
        self.assertFalse(m.reconciled(self.old))

    def test_no_local_override(self):
        self.assertTrue(m.reconciled(self.old))
        raw=self.signature.read_bytes()
        self.signature.write_bytes(raw[:-1]+bytes([raw[-1]^1]))
        self.assertFalse(m.reconciled(self.old))
        self.signature.write_bytes(raw)
        self.signature.unlink()
        self.assertFalse(m.reconciled(self.old))

    def test_link(self):
        (self.audit/'extra').symlink_to(self.testfile)
        self.assertFalse(m.reconciled(self.old))
        (self.audit/'extra').unlink()
        self.assertTrue(m.reconciled(self.old))
        (self.audit.parent/'extra').hardlink_to(self.testfile)
        self.assertFalse(m.reconciled(self.old))
