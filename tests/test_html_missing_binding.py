import copy
import json
from pathlib import Path
import tempfile
import unittest

import test_html_review as host
from test_functional_cli import NoDevice
from workbench.business_html import render, projected_rules
from workbench.report import write_report


class MissingBindingTests(unittest.TestCase):
    run_cli = host.HTMLReviewTests.run_cli

    def test_missing_modern_bindings_never_fall_back_to_legacy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve(); path = root/'rules.json'
            path.write_text(json.dumps({'rules': [dict(id=rid, name=rid, timeout=0,
                steps=[{'expect': {'text': text}}]) for rid,text in [('pass','Home'),('fail','Missing')]]}))
            _, _, data, html = self.run_cli(root, '--rules', str(path))
            self.assertIn('1/2 (50.0%)', html)
            before = copy.deepcopy(data)
            for remove_top in (False, True):
                changed = copy.deepcopy(data)
                del changed['rule_classifications']['pass']
                if remove_top:
                    del changed['rule_hashes']['pass']
                folder = root/str(remove_top); folder.mkdir()
                write_report(folder, json.loads(json.dumps(changed)), html_report=True)
                result = (folder/'report.html').read_text()
                self.assertIn('0/1 (0.0%)', result)
                self.assertIn('classification_unverified', result)
                self.assertEqual(projected_rules(changed)[0]['attempts'], data['validation']['coverage'][0]['attempts'])
                self.assertTrue(changed['issues'])
                changed['validation']['coverage'][0]['attempts'][0]['assertion_kind']='navigation_reachability'
                self.assertIn('0/1 (0.0%)',render(changed))
            self.assertEqual(data, before)
            # A stripped modern envelope still has row-level evidence; it is not legacy.
            stripped=copy.deepcopy(data)
            for field in ('rule_hashes','rule_classifications'):
                stripped.pop(field)
            stripped['validation'].pop('execution_started')
            stripped['exploration']={}
            self.assertIn('无可判定用例', render(stripped))
            self.assertTrue(stripped['issues'])
            for row in stripped['validation']['coverage']:
                row.pop('rule_hash')
            stripped['exploration']['suggested_rules']=[{'id':'pass'}]
            self.assertIn('无可判定用例',render(stripped))

    def test_pre_session_navigation_plan_and_manual_control(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            _, first, _, _ = self.run_cli(root)
            path=first/'suggested-rules.json'
            code, _, data, html = self.run_cli(root, '--rules', str(path), factory=NoDevice)
            self.assertEqual(code, 2)
            self.assertIs(data['validation']['execution_started'], False)
            self.assertEqual(data['validation']['coverage'], [])
            self.assertIn('导航计划 1', html)
            self.assertIn('用例 0', html)
            self.assertIn('导航尝试 0', html)
            self.assertIn('业务尝试 0', html)
            self.assertIn('无可判定用例', html)
            folder=root/'rebuilt'; folder.mkdir()
            write_report(folder, data, html_report=True)
            self.assertEqual(html, (folder/'report.html').read_text())
            damaged=copy.deepcopy(data)
            rid=next(iter(damaged['rule_hashes']))
            damaged['rule_classifications'][rid]['rule_hash']=''
            self.assertIn('导航计划 0', render(damaged))
            self.assertIn('无可判定用例', render(damaged))
            for field in ('rule_classifications', 'rule_hashes'):
                malformed=copy.deepcopy(data);malformed[field]=None
                self.assertIn('无可判定用例',render(malformed))
                self.assertIn('导航计划 0',render(malformed))
                self.assertEqual(projected_rules(malformed)[0]['assertion_kind'],'unknown')
            rule=json.loads(path.read_text())['rules'][0]
            rule['steps'][-1]={'expect_absent': {'text':'Missing'}}
            manual=root/'manual.json'; manual.write_text(json.dumps({'rules':[rule]}))
            _,_,manual_data,manual_html=self.run_cli(root,'--rules',str(manual),factory=NoDevice)
            self.assertIn('导航计划 0', manual_html)
            self.assertIn('未执行用例 1', manual_html)

    def test_true_legacy_declaration_positive(self):
        data=dict(schema=1, validation={'coverage':[dict(rule_id='historical',assertion_kind='business',
            status='passed',attempts=[{'status':'passed'}])]}, exploration={})
        self.assertIn('1/1 (100.0%)', render(data))
        data['validation']['coverage'][0]['attempts'][0]['assertion_kind']='navigation_reachability'
        self.assertIn('无可判定用例',render(data))
