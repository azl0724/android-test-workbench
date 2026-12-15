"""Offline end-to-end queue tests. No network, installed apps or raw samples."""
import xml.etree.ElementTree as ET
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from contextlib import ExitStack

from workbench.blind.common import put, read, sha
from workbench.clone import queue, report, verify
from test_clone_port import FakePhone, identify, HOST, widget


class TestQueue(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        (self.root/'device.lock').touch()
        self.ref = self.root/'exploration'/'aaaaaaaaaaaaaaaa'
        self.ref.mkdir(parents=True)
        put(self.ref/'run.json',dict(source='offline'))
        self.target = dict(package=HOST)
        put(self.ref/'task.json',dict(status='completed',device_key=sha(b'synthetic'),target=self.target))
        stack.enter_context(patch.dict(report.BASE['sha256'],{'run.json':sha((self.ref/'run.json').read_bytes())}))
        self.phones, self.live = [], []
        self.fault = ''
        self.target_fixture = True

        def start(folder, guard):
            phone = FakePhone(folder, 'offline-' + str(len(self.phones)))
            phone.fault = self.fault
            self.phones.append(phone)
            def connect(target):
                self.assertEqual(target, self.target)
                self.assertEqual(self.live, [])
                self.live.append(phone)
                return phone.details
            phone.connect = connect
            return phone

        def close(folder):
            self.assertEqual(self.live.pop().folder,folder)
            return 'confirmed'

        first = FakePhone(self.root)
        view = first.observe()[0]
        add = next(e for e in view.choices if e['label']=='添加克隆')
        ids = report.BASE['verified']+['F0007']+[f'F9{i:03}' for i in range(25)]
        rows = []
        for i,fid in enumerate(ids):
            e = add if not i else dict(add,key='fake'+str(i))
            rows.append(dict(id=fid,entry=e,path=[dict(entry=e)],reason='',
                             **{'from':view.state if not i else 's'+str(i)}))
        self.rows = rows
        stack.enter_context(patch.object(queue.baseline,'load',return_value=rows))
        stack.enter_context(patch.object(queue.baseline,'uncovered',return_value=[]))
        stack.enter_context(patch.object(queue,'identify', return_value=('synthetic',self.target)))
        stack.enter_context(patch('workbench.clone.port.identify',identify))
        stack.enter_context(patch.object(queue,'Phone',start))
        stack.enter_context(patch.object(queue,'release',close))
        self.q = self.root/'clone-v1'/'one'
        queue.enqueue(self.root,'one')

    def test_two_sessions_preserve_eleven_steps_no_synthetic_coverage_credit(self):
        t = queue.work(self.root)
        self.assertEqual(len(self.phones), 2, t)
        self.assertEqual(self.live,[])
        self.assertEqual(t['exit_code'],2)  # only one historical F matched this fixture
        self.assertNotIn('error', t)
        self.assertTrue(t['restored'])
        self.assertEqual(t['cleanup'],'confirmed')
        payload = report.verify_exports(self.q)
        self.assertEqual(payload['coverage']['baseline_executed'],1)
        self.assertEqual(payload['coverage']['baseline_verified'],1)
        self.assertEqual(payload['coverage']['failed'],0)
        self.assertEqual(payload['coverage']['baseline_known'],32)
        chain = payload['cases'][:11]
        self.assertTrue(all(r['status']=='verified' for r in chain))
        self.assertEqual(len({p.token for p in self.phones}),2)
        self.assertEqual(verify.main(self.q),2)
        from workbench.clone.audit import verify_queue
        verify_queue(self.q,payload)
        frames = read(self.q / 'frames.json')
        orphan = self.q/'frame-99000.xml'
        orphan.write_bytes(b'<hierarchy/>')
        with self.assertRaises(RuntimeError):
            verify_queue(self.q,payload)
        orphan.unlink()
        frames[0]['session'] = frames[-1]['session']
        put(self.q/'frames.json',frames)
        with self.assertRaises(RuntimeError):
            verify_queue(self.q,payload)
        self.assertEqual(queue.enqueue(self.root,'one'),t)
        with self.assertRaises(RuntimeError):
            queue.work(self.root)
        self.assertEqual(len(self.phones),2)

    def test_full_synthetic_gate_uses_eight_actual_matching_controls(self):
        # These seven extra navigation branches exist only in the mock. No
        # lowering of thresholds or reuse of historical results is permitted.
        original = FakePhone.source
        def source(phone):
            if phone.screen.startswith('help-'):
                tree = ET.Element('hierarchy')
                widget(tree,'title',phone.screen)
                return ET.tostring(tree,encoding='unicode')
            raw = original(phone)
            if phone.screen != 'home':
                return raw
            tree = ET.fromstring(raw)
            for i in range(7):
                widget(tree[0],f'help-{i}','帮助','Button')
            return ET.tostring(tree,encoding='unicode')
        def operate(phone, op, current):
            if op == 'back':
                self.assertTrue(phone.screen.startswith('help-'))
                phone.screen = 'home'
            else:
                self.assertEqual(phone.screen,'home')
                phone.screen = op['selector']['attrs']['resource-id'].split('/')[-1]
        with patch.object(FakePhone,'source',source), patch.object(FakePhone,'operate',operate,create=True):
            view = FakePhone(self.root).observe()[0]
            self.assertEqual(len(view.choices),8)
            for row, choice in zip(self.rows, view.choices):
                row.update(entry=choice, path=[dict(entry=choice)], **{'from': view.state})
            t = queue.work(self.root)
        self.assertEqual(t['exit_code'],0,t)
        self.assertEqual(verify.main(self.q),0)
        payload = report.verify_exports(self.q)
        self.assertEqual(payload['coverage']['baseline_executed'],8)
        self.assertEqual(payload['coverage']['baseline_verified'],8)
        self.assertEqual(len(self.phones),2)
        # Stop proof is a non-endpoint frame. Losing it invalidates acceptance.
        index = read(self.q/'frames.json')
        stop = next(f for f in index if '已停止' in (self.q/(f['name']+'.xml')).read_text())
        (self.q/(stop['name']+'.png')).unlink()
        self.assertEqual(verify.main(self.q),2)

    def test_b01_lease_prevents_touch(self):
        with queue.exclusive(self.root/'device.lock'):
            with self.assertRaises(BlockingIOError):
                queue.work(self.root)
        self.assertEqual(self.phones,[])
        self.assertEqual(read(self.q/'task.json')['status'],'queued')

    def test_prior_uncertainty_does_not_retry(self):
        self.fault='wrong_name'
        t = queue.work(self.root)
        self.assertEqual(len(self.phones),1)
        self.assertFalse(t['restored'])
        self.assertEqual(t['exit_code'],2)
        queue.enqueue(self.root,'two')
        with self.assertRaises(RuntimeError):
            queue.work(self.root)
        self.assertEqual(len(self.phones),1)
        self.assertEqual(self.phones[0].log.count(('create','click')),1)

    def test_preexisting_query_never_cleared(self):
        original = FakePhone.__init__
        def with_query(phone,*a,**kw):
            original(phone,*a,**kw)
            phone.query = 'ATW Probe'
        with patch.object(FakePhone,'__init__',with_query):
            self.assertEqual(queue.work(self.root)['exit_code'],2)
        self.assertEqual(self.phones[0].query,'ATW Probe')
        self.assertNotIn(('search','clear'),self.phones[0].log)

    def test_lease_and_fifo_one_job_only(self):
        queue.enqueue(self.root,'two')
        self.fault='permission'
        t = queue.work(self.root)
        self.assertEqual(t['key'],'one')
        self.assertEqual(t['exit_code'],2)
        self.assertNotIn('error',t)
        self.assertEqual(len(self.phones),1)
        self.assertEqual(read(self.q.parent/'two'/'task.json')['status'],'queued')
        self.assertTrue((self.q/'report.html').is_file())

    def test_device_change_prevents_session(self):
        with patch.object(queue,'identify',return_value=('different',self.target)):
            result = queue.work(self.root)
        self.assertEqual(result['exit_code'],2)
        self.assertEqual(self.phones,[])

    def test_unknown_release_prevents_replay(self):
        with patch.object(queue,'release',return_value='unknown'):
            result = queue.work(self.root)
        self.assertEqual(len(self.phones),1)
        self.assertEqual(result['cleanup'],'unknown')
        self.assertEqual(result['exit_code'],2)
