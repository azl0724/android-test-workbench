import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import test_html_review as host
from workbench.business_html import render
from workbench.report import write_report
from workbench.cli import parser, execute


class PersistenceReview(unittest.TestCase):
    run_cli = host.HTMLReviewTests.run_cli

    def test_explicit_default_timeout_and_default_report_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _, first, _, _ = self.run_cli(root)
            rule = json.loads((first / 'suggested-rules.json').read_text())['rules'][0]
            hashes = []
            for explicit in (False, True):
                with self.subTest(explicit=explicit):
                    spec = copy.deepcopy(rule)
                    if explicit:
                        spec['timeout'] = 5
                    rules = root / 'rules.json'
                    rules.write_text(json.dumps({'rules': [spec]}))
                    code, _, data, html = self.run_cli(root, '--rules', str(rules), '--repeats', '2')
                    self.assertEqual(code, 0)
                    hashes.append(data['rule_hashes'][rule['id']])
                    self.assertIn('无可判定用例', html)
                    self.assertIn('导航尝试 2', html)
                    folder = root / ('rebuild-' + str(explicit)); folder.mkdir()
                    write_report(folder, data, html_report=True)
                    rebuilt = (folder / 'report.html').read_text()
                    self.assertIn('无可判定用例', rebuilt)
                    self.assertIn('导航尝试 2', rebuilt)
            self.assertNotEqual(hashes[0], hashes[1])

    def test_default_rebuild_without_current_suggestions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            _, first, _, _ = self.run_cli(root)
            # Simulate a later exploration reaching no new pages; replay still really executes.
            with patch('workbench.cli.explore', return_value=dict(pages=[], coverage=[], issues=[])):
                code, _, data, html = self.run_cli(root, '--rules', str(first/'suggested-rules.json'), '--repeats', '2')
            self.assertEqual(code, 0)
            self.assertIn('导航尝试 2', html)
            folder = root / 'rebuilt'; folder.mkdir()
            write_report(folder, data, html_report=True)
            self.assertIn('无可判定用例', (folder/'report.html').read_text())
            self.assertIn('导航尝试 2', (folder/'report.html').read_text())
            self.assertEqual(html, (folder/'report.html').read_text())
            legacy = copy.deepcopy(data)
            legacy.pop('rule_classifications')
            pending = render(legacy)
            self.assertIn('无可判定用例', pending)
            self.assertIn('classification_unverified', pending)
            self.assertIn('类型待定尝试', pending)
            self.assertEqual(len(legacy['validation']['coverage'][0]['attempts']), 2)

    def test_interrupt_preserves_first_failed_rule(self):
        class InterruptedDevice(host.HostDevice):
            restarts = 0
            def restart(self):
                self.restarts += 1
                if self.restarts == 2:
                    raise KeyboardInterrupt()
                super().restart()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            rules = root/'rules.json'
            rules.write_text(json.dumps({'rules': [dict(id=rid, name=rid, timeout=0,
                steps=[{'expect': {'text': 'Missing'}}]) for rid in ['first', 'second', 'third']]}))
            with patch('workbench.cli.explore', return_value=dict(pages=[], coverage=[], issues=[])):
                code, _, data, html = self.run_cli(root, '--rules', str(rules), factory=InterruptedDevice)
            self.assertEqual(code, 2)
            self.assertTrue(any(r['rule_id']=='first' and r['status']=='failed' for r in data['validation']['coverage']))
            self.assertIn('失败 1', html)
            self.assertTrue(data['issues'])
            self.assertNotIn('未执行用例 3', html)
            self.assertIn('未知用例', html)
            self.assertIn('失败 1', render(data))
            self.assertEqual([r['status'] for r in data['validation']['coverage']], ['failed', 'unknown'])
            self.assertIn('execution_extent_unknown', html)
            self.assertIn('未执行尝试 0', html)
            with patch('workbench.cli.explore', return_value=dict(pages=[], coverage=[], issues=[])):
                healthy_code, _, healthy, healthy_html = self.run_cli(root, '--rules', str(rules))
            self.assertEqual(healthy_code, 1)
            self.assertEqual(len(healthy['validation']['coverage']), 3)
            self.assertIn('失败 3', healthy_html)

    def test_unclassified_legacy_success_is_not_business_pass(self):
        data = dict(schema=1, validation={'coverage': [dict(rule_id='old', status='passed',
                     attempts=[{'status': 'passed'}])]}, exploration={}, errors=[])
        before = copy.deepcopy(data)
        self.assertIn('无可判定用例', render(data))
        self.assertIn('classification_unverified', render(data))
        self.assertEqual(data, before)

    def test_formal_retest_persists_handwritten_business_classification(self):
        class FixedDevice(host.HostDevice):
            def source(self):
                return '<node package="demo.reader" text="Saved"/>'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            rules = root/'manual.json'
            rules.write_text(json.dumps({'rules': [dict(id='nav-manual', name='Saved assertion', timeout=0,
                                                        steps=[{'expect': {'text': 'Saved'}}])]}))
            _, baseline, data, _ = self.run_cli(root, '--rules', str(rules))
            args = parser().parse_args(['retest', '--report', str(baseline/'report.json'),
                '--issue', data['issues'][0]['id'], '--rules', str(rules), '--output', str(root), '--html-report'])
            code, folder = execute(args, device_factory=FixedDevice)
            self.assertEqual(code, 0)
            data = json.loads((folder/'report.json').read_text())
            self.assertEqual(data['rule_classifications']['nav-manual']['kind'], 'business')
            self.assertIn('1/1 (100.0%)', render(data))
            self.assertIn('导航尝试 0', (folder/'report.html').read_text())
