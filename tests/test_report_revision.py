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

    def test_private_selector_and_retry_slots(self):
        fake = self.root/'adb'
        called = self.root/'called'
        fake.write_text('#!/bin/sh\necho "$1" >> "' + str(called) +
                        '"\nprintf "List of devices attached\\nB device\\n"\n',encoding='utf-8')
        fake.chmod(0o700)
        self.env.update(PATH=str(self.root), ANDROID_SERIAL='private-A')
        issue = json.loads((READER/'buggy/report.json').read_text())['issues'][0]['id']
        for n, args in enumerate((
            ['run','--package','dev.demo','--check-saved-item','private title'],
            ['retest','--report',READER/'buggy/report.json','--issue',issue,'--serial','private-explicit'])):
            out = self.root/str(n)
            if n:
                self.env['ANDROID_SERIAL'] = 'B'  # explicit unavailable target must still win
            self.invoke(*args,'--html-report','--output',out,code=2)
            report, = out.glob('*/report.json')
            data = json.loads(report.read_text())
            html = report.with_suffix('.html').read_text()
            for private in ('private-A','private-explicit','private title'):
                self.assertNotIn(private,html)
            self.assertIn('设备选择阶段',html)
            argv = data['retry_recipe']['argv']
            self.assertEqual(argv[argv.index('--serial')+1],'REENTER_SERIAL')
            if n == 0:
                i = argv.index('--check-saved-item')+1
                self.assertEqual(argv[i],'REENTER_CHECK_SAVED_ITEM')
                from workbench.cli import parser
                self.assertEqual(parser().parse_args(argv[:i]+['two words']+argv[i+1:]).check_saved_item,'two words')
                self.env.pop('ANDROID_SERIAL')
                before = called.read_bytes()
                self.invoke(*argv,'--output',out/'again',code=2)
                self.assertEqual(called.read_bytes(),before)
                self.env['ANDROID_SERIAL']='private-A'
        self.env['PATH'] = str(self.root/'empty')
        out = self.root/'tool'
        self.invoke('run','--package','dev.demo','--check-saved-item','adb','--html-report','--output',out,code=2)
        self.assertIn('adb executable not found',next(out.glob('*/report.html')).read_text())

    def test_invalid_recipe_and_summary(self):
        out = self.root/'first'
        self.invoke('run','--package','dev.demo','--serial','private','--output',out,code=2)
        base = json.loads(next(out.glob('*/report.json')).read_text())
        for i,(flag,value) in enumerate([('--package','dev.wrong'),('--serial','private-forged')]):
            d = copy.deepcopy(base)
            argv = d['retry_recipe']['argv']
            argv[argv.index(flag)+1] = value
            d['exploration']['summary'] = dict(pages=3,actions=5,navigation_operations=10)
            folder = self.root/str(i)
            folder.mkdir()
            archive = folder/'report.json'
            archive.write_text(json.dumps(d))
            self.invoke('report',archive,code=0)
            html=(folder/'report.html').read_text()
            for token in ('复跑不可用','标记与实录矛盾','navigation_operations','10'):
                self.assertIn(token,html)
            self.assertNotIn(value,html)
            self.assertNotIn('用户动作 0，业务断言 0',html)

    def test_unidentified_attempt_both_orders(self):
        for i in (0,1):
            d=json.loads((READER/'buggy/report.json').read_text())
            a,b=d['validation']['coverage'][0]['attempts']
            del a['attempt']
            d['validation']['coverage'][0]['attempts'] = [a,b] if i else [b,a]
            folder=self.root/str(i)
            folder.mkdir()
            archive=folder/'report.json'
            archive.write_text(json.dumps(d))
            self.invoke('report',archive,code=0)
            html=(folder/'report.html').read_text()
            for token in ('原始尝试：通过 0 次，失败 1 次','编号待定','/attempt-2',b['evidence'][0]):
                self.assertIn(token,html)

    def test_ascii_locale_trial(self):
        out=self.root/'trial'
        p=subprocess.run([sys.executable,'scripts/reader_report_trial.py',out],cwd=ROOT,
                         env=dict(self.env,LC_ALL='C',PYTHONUTF8='0',PYTHONCOERCECLOCALE='0'),
                         capture_output=True,timeout=30)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertEqual(len(list((out/'startup').glob('*/report.html'))),1)

    def test_bound_retest_before_adapter(self):
        source = READER/'buggy/report.json'
        rules = READER/'buggy/generated-checks.json'
        data = json.loads(source.read_text())
        issue = next(i['id'] for i in data['issues'] if i['kind']=='business_assertion')
        out = self.root/'original'
        self.invoke('retest','--report',source,'--rules',rules,'--issue',issue,'--html-report','--output',out,code=2)
        result = json.loads(next(out.glob('*/report.json')).read_text())
        argv = result['retry_recipe']['argv']
        self.assertEqual(argv[argv.index('--expected-package')+1],data['package'])
        fake = self.root/'adb'
        called = self.root/'called'
        fake.write_text('#!/bin/sh\necho listing >> "'+str(called)+'"\nexit 1\n')
        fake.chmod(0o700)
        self.env['PATH']=str(self.root)
        for flag,val in (('--report',source),('--rules',rules),('--issue',issue)):
            argv[argv.index(flag)+1]=str(val)
        self.invoke(*argv,'--output',self.root/'match',code=2)
        self.assertEqual(called.read_text().splitlines(),['listing'])
        wrong=self.root/'wrong.json'
        data['package']='dev.other'
        wrong.write_text(json.dumps(data))
        argv[argv.index('--report')+1]=str(wrong)
        self.invoke(*argv,'--output',self.root/'mismatch',code=2)
        self.assertEqual(called.read_text().splitlines(),['listing'])
        self.assertFalse((self.root/'mismatch').exists())

    def test_rule_slot_and_unfilled_title(self):
        rules=READER/'buggy/generated-checks.json'
        rule=json.loads(rules.read_text()); rule['rules'][0]['id']='hand.reader'
        path=self.root/'rules.json'; path.write_text(json.dumps(rule))
        out=self.root/'out'
        self.invoke('run','--package','dev.reader','--rules',path,'--check-saved-item','Demo Book',
                    '--html-report','--output',out,code=2)
        report=next(out.glob('*/report.json')); data=json.loads(report.read_text())
        self.assertIn("--check-saved-item 'Demo Book'",report.with_suffix('.html').read_text())
        argv=data['retry_recipe']['argv'].copy()
        argv[argv.index('--rules')+1]=str(path)
        fake=self.root/'adb'; called=self.root/'called'
        fake.write_text('#!/bin/sh\necho called > "'+str(called)+'"\nexit 1\n'); fake.chmod(0o700)
        self.env['PATH']=str(self.root)
        self.invoke(*argv,'--output',self.root/'unfilled',code=2)
        self.assertFalse(called.exists())
        argv[argv.index('--check-saved-item')+1]='Demo Book'
        self.invoke(*argv,'--output',self.root/'filled',code=2)
        self.assertTrue(called.exists())
        recipe=data['retry_recipe']; i=recipe['argv'].index('--rules')
        del recipe['argv'][i:i+2]; recipe['reenter'].remove('--rules')
        from workbench.cli import fingerprint
        data['retry_recipe_digest']=fingerprint(recipe)  # hash alone is not authorization
        archive=self.root/'report.json'; archive.write_text(json.dumps(data))
        self.invoke('report',archive,code=0)
        self.assertIn('复跑不可用',archive.with_suffix('.html').read_text())

    def test_crash_summary_only(self):
        data=json.loads((READER/'crash-repeat/report.json').read_text())
        data.update(exploration={'summary':data['exploration']['summary']},issues=[],
                    startup_failure_stage='device_context_entry')
        archive=self.root/'report.json'; archive.write_text(json.dumps(data))
        self.invoke('report',archive,code=0)
        html=archive.with_suffix('.html').read_text()
        for token in ('故障复现 2 次','标记与实录矛盾','无可判定用例','逐次'):
            self.assertIn(token,html)
        self.assertNotIn('用户动作 0，业务断言 0',html)

    def test_report_retry_exact_loaded_rules(self):
        first = dict(id='one',name='One',steps=[{'expect':{'text':'A'}}])
        second = dict(first,id='two')
        original = self.root/'original-rules'
        original.write_text(json.dumps({'rules':[first,second]}))
        out = self.root/'base'
        self.invoke('run','--package','dev.reader','--rules',original,'--html-report','--output',out,code=2)
        archive, = out.glob('*/report.json')
        base = json.loads(archive.read_text())
        self.assertIn('adb executable not found',base['errors'])
        argv = base['retry_recipe']['argv'].copy()
        slot = argv.index('--rules')+1
        refill = self.root/'refill'
        argv[slot] = str(refill)
        log=self.root/'calls'
        stub=self.root/'adb'
        stub.write_text('#!/bin/sh\necho listing >> "'+str(log)+'"\nexit 1\n')
        stub.chmod(0o700)
        self.env['PATH']=str(self.root)
        for rules in ([], [second], [first,first], [dict(first,steps=[{'expect':{'text':'B'}}]),second],
                      [first,second,dict(first,id='three')]):
            refill.write_text(json.dumps({'rules':rules}))
            self.invoke(*argv,'--output',self.root/'blocked',code=2)
            self.assertFalse(log.exists())
            self.assertFalse((self.root/'blocked').exists())
        refill.write_text(json.dumps({'rules':[second,first]},indent=2))
        self.invoke(*argv,'--output',self.root/'match',code=2)
        self.assertEqual(log.read_text().splitlines(),['listing'])
        del base['retry_input_rule_hashes']
        archive=self.root/'report.json'
        archive.write_text(json.dumps(base))
        self.invoke('report',archive,code=0)
        self.assertIn('复跑不可用',archive.with_suffix('.html').read_text())

    def test_manual_literal_refill_values(self):
        (self.root/'REENTER_RULES').write_text('{"rules":[]}')
        log=self.root/'calls'; stub=self.root/'adb'
        stub.write_text('#!/bin/sh\necho listing >> "'+str(log)+'"\nexit 1\n')
        stub.chmod(0o700)
        env=dict(self.env,PYTHONPATH=str(ROOT),PATH=str(self.root))
        for flag,value in (('--rules','REENTER_RULES'),('--check-saved-item','REENTER_CHECK_SAVED_ITEM')):
            cmd=[sys.executable,'-m','workbench','run','--package','dev.reader',flag,value]
            subprocess.run(cmd,env=env,cwd=self.root,check=False,capture_output=True,timeout=15)
        self.assertEqual(log.read_text().splitlines(),['listing','listing'])

    def test_crash_attempt_completeness(self):
        for size, label in ((None,'缺失'),(0,'缺失'),(1,'部分'),(2,'完整')):
            d=json.loads((READER/'crash-repeat/report.json').read_text())
            row=d['exploration']['coverage'][0]
            if size is None: del row['attempts']
            else: row['attempts']=row['attempts'][:size]
            d['startup_failure_stage']='device_context_entry'
            folder=self.root/str(size); folder.mkdir()
            archive=folder/'report.json'; archive.write_text(json.dumps(d))
            self.invoke('report',archive,code=0)
            html=archive.with_suffix('.html').read_text()
            for t in ('故障复现 2 次','无可判定用例',f'逐次明细{label} {size or 0}/2'):
                self.assertIn(t,html)

    def test_selected_device_reason_codes(self):
        fake=self.root/'adb'; called=self.root/'called'; self.env['PATH']=str(self.root)
        for state in ('absent','offline','unauthorized'):
            if called.exists(): called.unlink()
            listing='B device' + ('' if state=='absent' else '\nprivate-A '+state)
            fake.write_text('#!/bin/sh\necho "$*" >> "'+str(called)+'"\necho "'+listing+'"\n')
            fake.chmod(0o700)
            out=self.root/state
            self.invoke('run','--package','dev.reader','--serial','private-A','--html-report','--output',out,code=2)
            report=next(out.glob('*/report.json'))
            self.assertEqual(json.loads(report.read_text())['errors'],['设备选择阶段: '+state])
            self.assertNotIn('private-A',report.with_suffix('.html').read_text())
            self.assertEqual(called.read_text().splitlines(),['devices -l'])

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
