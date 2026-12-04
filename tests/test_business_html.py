import unittest
from test_report import report
from workbench.business_html import render


class BusinessHTMLTests(unittest.TestCase):
    def test_navigation_replay_and_receipts_are_not_business_cases(self):
        data=report();data['validation']['coverage']=[dict(rule_id='navigation',
            assertion_kind='navigation_reachability',attempts=[dict(status='passed',
                actions=[dict(step=1,receipt={'dispatch_id':'http-4'})])])]
        html=render(data)
        self.assertIn('无可判定用例',html);self.assertIn('http-4',html)
        self.assertIn('仅路径可达',html)

    def test_pending_counts_overlap_without_double_counting(self):
        data=report();data['validation']['coverage']=[dict(rule_id='pending',
            planned_attempts=3,unexecuted_attempts=3,attempts=[])]
        self.assertIn('未执行尝试 3',render(data))
        data['validation']['coverage'][0]['planned_attempts']=-1
        with self.assertRaises(ValueError):render(data)

    def test_renderer_does_not_mutate_or_interpret_payloads(self):
        import copy
        data=report();data['validation']['coverage']=[dict(rule_id='manual',status='blocked',attempts=[dict(
            status='blocked',actions=[dict(step=1,receipt={'x':'</td><script>bad</script>'})])])]
        before=copy.deepcopy(data);html=render(data)
        self.assertEqual(data,before);self.assertNotIn('<script>',html)
        self.assertIn('受阻 1',html);self.assertIn('无可判定用例',html)

    def test_denominator_excludes_blocked_and_unexecuted(self):
        data=report();data['validation']['coverage']=[
            dict(rule_id=s,status=s,assertion_kind='business',attempts=[dict(status=s)])
            for s in ('passed','failed','blocked')]
        data['validation']['coverage'].append(dict(rule_id='pending',status='not_run',attempts=[]))
        html=render(data)
        self.assertIn('1/2 (50.0%)',html);self.assertIn('受阻 1',html);self.assertIn('未执行用例 1',html)

    def test_navigation_never_becomes_business_success(self):
        data=report();data['exploration']['coverage']=[dict(status='explored',label='Open')]
        self.assertIn('无可判定用例',render(data))

    def test_all_untrusted_content_is_escaped(self):
        data=report();data['errors']=['<script>alert(1)</script>']
        data['validation']['coverage']=[dict(rule_id='x',attempts=[dict(status='failed',steps=['<img src=x>'])])]
        html=render(data)
        self.assertNotIn('<script>',html);self.assertNotIn('<img',html)
        self.assertIn('&lt;script&gt;',html);self.assertIn("default-src 'none'",html)
