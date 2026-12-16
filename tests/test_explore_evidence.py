"""Synthetic local traces only. No driver, device, existing runs or model."""
import base64
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from workbench.blind.common import manifest, put, read, sha
from workbench.blind.engine import Engine, blank, seal
from workbench.blind.report import HEADER, report
from workbench.blind.screen import navigation_view
from workbench.blind.verify import verify

PKG = 'org.example.preview'
TARGET = dict(package=PKG, app_version='1', model='synthetic')
PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=')


class Fixture:
    def __init__(self, labels, receipts):
        self.labels, self.receipts = labels, receipts
        self.page = 0

    def observe(self, launching=False):
        xml = (f'<hierarchy><node package="{PKG}" class="Button" clickable="true" '
               f'enabled="true" text="{self.labels[self.page]}"/></hierarchy>')
        return navigation_view(xml, PKG, PKG), xml.encode(), PNG, PKG

    def operate(self, operation, current):
        kind = operation if isinstance(operation, str) else operation['kind']
        self.receipts.append(dict(action=kind, sent_at='fixture', ended_at='fixture', acknowledged=True))
        self.page = 0 if kind == 'launch' else self.page + 1


class Evidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / ('ex-' + '1'*16)
        self.folder.mkdir()

    def build(self, labels=('菜单', '帮助', '支付'), second=None, result=('completed', 0)):
        root = self.folder
        config = manifest()
        self.task = dict(id=root.name, key=root.name, origin='console', profile='explore',
                         package=PKG, queued=10, status='queued', exit_code=2, retest_of=None,
                         manifest=config, revision='checkout', commit='checkout',
                         build=config['build'], operator_sha256='0'*64)
        put(root/'submission.json', self.task)
        self.task.update(target=TARGET, status=result[0], exit_code=result[1], worker_exit=0,
                         cleanup='confirmed', submission_sha256=sha((root/'submission.json').read_bytes()))
        run = self.run_data = blank()
        receipts = []
        Engine(root, run, Fixture(labels, receipts), lambda: None).discover()
        run['sessions'].append(dict(phase='自主探索', alias='one', cleanup='confirmed'))
        plan = seal(root, run, TARGET)
        if any(c['runnable'] for c in plan['cases']):
            Engine(root, run, Fixture(second or labels, receipts), lambda: None).replay(plan)
            run['sessions'].append(dict(phase='独立复测', alias='two', cleanup='confirmed'))
        run['phase'] = '完成'
        put(root/'session.private.json', dict(closed=True))
        put(root/'actions.json', receipts)
        put(root/'inputs.json', dict(modules=['workbench.blind.engine'], opened=[],
                                    flow_files=[], target_rules=[], denied=[]))
        self.export(run)
        return verify(root)

    def export(self, run):
        put(self.folder/'run.json', run)
        report(self.folder, self.task, run)
        put(self.folder/'task.json', self.task)

    def test_outputs_link_navigation_only_and_explain_the_gap(self):
        summary = self.build()
        self.assertTrue(summary['minimum_met'])
        self.assertEqual((summary['passed'], summary['uncovered']), (2, 1))
        data = read(self.folder/'cases.json')
        self.assertEqual(data['cases'], read(self.folder/'frozen.json')['cases'])
        with ZipFile(self.folder/'features.xlsx') as archive:
            doc = ET.fromstring(archive.read('xl/worksheets/sheet1.xml'))
        rows = [[v.text or '' for v in r.findall('.//{*}t')] for r in doc.findall('.//{*}row')]
        self.assertEqual(rows[0], HEADER)
        self.assertEqual([r[0] for r in rows[1:]], list(data['results']))
        self.assertEqual(rows[2][5], '启动 → 菜单 → 帮助')
        self.assertEqual(rows[2][8:10], ['业务未验证', '导航一致'])
        self.assertEqual(data['results']['F0002']['status'], 'matched')
        self.assertEqual(data['results']['F0002']['business'], 'unverified')
        self.assertTrue(rows[3][-1])
        self.assertEqual(rows[3][-1], data['results']['F0003']['reason'])
        html = (self.folder/'report.html').read_text()
        for value in ('导航一致 2', '业务未验证', 'F0001', 'F0002', 'F0003', rows[3][-1]):
            self.assertIn(value, html)
        self.assertNotIn('已验证', html)

    def test_no_runnable_case_does_not_require_second_session(self):
        summary = self.build(labels=('发送',), result=('insufficient', 2))
        self.assertEqual((summary['passed'], summary['uncovered']), (0, 1))
        self.assertFalse(summary['minimum_met'])

    def test_changed_page_is_a_navigation_difference(self):
        summary = self.build(second=('菜单', '帮助', '发送'), result=('failed', 1))
        self.assertFalse(summary['minimum_met'])
        self.assertEqual(summary['failed'], 1)
        self.assertEqual(read(self.folder/'cases.json')['results']['F0002']['status'], 'different')

    def test_recomputed_hashes_do_not_replace_assertions(self):
        self.build()
        for field in ('duplicate_session', 'cleanup', 'proof', 'after', 'actual', 'no_replay'):
            with self.subTest(field=field):
                run = deepcopy(self.run_data)
                row = run['entries'][0]
                if field == 'duplicate_session':
                    run['sessions'][1]['alias'] = 'one'
                elif field == 'cleanup':
                    run['sessions'][0]['cleanup'] = 'unknown'
                elif field == 'proof':
                    row['replay']['proof'] = row['proof']
                elif field == 'after':
                    run['events'][-1]['after'] = run['events'][1]['after']
                elif field == 'actual':
                    row['replay']['actual'] = row['from']
                else:
                    del row['replay']
                self.export(run)
                with self.assertRaises(RuntimeError):
                    verify(self.folder)

    def test_report_must_reproduce_even_if_digest_replaced(self):
        self.build()
        path = self.folder/'report.html'
        path.write_text(path.read_text().replace('业务未验证', '业务通过'))
        self.task['artifacts']['report.html'] = sha(path.read_bytes())
        put(self.folder/'task.json', self.task)
        with self.assertRaises(RuntimeError):
            verify(self.folder)

    def test_mismatched_package_or_unacknowledged_action_is_rejected(self):
        self.build()
        task = dict(self.task, package='org.other.app')
        put(self.folder/'task.json', task)
        with self.assertRaises(RuntimeError):
            verify(self.folder)
        put(self.folder/'task.json', self.task)
        receipts = read(self.folder/'actions.json')
        receipts[-1]['acknowledged'] = False
        put(self.folder/'actions.json', receipts)
        with self.assertRaises(RuntimeError):
            verify(self.folder)
