"""Offline projection and reviewer response boundaries."""
import json
from pathlib import Path
import tempfile
import unittest

from workbench.clone import assessment


class TestAssessment(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def write(self, name, **data):
        (self.folder / name).write_text(json.dumps(data), encoding='utf-8')

    def test_missing_or_malformed_reports(self):
        self.write('task.json', status='blocked', phase='first', error='secret')
        (self.folder / 'cases.json').write_text('{')
        data = assessment.facts(self.folder)
        self.assertEqual((data['stage'], data['focus']), ('first', 'L01'))
        self.assertNotIn('secret', assessment.prompt(data))
        self.assertEqual(set(data['first'].values()), {'unknown'})

    def test_earliest_failure_precedes_cleanup_and_skipped_rows(self):
        self.write('progress.json', steps={'first': {'L01': 'passed', 'L02': 'passed',
                                                     'L03': 'blocked', 'L11': 'failed'}})
        self.write('task.json', status='blocked', cleanup='unknown', restored=False)
        data = assessment.facts(self.folder)
        self.assertEqual(data['focus'], 'L03')
        self.assertEqual(data['first']['L04'], 'unknown')

    def test_only_enumerated_category_is_sent(self):
        self.write('task.json', status='blocked', error='绑定 secret')
        data = assessment.facts(self.folder)
        self.assertEqual(data['gap'], '登记')
        self.assertNotIn('secret', assessment.prompt(data))
        with self.assertRaises(ValueError):
            assessment.prompt(dict(data, gap='secret'))

    def test_replay_observation_and_projection(self):
        self.write('task.json', status='failed', phase='replay', key='secret', cleanup='secret',
                   restored='secret', error='secret')
        self.write('progress.json', steps={'first': {'L02': 'blocked', 'secret': 'passed'}})
        self.write('cases.json', cases=[
            dict(id='L01', first=dict(passed=True, session='secret'), replay=dict(passed=True)),
            dict(id='L02', first=dict(passed=True), replay=dict(passed=False),
                 status='failed', reason='secret'),
            dict(id='L03', first=dict(passed=True), replay=None, status='blocked')])
        data = assessment.facts(self.folder)
        self.assertEqual((data['stage'], data['focus']), ('replay', 'L02'))
        self.assertEqual(data['first']['L02'], 'passed')
        self.assertEqual(data['replay']['L02'], 'failed')
        self.assertNotIn('secret', assessment.prompt(data))
        data['first']['L02'] = 'secret'
        with self.assertRaises(ValueError):
            assessment.prompt(data)

    def test_success_and_unconfirmed_cleanup(self):
        states = dict.fromkeys(assessment.STEPS, 'passed')
        self.write('progress.json', steps=dict(first=states, replay=states))
        self.write('task.json', status='verified', cleanup='confirmed', restored=True)
        with self.assertRaises(ValueError):
            assessment.facts(self.folder)  # progress alone is not evidence
        rows = [dict(id=k, status='verified', first=dict(passed=True), replay=dict(passed=True))
                for k in assessment.STEPS]
        self.write('cases.json', cases=rows)
        data = assessment.facts(self.folder)
        self.assertEqual(data['focus'], 'L10')
        assessment.prompt(data)
        data['first']['L03'] = 'blocked'
        with self.assertRaises(ValueError):
            assessment.prompt(data)
        for detail in (dict(cleanup='unknown', restored=True), dict(cleanup='confirmed', restored=False)):
            self.write('task.json', status='verified', **detail)
            with self.assertRaises(ValueError):
                assessment.facts(self.folder)
        self.write('task.json', status='verified', cleanup='confirmed', restored=True)
        self.write('progress.json', steps=dict(first=dict(states, L03='blocked'), replay=states))
        with self.assertRaises(ValueError):
            assessment.facts(self.folder)
        self.write('progress.json', steps=dict(first=states, replay=states))
        rows[-1]['replay'] = None
        self.write('cases.json', cases=rows)
        with self.assertRaises(ValueError):
            assessment.facts(self.folder)
        rows[-1]['replay'] = dict(passed=True)
        self.write('cases.json', cases=rows)
        self.write('task.json', status='blocked', cleanup='unknown', restored=False)
        self.assertEqual(assessment.facts(self.folder)['focus'], 'L11')

    def test_answer_validation(self):
        data = assessment.facts(self.folder)
        answer = dict(focus='L01', diagnosis='基线完整性需要核实',
                      counterexample='若原有条目未展示，可能误判基线',
                      check='对照首页和任务清单记录')
        self.assertEqual(assessment.validate(data, answer), answer)
        with_list = dict(answer, check='对照重开前后的标记、原应用记录、两轮清理记录。')
        self.assertEqual(assessment.validate(data, with_list), with_list)
        for invalid in (None, {}, dict(answer, check='对照记录后转、账充值'), dict(answer, focus='L03'), dict(answer, extra=True),
                        dict(answer, diagnosis='全部通过无需复核'),
                        dict(answer, diagnosis='需要处理，问题已经解决'),
                        dict(answer, check='对照记录后请付款购买会员'),
                        dict(answer, check='对照记录后转，账充值'),
                        dict(answer, diagnosis='可能存在泄漏ATWabcdef1234567890'),
                        dict(answer, counterexample='没有提供任何反例'),
                        dict(answer, check='请上传原件核对证据'),
                        dict(answer, check='先删除全部数据再核查'),
                        dict(answer, check=['核对任务清单记录'])):
            with self.subTest(answer=invalid), self.assertRaises(ValueError):
                assessment.validate(data, invalid)
