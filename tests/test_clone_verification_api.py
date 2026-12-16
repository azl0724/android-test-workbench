"""Offline verification of the same queue evidence through both public entry points."""
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import test_clone_counterexamples
import test_clone_queue
from test_clone_port import FakePhone, widget
from workbench.blind.common import put, read, sha
from workbench.clone import queue, verify


class VerificationAPI(unittest.TestCase):
    def make_queue(self):
        fixture = test_clone_queue.TestQueue()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        original = FakePhone.source

        def source(phone):
            if phone.screen.startswith('help-'):
                tree = ET.Element('hierarchy')
                widget(tree, 'title', phone.screen)
            elif phone.screen == 'home':
                tree = ET.fromstring(original(phone))
                for i in range(7):
                    widget(tree[0], f'help-{i}', '帮助', 'Button')
            else:
                return original(phone)
            return ET.tostring(tree, encoding='unicode')

        def operate(phone, op, current):
            phone.screen = ('home' if op == 'back' else
                            op['selector']['attrs']['resource-id'].split('/')[-1])

        with patch.object(FakePhone, 'source', source), patch.object(FakePhone, 'operate', operate, create=True):
            view = FakePhone(fixture.root).observe()[0]
            for row, choice in zip(fixture.rows, view.choices):
                row.update(entry=choice, path=[dict(entry=choice)], **{'from': view.state})
            self.assertEqual(queue.work(fixture.root)['exit_code'], 0)
        return fixture.q

    def check_both(self, folder, expected):
        self.assertEqual(verify.verify(folder), expected)
        self.assertEqual(verify.main(folder), expected)

    def test_rehashed_replay_stop_frame(self):
        folder = self.make_queue()
        self.check_both(folder, 0)
        frames = read(folder / 'frames.json')
        replay = read(folder / 'sessions.json')[1]['alias']
        stop = next(frame for frame in frames if frame['session'] == replay and
                    '已停止' in (folder / (frame['name'] + '.xml')).read_text())
        path = folder / (stop['name'] + '.xml')
        path.write_text(path.read_text().replace('已停止', '运行中'))
        stop['xml'] = sha(path.read_bytes())
        put(folder / 'frames.json', frames)
        task = read(folder / 'task.json')
        task['artifacts']['frames.json'] = sha((folder / 'frames.json').read_bytes())
        put(folder / 'task.json', task)
        self.check_both(folder, 2)

    def test_missing_queue_files_do_not_select_standalone_mode(self):
        folder = self.make_queue()
        for name in ('frames.json', 'program.json', 'first/observations.json',
                     'replay/observations.json', 'report.html', 'features.xlsx'):
            with self.subTest(name=name):
                path = folder / name
                hidden = path.rename(folder / 'absent')
                try:
                    self.check_both(folder, 2)
                finally:
                    hidden.rename(path)

    def test_standalone_and_partial_queue_are_distinct(self):
        fixture = test_clone_counterexamples.CloneCounterexamples()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.assertEqual(verify.verify(fixture.folder), 0)
        fixture.evidence['program_sha256'] = '0' * 64
        fixture.check(2)

    def test_public_entry_points_require_finished_task(self):
        folder = self.make_queue()
        path = folder / 'task.json'
        task = read(path)
        self.check_both(folder, 0)
        self.assertEqual(verify._before_finish(folder), 2)
        for key, value in [('status', 'blocked'), ('restored', False), ('cleanup', 'unknown'),
                           ('exit_code', 2), ('exit_code', False), ('phase', 'first'),
                           ('ended', None), ('ended', 'invalid'), ('error', 'TimeoutExpired')]:
            with self.subTest(key=key, value=value):
                put(path, {**task, key: value})
                self.check_both(folder, 2)
        for name in task['artifacts']:
            with self.subTest(artifact=name):
                put(path, dict(task, artifacts={**task['artifacts'], name: '0' * 64}))
                self.check_both(folder, 2)
        running = dict(task, status='running', exit_code=2)
        del running['ended'], running['artifacts']
        put(path, running)
        self.check_both(folder, 2)
        self.assertEqual(verify._before_finish(folder), 0)
        put(path, dict(running, cleanup='unknown'))
        self.assertEqual(verify._before_finish(folder), 2)

    def test_invalid_task_or_inventory(self):
        folder = self.make_queue()
        for name in ('task.json', 'uncovered.json'):
            with self.subTest(name=name):
                path = folder / name
                original = path.read_bytes()
                put(path, b'not JSON')
                self.check_both(folder, 2)
                put(path, original)
        for items in ({}, [None], [{'id': 'L10'}], [{'id': 'F0007'}] * 2):
            with self.subTest(items=items):
                put(folder / 'uncovered.json', items)
                self.check_both(folder, 2)

    def test_real_ids_require_full_inventory_and_per_id_classification(self):
        from workbench.clone import report
        registry = read(queue.HERE.parent / 'experience' / 'index.json')
        known = set(registry)
        gaps = [dict(id=fid, depth=row[2], category=row[4], counterexamples=['test'],
                     shape={'text': True, 'content-desc': False, 'resource-id': True,
                            'child_label': False, 'source_count': 1})
                for fid, row in registry.items() if row[4] != 'verified']
        with self.assertRaises(RuntimeError):
            verify._uncovered([], known, report.BASE)
        verify._uncovered(gaps, known, report.BASE)
        gaps[0]['category'], gaps[1]['category'] = gaps[1]['category'], gaps[0]['category']
        with self.assertRaises(RuntimeError):
            verify._uncovered(gaps, known, report.BASE)
