"""Offline only. Exercise the official adapter with a fake process and no credentials."""
from contextlib import chdir, redirect_stderr
import io
import json
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts import observation_cases as cases


ANSWER = [
    ['page_words', 'more', 'help'], ['page', 'select', 'pay'],
    ['selector', 'wrap', 'clock'], ['text', 'leave', 'disable'],
    ['page', 'about', 'info'], ['words', 'help', 'more', 'focus'],
]


class ObservationCases(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(TemporaryDirectory())))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(patch.object(cases.sys, 'platform', 'darwin'))
        self.enterContext(patch.object(cases.deepseek.os, 'environ', {}))
        self.process = self.enterContext(patch.object(cases.deepseek.subprocess, 'run'))

    def dispatch(self, content, extra=()):
        events = [*extra, dict(type='status', phase='step_end',
                               usage=dict(inputTokens=20, outputTokens=12, totalTokens=32,
                                          private='SENSITIVE')),
                  dict(type='final', reason=dict(kind='completed'), text=content)]
        raw = b'\n'.join(json.dumps(event).encode() for event in events)

        def fake(command, **kwargs):
            self.assertEqual(command[0], cases.deepseek.HARNESS)
            self.assertEqual(list(Path(kwargs['cwd']).iterdir()), [])
            self.assertIn('read-only', command)
            self.assertIn('never', command)
            self.assertEqual(kwargs['input'], cases.PROMPT.encode())
            self.assertNotIn('SENSITIVE', str(kwargs))
            return CompletedProcess(command, 0, raw)

        self.process.side_effect = fake
        code = cases.main(['--dispatch'])
        self.process.assert_called_once()
        saved = cases.OUTPUT.read_text()
        self.assertNotIn('SENSITIVE', saved)
        self.assertNotIn(content, saved)
        return code, json.loads(saved)

    def test_client_to_local_replay(self):
        with patch.object(cases.screen, 'navigation_view', wraps=cases.screen.navigation_view) as view:
            code, report = self.dispatch(json.dumps(ANSWER))
        self.assertEqual(code, 0)
        self.assertEqual(view.call_count, 12)
        self.assertNotIn('adopted', report)
        self.assertEqual(report['review'], 'required')
        self.assertEqual((report['client_exit'], report['tool_calls']), (0, 0))
        self.assertRegex(report['response_sha256'], '^[0-9a-f]{64}$')
        self.assertNotEqual(report['response_sha256'], report['output_sha256'])
        self.assertEqual(report['counts'], dict(candidate=3, invalid=0, baseline=2, duplicate=1))
        self.assertEqual(report['usage'], dict(prompt_tokens=20, completion_tokens=12, total_tokens=32))
        self.assertEqual(report['usage_check'], 'consistent')
        self.assertIsNone(report['fee'])
        self.assertEqual(report['output_bytes'], len(json.dumps(ANSWER).encode()))
        rows = report['cases']
        self.assertEqual(cases.replay(rows), rows)
        self.assertEqual(rows[0]['changes'], ['text', 'description', 'policy'])
        self.assertTrue(rows[0]['same_page'] and rows[0]['same_words'])
        self.assertTrue(rows[0]['selector_changed'])
        self.assertTrue(rows[1]['restricted'] and rows[1]['same_page'])
        self.assertEqual(rows[2]['changes'], ['shape'])
        self.assertFalse(rows[2]['selector_changed'])
        self.assertTrue(rows[3]['barrier'])
        self.assertEqual(rows[4]['result'], 'baseline')
        self.assertEqual(rows[5]['result'], 'duplicate')
        self.assertEqual(cases.main(['--dispatch']), 2)
        self.process.assert_called_once()
        self.assertEqual(report, json.loads(cases.OUTPUT.read_text()))

    def test_both_sides_of_counterexample_required(self):
        answer = [['page', 'tick', 'focus'], ['words', 'about', 'pay'],
                  ['page', 'focus', 'pay'], ['page', 'pay', 'tick'],
                  ['words', 'rename', 'wrap', 'disable', 'select']]
        code, report = self.dispatch(json.dumps(answer))
        self.assertEqual(code, 0)
        self.assertEqual(report['counts'], dict(candidate=1, invalid=2, baseline=1, duplicate=1))
        rows = report['cases']
        self.assertFalse(rows[0]['strict_rejects'])
        self.assertFalse(rows[1]['simplified_accepts'])
        self.assertEqual(rows[-1]['result'], 'candidate')
        rows[0]['result'] = 'candidate'
        self.assertEqual(cases.replay(rows)[0]['result'], 'invalid')

    def test_bad_answer_is_never_executed_or_saved(self):
        invalid = [['SENSITIVE', 'wrap', 'help'], ['page', 'tick', 'SENSITIVE'],
                   ['page', 'disable'], ['page', 'about', 'more'], ['text', {}, 'help'],
                   ['page', 'tick', 'tick'], ['page', 'pay', 'rename', 'clock', 'wrap', 'tick']]
        answers = [json.dumps([bad, *ANSWER[1:]]) for bad in invalid]
        answers.extend(['SENSITIVE', json.dumps(ANSWER[:2]), json.dumps(ANSWER * 2),
                        json.dumps(dict(cases=ANSWER))])
        for content in answers:
            with self.subTest(content=content), chdir(self.enterContext(TemporaryDirectory())):
                self.process.reset_mock()
                with patch.object(cases, '_verify') as check:
                    code, report = self.dispatch(content)
                check.assert_not_called()
                self.assertEqual((code, report['status']), (2, 'invalid_answer'))

    def test_tool_event_veto(self):
        code, report = self.dispatch(json.dumps(ANSWER), [dict(type='tool_call', text='SENSITIVE')])
        self.assertEqual((code, report['status'], report['cases']), (2, 'invalid', []))

    def test_unknown_outcome_no_retry(self):
        self.process.side_effect = OSError('SENSITIVE')
        self.assertEqual(cases.main(['--dispatch']), 2)
        self.process.assert_called_once()
        saved = cases.OUTPUT.read_text()
        self.assertNotIn('SENSITIVE', saved)
        self.assertEqual(json.loads(saved)['status'], 'unknown')

    def test_only_explicit_mac_dispatch(self):
        with patch.object(cases.deepseek, 'call') as call:
            for args in ([], ['--dispatch', 'SENSITIVE'], ['--prompt'], ['--output']):
                self.assertEqual(cases.main(args), 2)
            with patch.object(cases.sys, 'platform', 'linux'):
                self.assertEqual(cases.main(['--dispatch']), 2)
            call.assert_not_called()
            self.assertFalse(cases.OUTPUT.exists())
