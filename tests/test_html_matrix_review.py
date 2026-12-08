import copy
import json
from pathlib import Path
import tempfile
import unittest
import subprocess
import sys
from unittest.mock import patch

import test_html_review as host
from workbench.business_html import render
from workbench.rules import run_rules
from workbench.cli import execute, parser


class MatrixReview(unittest.TestCase):
    run_cli = host.HTMLReviewTests.run_cli

    def test_capture_interrupt_preserves_observed_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve(); rules = root/'rules.json'
            rules.write_text(json.dumps({'rules': [dict(id=n, name=n, timeout=0,
                steps=[{'expect': {'text': text}}]) for n,text in [('pass','Home'),('fail','Missing')]]}))
            class ScreenshotInterrupt(host.HostDevice):
                def screenshot(self):
                    raise KeyboardInterrupt()
            code, _, data, html = self.run_cli(root, '--rules', str(rules), factory=ScreenshotInterrupt)
            self.assertEqual(code, 2)
            self.assertEqual([r['status'] for r in data['validation']['coverage']], ['passed', 'failed'])
            self.assertEqual(len(data['issues']), 1)
            self.assertIn('1/2 (50.0%)', html)
            self.assertIn('KeyboardInterrupt', str(data['errors']))
            for error in (RuntimeError('capture error'),):
                with patch('workbench.cli.Evidence.__call__', side_effect=error):
                    code, _, ordinary, text = self.run_cli(root, '--rules', str(rules))
                self.assertEqual(code, 1)
                self.assertIn('1/2 (50.0%)', text)
                self.assertEqual(len(ordinary['issues']), 1)
            class CleanupError(host.HostDevice):
                def __exit__(self, *args):
                    raise RuntimeError('cleanup failed')
            with patch('workbench.cli.Evidence.__call__', side_effect=KeyboardInterrupt):
                code, _, both, _ = self.run_cli(root, '--rules', str(rules), factory=CleanupError)
            self.assertEqual(code, 2)
            self.assertEqual(both['errors'], ['KeyboardInterrupt', 'cleanup failed'])
            self.assertEqual(len(both['issues']), 1)

    def test_navigation_display_name_and_timeout_matrix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            _, first, _, _=self.run_cli(root)
            original=json.loads((first/'suggested-rules.json').read_text())['rules'][0]
            for renamed in (False, True):
                for explicit in (False, True):
                    with self.subTest(renamed=renamed, explicit=explicit):
                        rule=copy.deepcopy(original)
                        if renamed: rule['name']='A readable display name'
                        if explicit: rule['timeout']=5
                        path=root/'rules.json';path.write_text(json.dumps({'rules':[rule]}))
                        code, _, data, html=self.run_cli(root,'--rules',str(path),'--repeats','2')
                        self.assertEqual(code,0)
                        self.assertIn('无可判定用例',html)
                        self.assertIn('导航尝试 2',render(data))

    def test_conflicting_or_invalid_binding_is_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve(); _,first,_,_=self.run_cli(root)
            _,_,data,_=self.run_cli(root,'--rules',str(first/'suggested-rules.json'),'--repeats','2')
            rid=next(iter(data['rule_hashes']))
            for bad in ('', 'x', '0'*63, 'G'*64):
                with self.subTest(hash=bad):
                    changed=copy.deepcopy(data)
                    changed['rule_hashes'][rid]=bad
                    changed['rule_classifications'][rid].update(rule_hash=bad,kind='business')
                    self.assertIn('classification_unverified',render(changed))
                    self.assertIn('无可判定用例',render(changed))
            changed=copy.deepcopy(data)
            changed['validation']['coverage'][0]['assertion_kind']='business'
            self.assertIn('classification_unverified',render(changed))
            self.assertIn('类型待定尝试',render(changed))
            for binding in (None, '1'*64):
                changed=copy.deepcopy(data)
                changed['validation']['coverage'][0]['rule_hash']=binding
                self.assertIn('classification_unverified',render(changed))

    def test_interrupted_repeats_actual_and_plan_separate(self):
        class Device(host.HostDevice):
            metadata={'version': 'synthetic-v1'}
            count=0
            def restart(self):
                self.count+=1
                if self.count==2: raise KeyboardInterrupt()
                super().restart()
        retained=[]
        rule=dict(id='failure',name='failure',timeout=0,steps=[{'expect':{'text':'Missing'}}])
        with self.assertRaises(KeyboardInterrupt):
            run_rules(Device('demo.reader'),'demo.reader',[rule],repeats=3,progress=lambda r:retained.append(copy.deepcopy(r)))
        last=retained[-1]
        self.assertEqual(len(last['coverage'][0]['attempts']),2)
        self.assertEqual(last['issues'][0]['attempts'],2)
        self.assertEqual(last['issues'][0]['planned_attempts'],3)
        self.assertEqual(last['issues'][0]['failures'],1)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve(); path=root/'rules.json'
            path.write_text(json.dumps({'rules':[rule]}))
            with patch.object(host.HostDevice, 'metadata', {'version': 'synthetic-v1'}):
                _, old, baseline, _=self.run_cli(root,'--rules',str(path))
            args=parser().parse_args(['retest','--report',str(old/'report.json'),'--issue',baseline['issues'][0]['id'],
                '--rules',str(path),'--repeats','3','--html-report','--output',str(root)])
            code, current=execute(args,device_factory=Device)
            self.assertEqual(code,2)
            comparison=root/'comparison'
            completed=subprocess.run([sys.executable,'-m','workbench','compare','--baseline',str(old/'report.json'),
                '--current',str(current/'report.json'),'--output',str(comparison)],capture_output=True,text=True)
            self.assertEqual(completed.returncode,2)
            self.assertTrue((comparison/'comparison.json').is_file(), completed.stdout+completed.stderr)
            result=json.loads((comparison/'comparison.json').read_text())
            self.assertEqual(result['counts'],dict(total=2,valid=1,failures=1))
            self.assertNotIn('问题汇总次数与逐次证据矛盾',result['reasons'])
            self.assertEqual(result['outcome'],'reproduced')
