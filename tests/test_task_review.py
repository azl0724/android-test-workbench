import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from test_task_compare import event, trace, pair


class ReviewMatrix(unittest.TestCase):
    def test_optional_value_cli_matrix(self):
        for left in (None, '', 'digest'):
            for right in (None, '', 'digest'):
                for status in (None, 'not_sent', 'execution_unknown'):
                    with self.subTest(left=left, right=right, status=status):
                        rows = [event('p1', 'dismiss_popup', 'notice'),
                                event('p2', 'dismiss_popup', 'notice')]
                        for row, digest in zip(rows, (left, right)):
                            if digest is None:
                                row.pop('value_digest')
                            else:
                                row['value_digest'] = digest
                        if status:
                            pending = event('u0', 'tap', 'pending')
                            pending['status'] = status
                            rows.insert(0, pending)
                        t = trace(rows)
                        data, html = self.run_case(t, copy.deepcopy(t), 2 if status else 0)
                        same = (left or '') == (right or '')
                        for side in ('baseline', 'current'):
                            seq = data[side]['repeated_action_sequences']
                            repeat = data[side]['repeated_interactions']
                            self.assertEqual(len(seq), int(same))
                            self.assertEqual(len(repeat), int(same))
                            if same:
                                positions = [2,3] if status else [1,2]
                                self.assertEqual(seq[0]['user_event_positions'], positions)
                                self.assertEqual(repeat[0]['positions'], positions)
                                self.assertEqual(seq[0]['dispatch_ids'], ['p1','p2'])
                                self.assertEqual(repeat[0]['dispatch_ids'], ['p1','p2'])
                                self.assertEqual(seq[0]['unit'], [dict(operation='dismiss_popup',
                                    target='notice', value_digest=left or '')])
                        self.assertIn('p1', html); self.assertIn('p2', html)

    def test_optional_tap_alignment_cli(self):
        for left in (None, '', 'digest'):
            for right in (None, '', 'digest'):
                with self.subTest(left=left, right=right):
                    a, b = event('a','tap','button'), event('b','tap','button')
                    for row, digest in ((a,left),(b,right)):
                        if digest is None: row.pop('value_digest')
                        else: row['value_digest'] = digest
                    data, _ = self.run_case(trace([a]), trace([b]), 0)
                    self.assertEqual(bool(data['changes']), (left or '') != (right or ''))

    def run_case(self, old, new, code):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            for name, data in [('old', old), ('new', new)]:
                (root/(name+'.json')).write_text(json.dumps(data))
            before = [(root/(n+'.json')).read_bytes() for n in ('old', 'new')]
            p = subprocess.run([sys.executable, '-m', 'workbench', 'compare-task',
                '--baseline', str(root/'old.json'), '--current', str(root/'new.json'),
                '--output', str(root/'out')], capture_output=True, text=True, timeout=10)
            self.assertEqual(p.returncode, code, p.stderr)
            data = json.loads((root/'out/task-comparison.json').read_text())
            html = (root/'out/task-comparison.html').read_text()
            self.assertEqual(data['exit_code'], code)
            if 'recorded_traces' in data:
                self.assertEqual(data['recorded_traces'], {'baseline': old, 'current': new})
            self.assertEqual(before, [(root/(n+'.json')).read_bytes() for n in ('old', 'new')])
            if code == 2:
                self.assertEqual(data['changes'], [])
                self.assertNotIn('user_action_delta', data)
                self.assertIn('不可比', html)
            return data, html

    def test_raw_records_preserved_independently_of_verdict(self):
        old, new = pair()
        old['action_observation_complete'] = new['action_observation_complete'] = True
        for complete, code in ((True,0),(False,2)):
            new['completed'] = complete
            data, _ = self.run_case(old, new, code)
            self.assertEqual(data['recorded_traces'], {'baseline': old, 'current': new})

    def test_completion_is_not_observation_completeness(self):
        for events in ([], [event('w','wait','end','wait'), event('r','retry','end','retry')],
                       [event('o','observe','end','observation')]):
            for marker in ('absent', False):
                with self.subTest(events=events, marker=marker):
                    old, _ = pair(); old['action_observation_complete'] = True
                    new = trace(events, 'new')
                    new.pop('action_observation_complete', None)
                    if marker is False: new['action_observation_complete'] = False
                    self.run_case(old, new, 2)

    def test_explicit_complete_zero_actions_and_nonempty_unknown(self):
        old, _ = pair(); old['action_observation_complete'] = True
        new = trace([], 'new'); new['action_observation_complete'] = True
        data, html = self.run_case(old, new, 0)
        self.assertEqual(data['user_action_delta'], -5)
        self.assertIn('5 → 0', html)
        new = copy.deepcopy(old); new.pop('action_observation_complete')
        self.run_case(old, new, 2)

    def test_identity_matrix(self):
        for case in ('missing', 'empty', 'whitespace_digest', 'whitespace_target', 'empty_target',
                     'same', 'different_value', 'different_field'):
            with self.subTest(case=case):
                a = event('i1','input','field'); b = event('i2','input','field')
                if case == 'missing':
                    a.pop('value_digest'); b.pop('value_digest')
                if case == 'empty': a['value_digest'] = b['value_digest'] = ''
                if case == 'whitespace_digest': a['value_digest'] = b['value_digest'] = '  '
                if case == 'whitespace_target': a['target'] = b['target'] = '  '
                if case == 'empty_target': a['target'] = b['target'] = ''
                if case == 'different_value': b['value_digest'] = 'different'
                if case == 'different_field': b['target'] = 'other'
                t = trace([a,b]); t['action_observation_complete'] = True
                code = 0 if case in ('same','different_value','different_field') else 2
                data, html = self.run_case(t, copy.deepcopy(t), code)
                repeats = data['current']['repeated_interactions']
                self.assertEqual(len(repeats), int(case == 'same'))
                if code == 2:
                    self.assertEqual(data['current']['repeated_action_sequences'], [])
                self.assertIn('i1', html); self.assertIn('i2', html)

    def test_original_positions_and_ids_after_uncertain_user_event(self):
        for status in ('not_sent','execution_unknown'):
            with self.subTest(status=status):
                u0 = event('u0','tap','unknown'); u0['status'] = status
                t = trace([u0,event('p1','dismiss_popup','notice'),event('p2','dismiss_popup','notice')])
                t['action_observation_complete'] = True
                data, html = self.run_case(t, copy.deepcopy(t), 2)
                row = data['current']['repeated_interactions'][0]
                self.assertEqual(row['positions'], [2,3])
                self.assertEqual(row['dispatch_ids'], ['p1','p2'])
                self.assertIn('[2, 3]', html)
                self.assertIn('[&quot;p1&quot;, &quot;p2&quot;]', html)

    def test_five_to_eight_cli_and_mismatch_controls(self):
        steps = [('open_profile','tap'),('open_edit','tap'),('set_name','input'),
                 ('save','tap'),('confirm_save','confirm')]
        new_steps = steps[:3] + [('repeat_name','input'),('save','tap'),
                    ('repeat_popup','popup_dismiss'),('additional_confirm','confirm'),steps[-1]]
        traces = []
        for plan, retries in ((steps,1),(new_steps,3)):
            rows = [event(str(i),op,target) for i,(target,op) in enumerate(plan)]
            rows += [event('r'+str(i),'retry','lookup','retry') for i in range(retries)]
            t = trace(rows); t['action_observation_complete'] = True; traces.append(t)
        data, html = self.run_case(*traces, 0)
        self.assertEqual(data['user_action_delta'], 3)
        self.assertEqual([p for c in data['changes'] for p in c['current_positions']], [4,6,7])
        self.assertEqual([data[k]['categories']['retry'] for k in ('baseline','current')], [1,3])
        self.assertIn('5 → 8', html)
        for key in ('start','completion'):
            new = copy.deepcopy(traces[1]); new[key] = 'different'
            result, _ = self.run_case(traces[0], new, 2)
            self.assertIn(key+'_mismatch', result['reasons'])
