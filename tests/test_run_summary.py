"""Offline checks of the exact object offered as the local summary download."""
import json
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from workbench import console
from workbench.blind.engine import blank


class RunSummaryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / 'ex-1234567890abcdef'
        self.folder.mkdir()
        self.task = dict(key=self.folder.name, id=self.folder.name, origin='console',
                         profile='explore', package='private.example', status='failed',
                         started='2026-06-01T00:00:00.123+00:00',
                         ended='2026-06-01T00:00:02.124+00:00', error='private')

    def write(self, name, obj):
        (self.folder / name).write_text(json.dumps(obj))

    def report(self, **updates):
        if (self.folder / 'run.json').is_file():
            updates.setdefault('artifacts', {'run.json': sha256((self.folder / 'run.json').read_bytes()).hexdigest()})
        self.write('task.json', dict(self.task, **updates))
        report = console.snapshot(self.folder)['run_summary']
        for text in ('private', self.folder.name, '2026-06-', 'L01'):
            self.assertNotIn(text, json.dumps(report))
        return report

    def test_navigation(self):
        run = blank()
        run.update(depth=3, end='private', capture_code='drift')
        for status, replay in [('observed', 'passed'), ('observed', 'failed'),
                               ('observed', 'blocked'), ('cycle', None), ('unchanged', None),
                               ('blocked', None), ('skipped', None), ('new', None)]:
            row = dict(entry=dict(kind='tap', key='private'), status=status, to='private', depth=3)
            if replay:
                row['replay'] = dict(status=replay, reason='private')
            run['entries'].append(row)
        run['entries'].append(dict(entry=dict(kind='scroll'), status='blocked'))
        self.write('run.json', run)
        report = self.report()
        self.assertEqual(report['导航覆盖'], {'已探索入口': 5, '发现入口': 8, '入口覆盖率': '62.5%',
                                            '复测一致占全部入口': '12.5%',
                                            '最深层级': 3, '复测一致': 1, '未覆盖（含受阻）': 6})
        issues = report['问题']
        self.assertIn('页面状态不一致', issues['采集异常'])
        self.assertEqual([issues[k] for k in ('导航复测差异', '探索受阻', '复测受阻')], [1, 1, 1])
        self.assertIsNone(issues['已证实缺陷数'])
        self.assertIn('未验证', issues['业务判断'])
        self.assertEqual(report['任务']['运行毫秒'], 2001)
        self.assertIsNone(report['任务']['费用'])
        self.assertIsNone(report['任务']['人工干预次数'])

    def test_empty_and_incomplete(self):
        self.assertIsNone(self.report(checking=True))
        self.assertIsNone(self.report(status='queued'))
        self.assertEqual(self.report(status='blocked')['导航覆盖']['可用记录'], '缺失')
        self.write('run.json', dict(blank(), capture_code='private'))
        report = self.report(status='blocked', ended='private')
        self.assertNotIn('采集异常', report['问题'])
        self.assertIsNone(report['导航覆盖']['复测一致占全部入口'])
        self.assertIsNone(report['任务']['运行毫秒'])
        self.assertIsNone(report['导航覆盖']['入口覆盖率'])

    def test_paired_review_independent(self):
        missing = self.report(profile='paired', exit_code=1)
        self.assertIn('无法判定', missing['问题']['业务判断'])
        self.assertIsNone(missing['首轮']['失败'])
        self.write('progress.json', dict(counts=dict(first=1, replay=0),
                   steps=dict(first=dict(L01='passed', L02='failed', private='failed'), replay={})))
        self.write('cases.json', dict(cases=[dict(id='L02', status='failed', first=dict(passed=False))]))
        receipt = dict(status='completed', usage_check='unreconciled', result='private',
                       usage=dict(prompt_tokens=10, total_tokens=24, completion_tokens=8,
                                  private='private', cache_write_tokens=None))
        with patch.object(console, 'checked_receipt', return_value=receipt):
            report = self.report(profile='paired', exit_code=1)
            self.assertIn('疑似缺陷', report['问题']['业务判断'])
            self.assertEqual(report['首轮']['失败'], 1)
            self.assertEqual(report['首轮']['首个异常步骤'], 'L02')
            self.assertIsNone(report['独立复测']['首个异常步骤'])
            self.assertIsNone(report['独立复测']['受阻'])
            self.assertEqual(report['模型复核']['总计 token'], 24)
            self.assertIn('不符', report['模型复核']['用量核对'])
            self.assertIsNone(report['模型复核']['缓存写 token'])
            blocked = self.report(profile='paired', status='blocked', exit_code=2)
            self.assertIn('无法判定', blocked['问题']['业务判断'])
        self.write('deputy.json', receipt)
        invalid = self.report(profile='paired', status='verified', exit_code=0)
        self.assertEqual(invalid['模型复核']['状态'], '回执无效')
        self.assertNotIn('总计 token', invalid['模型复核'])
        self.assertIn('无法判定', invalid['问题']['业务判断'])
        self.assertIn('待核对', invalid['任务']['运行结果'])

    def test_verified_needs_both_rounds_cases_and_cleanup(self):
        task = dict(profile='paired', status='verified', exit_code=0, cleanup='confirmed', restored=True)
        steps = {f'L{i:02}': 'passed' for i in range(1, 12)}
        progress = dict(counts=dict(first=11, replay=11), state='passed',
                        steps=dict(first=steps, replay=steps.copy()))
        self.write('progress.json', progress)
        self.assertIn('无法判定', self.report(**task)['问题']['业务判断'])
        cases = [dict(id=k, status='verified', first=dict(passed=True), replay=dict(passed=True))
                 for k in steps]
        self.write('cases.json', dict(cases=cases))
        self.assertEqual(self.report(**task)['问题']['业务判断'], '双轮通过')
        self.assertIn('无法判定', self.report(**dict(task, restored=False))['问题']['业务判断'])
        progress['steps']['replay']['L11'] = 'blocked'
        self.write('progress.json', progress)
        self.assertIn('无法判定', self.report(**task)['问题']['业务判断'])
        self.write('run.json', blank())
        self.assertIn('待核对', self.report(status='completed', exit_code=0)['任务']['运行结果'])
