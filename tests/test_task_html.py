import unittest
import test_task_compare as fixture
from workbench.task_compare import compare
from workbench.task_report import render


class TaskHTMLTests(unittest.TestCase):
    def test_positions_counts_and_separate_recovery(self):
        a,b=fixture.pair();page=render(compare(a,b),a,b)
        for value in ('5 → 8','[3, 4, 5]','[2, 5]','recovery','比较完成不表示','定位摘要不是控件名称'):
            self.assertIn(value,page)
        self.assertNotIn('<script',page)
        self.assertNotIn('src=',page)
        self.assertIn('未提供', page)
        self.assertIn('仅检查输入声明', page)

    def test_incomplete_no_delta_or_success_heading(self):
        a,b=fixture.pair();b['completed']=False;page=render(compare(a,b),a,b)
        self.assertIn('不可比',page);self.assertIn('task_incomplete',page)
        self.assertNotIn('5 → 8',page);self.assertNotIn('<h1>比较完成</h1>',page)

    def test_untrusted_text_is_escaped_in_all_sections(self):
        a,b=fixture.pair();attack='<img src=x onerror=alert(1)>'
        a['task']=b['task']=attack;b['events'][2]['target']=attack
        page=render(compare(a,b),a,b)
        self.assertNotIn('<img',page);self.assertIn('&lt;img',page)
        self.assertIn("default-src 'none'",page)
