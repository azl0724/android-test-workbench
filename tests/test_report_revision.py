import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
READER = ROOT / 'docs/acceptance/reader'


class Revision(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.env = dict(os.environ, PATH=str(self.root / 'no-adb'))

    def invoke(self, *argv, code):
        p = subprocess.run([sys.executable, '-m', 'workbench', *argv], cwd=ROOT,
                           env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(p.returncode, code, p.stdout + p.stderr)

    def test_retry(self):
        for title, count, pages in [('Atlas', '2', '3'), ('Harbor', '4', '9')]:
            out = self.root / title
            self.invoke('run', '--package', 'dev.workbench.fixture.reader', '--check-saved-item',
                        title, '--repeats', count, '--max-pages', pages, '--serial', 'private-serial',
                        '--html-report', '--output', out, code=2)
            report, = out.glob('*/report.json')
            html = report.with_suffix('.html').read_text()
            self.assertNotIn('private-serial', html)
            for token in (title, '--repeats '+count, '--max-pages '+pages, 'adb', '用户动作 0，业务断言 0'):
                self.assertIn(token, html)
            argv = json.loads(report.read_text())['retry_recipe']['argv']
            self.invoke(*argv, '--output', out/'again', code=2)
            replay, = (out/'again').glob('*/report.json')
            self.assertEqual(json.loads(replay.read_text())['retry_recipe']['argv'], argv)

    def test_comparison(self):
        out = self.root/'comparison'
        self.invoke('compare','--baseline',READER/'buggy/report.json','--current',
                    READER/'crash-repeat/report.json','--output',out,code=1)
        self.assertEqual(json.loads((out/'comparison.json').read_text())['outcome'],'reproduced')
        self.invoke('report',out/'comparison.json',code=2)
        self.assertFalse((out/'report.html').exists())

    def test_attempts_and_stage(self):
        base = json.loads((READER/'buggy/report.json').read_text())
        for variant in ('duplicate','second','conflict','shared','stage'):
            d = copy.deepcopy(base)
            rows = d['validation']['coverage']
            a,b = rows[0]['attempts']
            if variant == 'duplicate': rows.append(copy.deepcopy(rows[0]))
            if variant == 'second': rows[0]['attempts'] = [b]
            if variant == 'conflict':
                other = copy.deepcopy(b)
                other['status'] = 'passed'
                rows[0]['attempts'].append(other)
            if variant == 'shared': b['evidence'] = a.get('evidence',[])
            if variant == 'stage': d['startup_failure_stage'] = 'device_context_entry'
            folder = self.root/variant
            folder.mkdir()
            archive = folder/'report.json'
            archive.write_text(json.dumps(d))
            self.invoke('report',archive,code=0)
            html = (folder/'report.html').read_text()
            expected = 1 if variant in ('second','conflict') else 2
            self.assertIn(f'原始尝试：通过 0 次，失败 {expected} 次', html)
            if variant == 'second':
                self.assertIn('/attempt-2',html)
                self.assertNotIn('/attempt-1',html)
            if variant == 'conflict': self.assertIn('同一尝试身份的记录冲突',html)
            if variant == 'stage':
                self.assertIn('标记与实录矛盾',html)
                self.assertNotIn('用户动作 0，业务断言 0',html)

    def test_trial_without_safe_open(self):
        (self.root/'sitecustomize.py').write_text(
            'import os\nif hasattr(os, "O_DIRECTORY"): del os.O_DIRECTORY\n')
        out = self.root/'trial'
        result = subprocess.run([sys.executable, 'scripts/reader_report_trial.py', out],
                                cwd=ROOT,env=dict(self.env,PYTHONPATH=str(self.root)),
                                capture_output=True,text=True,timeout=30)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('platform_safe_evidence_open_unavailable',(out/'buggy/report.html').read_text())
        self.assertEqual(len(list((out/'startup').glob('*/report.html'))),1)
